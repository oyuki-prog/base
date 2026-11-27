import json

import pandas as pd
import pytest

from trader.broker import FakeBroker
from trader.config import Config, RiskConfig
from trader.live import JsonlLogger, load_state, resolve_trading_mode, run_once, save_state
from trader.risk import RiskManager
from trader.indicators import atr
from trader.strategy import TrendFollowing
from tests.conftest import make_trend

SECRET = "SUPER-SECRET-XYZ"


@pytest.fixture
def cfg(tmp_path):
    return Config(symbols=["AAA"], strategy="trend", api_key="KEY-ABC", secret_key=SECRET,
                  log_dir=tmp_path / "logs", state_dir=tmp_path / "state")


def up_data():
    df = make_trend(n=600, drift=0.002, vol=0.008, seed=42)
    assert TrendFollowing().generate_signals(df).iloc[-1] == 1
    return df


def down_data():
    df = make_trend(n=600, drift=-0.0015, seed=3)
    assert TrendFollowing().generate_signals(df).iloc[-1] == 0
    return df


def fetcher(df):
    return lambda symbols: {s: df for s in symbols}


def read_logs(cfg):
    lines = []
    for p in sorted(cfg.log_dir.glob("*.jsonl")):
        raw = p.read_text()
        assert SECRET not in raw and "KEY-ABC" not in raw
        lines += [json.loads(l) for l in raw.splitlines() if l.strip()]
    return lines


def test_dry_run_plans_but_does_not_submit(cfg):
    df = up_data()
    broker = FakeBroker(cash=100_000)
    res = run_once(cfg, broker, fetcher(df), dry_run=True)
    assert res.status == "ok"
    assert len(res.planned) == 1 and res.planned[0].side == "buy"
    assert broker.orders == []
    events = [e["event"] for e in read_logs(cfg)]
    assert "planned_order" in events and "order_submitted" not in events


def test_buy_sized_by_risk_manager(cfg):
    df = up_data()
    broker = FakeBroker(cash=100_000)
    res = run_once(cfg, broker, fetcher(df))
    a = atr(df, cfg.risk.atr_period).iloc[-1]
    expected = RiskManager(cfg.risk).position_size(100_000, df["Close"].iloc[-1], a)
    assert len(broker.orders) == 1
    o = broker.orders[0]
    assert (o.symbol, o.side, o.qty, o.order_type, o.time_in_force) == ("AAA", "buy", expected, "market", "day")
    assert res.submitted
    # ストップ価格が状態として保存される
    st = load_state(cfg.state_dir)
    assert st["stops"]["AAA"] == pytest.approx(df["Close"].iloc[-1] - 2 * a)


def test_limit_order(cfg):
    cfg.order_type = "limit"
    df = up_data()
    broker = FakeBroker(cash=100_000)
    run_once(cfg, broker, fetcher(df))
    o = broker.orders[0]
    assert o.order_type == "limit"
    assert o.limit_price == pytest.approx(round(df["Close"].iloc[-1] * (1 + cfg.limit_offset_bps / 1e4), 2))


def test_sell_when_signal_flat(cfg):
    df = down_data()
    broker = FakeBroker(cash=50_000, positions={"AAA": (30, 50.0)},
                        prices={"AAA": df["Close"].iloc[-1]})
    run_once(cfg, broker, fetcher(df))
    assert [(o.side, o.qty) for o in broker.orders] == [("sell", 30)]


def test_hold_existing_position_without_rebalance(cfg):
    df = up_data()
    broker = FakeBroker(cash=90_000, positions={"AAA": (10, df["Close"].iloc[-1])},
                        prices={"AAA": df["Close"].iloc[-1]})
    res = run_once(cfg, broker, fetcher(df))
    assert broker.orders == [] and res.planned == []


def test_stop_triggers_sell(cfg):
    df = up_data()
    close = df["Close"].iloc[-1]
    save_state(cfg.state_dir, {"risk": {}, "stops": {"AAA": close + 1}, "rearm": []})
    broker = FakeBroker(cash=90_000, positions={"AAA": (10, close)}, prices={"AAA": close})
    run_once(cfg, broker, fetcher(df))
    assert [(o.side, o.qty) for o in broker.orders] == [("sell", 10)]
    st = load_state(cfg.state_dir)
    assert "AAA" in st["rearm"] and "AAA" not in st["stops"]
    # 次回、シグナルが1のままなら再エントリーしない
    broker2 = FakeBroker(cash=100_000)
    run_once(cfg, broker2, fetcher(df))
    assert broker2.orders == []


def test_daily_loss_kill_switch_blocks_buys(cfg):
    df = up_data()
    broker = FakeBroker(cash=100_000, last_equity=105_000)  # -4.8%
    res = run_once(cfg, broker, fetcher(df))
    assert broker.orders == []
    assert any(e["event"] == "kill_switch" for e in read_logs(cfg))
    assert res.status == "ok"


def test_max_drawdown_halts_and_closes_all(cfg):
    df = up_data()
    save_state(cfg.state_dir, {"risk": {"peak_equity": 200_000, "halted": False}, "stops": {}, "rearm": []})
    broker = FakeBroker(cash=50_000, positions={"AAA": (10, 100.0), "ZZZ": (5, 10.0)},
                        prices={"AAA": 100.0, "ZZZ": 10.0})
    res = run_once(cfg, broker, fetcher(df))
    assert res.status == "halted"
    assert sorted(broker.closed) == ["AAA", "ZZZ"]
    assert load_state(cfg.state_dir)["risk"]["halted"] is True


def test_market_open_skips_unless_forced(cfg):
    df = up_data()
    broker = FakeBroker(cash=100_000, market_open=True)
    res = run_once(cfg, broker, fetcher(df))
    assert res.status == "market_open" and broker.orders == []
    res = run_once(cfg, broker, fetcher(df), force=True)
    assert res.status == "ok" and len(broker.orders) == 1


def test_skip_symbol_with_open_order(cfg):
    df = up_data()
    broker = FakeBroker(cash=100_000)
    broker.open_orders_symbols.add("AAA")
    run_once(cfg, broker, fetcher(df))
    assert broker.orders == []


def test_jsonl_logger(tmp_path):
    lg = JsonlLogger(tmp_path)
    lg.log("hello", value=1, ts_obj=pd.Timestamp("2024-01-01"))
    rec = json.loads(next(tmp_path.glob("*.jsonl")).read_text().strip())
    assert rec["event"] == "hello" and rec["value"] == 1 and "ts" in rec


@pytest.mark.parametrize("env_paper,live_flag,expected", [
    (True, False, True),
    (False, True, False),
])
def test_resolve_trading_mode(env_paper, live_flag, expected):
    assert resolve_trading_mode(env_paper, live_flag) is expected


@pytest.mark.parametrize("env_paper,live_flag", [(True, True), (False, False)])
def test_resolve_trading_mode_mismatch_raises(env_paper, live_flag):
    with pytest.raises(ValueError):
        resolve_trading_mode(env_paper, live_flag)


def test_config_from_env_and_secret_hidden():
    env = {"ALPACA_API_KEY": "KEY-ABC", "ALPACA_SECRET_KEY": SECRET, "ALPACA_PAPER": "false",
           "TRADER_SYMBOLS": "spy, qqq ,IWM", "TRADER_RISK_PER_TRADE": "0.005",
           "TRADER_SLIPPAGE_BPS": "10"}
    c = Config.from_env(env)
    assert c.symbols == ["SPY", "QQQ", "IWM"]
    assert c.paper is False
    assert c.risk.risk_per_trade == 0.005
    assert c.costs.slippage_bps == 10
    assert SECRET not in repr(c) and "KEY-ABC" not in repr(c)
    d = Config.from_env({})
    assert d.paper is True and d.symbols == ["SPY", "QQQ"]
