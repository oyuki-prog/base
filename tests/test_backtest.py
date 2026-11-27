import numpy as np
import pandas as pd
import pytest

from trader.backtest import (BacktestResult, buy_and_hold, compute_metrics, run_backtest,
                             split_backtest, walk_forward)
from trader.config import CostConfig, RiskConfig
from trader.strategy import Strategy, TrendFollowing
from tests.conftest import make_ohlcv, make_trend


class AlwaysLong(Strategy):
    name = "always"

    def generate_signals(self, df):
        return pd.Series(1, index=df.index, dtype="int64")


class Never(Strategy):
    name = "never"

    def generate_signals(self, df):
        return pd.Series(0, index=df.index, dtype="int64")


def test_runs_and_reports_metrics(uptrend):
    res = run_backtest({"AAA": uptrend}, TrendFollowing(), cash=10_000)
    assert isinstance(res, BacktestResult)
    m = res.metrics
    for k in ["total_return", "cagr", "ann_vol", "sharpe", "max_drawdown", "num_trades",
              "win_rate", "avg_pnl", "exposure"]:
        assert k in m
    assert m["num_trades"] >= 1
    assert m["max_drawdown"] <= 0
    assert 0 <= m["exposure"] <= 1.0 + 1e-9
    assert len(res.equity) == len(uptrend)


def test_never_trades_keeps_cash(uptrend):
    res = run_backtest({"AAA": uptrend}, Never(), cash=10_000)
    assert res.metrics["num_trades"] == 0
    assert res.equity.iloc[-1] == pytest.approx(10_000)


def test_fill_at_next_open_with_slippage():
    df = make_trend(n=60, seed=1)
    risk = RiskConfig(risk_per_trade=1.0, max_position_pct=0.5, atr_period=5)
    res = run_backtest({"AAA": df}, AlwaysLong(), cash=10_000, risk=risk,
                       costs=CostConfig(slippage_bps=10, commission_per_order=0))
    first = res.fills[0]
    # ATR(5) が確定するのは index 4 → 約定は index 5 の始値
    assert first["date"] == df.index[5]
    assert first["price"] == pytest.approx(df["Open"].iloc[5] * 1.001)
    assert first["side"] == "buy"


def test_costs_reduce_performance(uptrend):
    cheap = run_backtest({"AAA": uptrend}, TrendFollowing(), costs=CostConfig(slippage_bps=0))
    pricey = run_backtest({"AAA": uptrend}, TrendFollowing(),
                          costs=CostConfig(slippage_bps=50, commission_per_order=5))
    assert pricey.equity.iloc[-1] < cheap.equity.iloc[-1]


def test_atr_stop_loss_triggers_on_crash():
    closes = np.concatenate([np.full(40, 100.0), np.full(20, 60.0)])
    df = make_ohlcv(closes, seed=2)
    df["Close"] = closes
    df.loc[df.index[40], ["Open", "High", "Low"]] = [70.0, 72.0, 60.0]
    res = run_backtest({"AAA": df}, AlwaysLong(), cash=10_000,
                       risk=RiskConfig(atr_period=5))
    stops = [f for f in res.fills if f["reason"] == "stop"]
    assert len(stops) == 1
    # ギャップダウンで始値がストップを下回る → 始値で約定
    assert stops[0]["date"] == df.index[40]
    assert stops[0]["price"] == pytest.approx(70.0 * (1 - 0.0005))
    # ストップ後はシグナルが0に戻るまで再エントリーしない
    assert all(f["date"] <= df.index[40] for f in res.fills)


def test_no_leverage(uptrend):
    data = {f"S{i}": make_trend(seed=i) for i in range(8)}
    res = run_backtest(data, AlwaysLong(), cash=10_000,
                       risk=RiskConfig(risk_per_trade=1.0, max_position_pct=0.5))
    assert (res.exposure_series <= 1.0 + 1e-6).all()
    assert (res.cash_series >= -1e-6).all()


def test_max_drawdown_halt_liquidates():
    closes = np.concatenate([np.full(30, 100.0), np.linspace(100, 50, 30), np.full(20, 50.0)])
    df = make_ohlcv(closes, seed=5)
    res = run_backtest({"AAA": df}, AlwaysLong(), cash=10_000,
                       risk=RiskConfig(risk_per_trade=1.0, max_position_pct=1.0,
                                       atr_stop_mult=100, atr_period=5,
                                       max_drawdown_limit=-0.10, daily_loss_limit=-1.0))
    assert res.halted
    assert any(f["reason"] == "halt" for f in res.fills)
    assert res.metrics["max_drawdown"] > -0.2


def test_trading_period_with_warmup(uptrend):
    start = uptrend.index[300]
    res = run_backtest({"AAA": uptrend}, TrendFollowing(), start=start)
    assert res.equity.index[0] == start
    assert all(f["date"] >= start for f in res.fills)


def test_buy_and_hold(uptrend):
    bh = buy_and_hold({"AAA": uptrend}, cash=10_000)
    expected = uptrend["Close"].iloc[-1] / uptrend["Open"].iloc[0] - 1
    assert bh.metrics["total_return"] == pytest.approx(expected, rel=0.02)


def test_compute_metrics_simple():
    idx = pd.bdate_range("2020-01-01", periods=253)
    eq = pd.Series(np.linspace(100, 110, 253), index=idx)
    m = compute_metrics(eq, trades=[])
    assert m["total_return"] == pytest.approx(0.10)
    assert m["cagr"] == pytest.approx(0.10, abs=0.01)
    assert m["max_drawdown"] == 0
    assert m["sharpe"] > 0


def test_split_and_walk_forward(uptrend):
    split = uptrend.index[500]
    out = split_backtest({"AAA": uptrend}, TrendFollowing(), split_date=split)
    assert out["in_sample"].equity.index[-1] < split
    assert out["out_of_sample"].equity.index[0] == split

    grid = [{"short": 10, "long": 50}, {"short": 20, "long": 100}]
    folds = walk_forward({"AAA": make_trend(n=1200)}, TrendFollowing, grid, n_splits=3)
    assert len(folds) == 3
    for f in folds:
        assert f["params"] in grid
        assert f["train_end"] < f["test_start"]
        assert isinstance(f["test"], BacktestResult)
