"""ライブ（ペーパー/実弾）実行。日足戦略なので 1日1回（米国市場のクローズ後〜寄り付き前）に実行する想定。

run_once の流れ:
  市場状況確認 → 口座/リスク状態更新 → データ取得 → シグナル → リスクチェック → 目標との差分を発注（day 注文）
すべての行動は logs/ に JSONL で記録する（APIキーは記録しない）。
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from trader.broker import Broker
from trader.config import Config
from trader.indicators import atr as atr_fn
from trader.risk import RiskManager, RiskState
from trader.strategy import Strategy, get_strategy

STATE_FILE = "state.json"


# ---------------------------------------------------------------------------
# 実行モード（ペーパー / 実弾）
# ---------------------------------------------------------------------------
def resolve_trading_mode(env_paper: bool, live_flag: bool) -> bool:
    """paper（True/False）を返す。実弾は ALPACA_PAPER=false かつ --live の両方が必要。"""
    if env_paper and not live_flag:
        return True
    if not env_paper and live_flag:
        return False
    if env_paper and live_flag:
        raise ValueError("--live が指定されましたが ALPACA_PAPER=false ではありません。"
                         "実弾取引には ALPACA_PAPER=false と --live の両方が必要です。")
    raise ValueError("ALPACA_PAPER=false ですが --live が指定されていません。"
                     "誤発注防止のため停止します（ペーパーで動かすなら ALPACA_PAPER=true）。")


# ---------------------------------------------------------------------------
# ログ・状態
# ---------------------------------------------------------------------------
class JsonlLogger:
    """1行1イベントの JSONL ロガー（日付ごとにファイルを分ける）。"""

    def __init__(self, log_dir: str | Path):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **fields) -> dict:
        now = datetime.now(timezone.utc)
        rec = {"ts": now.isoformat(), "event": event, **fields}
        path = self.log_dir / f"trader-{now:%Y%m%d}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        return rec


def _default_state() -> dict:
    return {"risk": {}, "stops": {}, "rearm": []}


def load_state(state_dir: str | Path) -> dict:
    p = Path(state_dir) / STATE_FILE
    if not p.exists():
        return _default_state()
    st = json.loads(p.read_text(encoding="utf-8"))
    base = _default_state()
    base.update(st)
    return base


def save_state(state_dir: str | Path, state: dict) -> None:
    d = Path(state_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(d / STATE_FILE)


# ---------------------------------------------------------------------------
@dataclass
class PlannedOrder:
    symbol: str
    side: str
    qty: int
    reason: str
    order_type: str = "market"
    limit_price: float | None = None
    ref_price: float | None = None
    stop: float | None = None


@dataclass
class RunResult:
    status: str                                   # ok | market_open | blocked | halted
    planned: list[PlannedOrder] = field(default_factory=list)
    submitted: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _valid(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def run_once(cfg: Config, broker: Broker, fetch_data: Callable[[list[str]], dict[str, pd.DataFrame]],
             dry_run: bool = False, force: bool = False, strategy: Strategy | None = None,
             logger: JsonlLogger | None = None, echo: Callable[[str], None] = lambda s: None) -> RunResult:
    """1回分の売買判断と発注を行う。"""
    logger = logger or JsonlLogger(cfg.log_dir)
    strategy = strategy or get_strategy(cfg.strategy)
    logger.log("run_start", paper=getattr(broker, "paper", None), dry_run=dry_run,
               symbols=cfg.symbols, strategy=repr(strategy), order_type=cfg.order_type)

    def finish(res: RunResult) -> RunResult:
        logger.log("run_end", status=res.status, planned=len(res.planned),
                   submitted=len(res.submitted), errors=res.errors)
        return res

    # 1) 市場状況
    if broker.is_market_open() and not force:
        msg = "市場が開いています。日足戦略は引け後〜寄り付き前に実行してください（強制するなら --force）。"
        logger.log("market_open_skip", message=msg)
        echo(msg)
        return finish(RunResult(status="market_open"))

    # 2) 口座・リスク状態
    account = broker.get_account()
    logger.log("account", equity=account.equity, cash=account.cash,
               buying_power=account.buying_power, last_equity=account.last_equity)
    if account.trading_blocked:
        logger.log("trading_blocked")
        echo("口座が取引停止状態です。")
        return finish(RunResult(status="blocked"))

    state = load_state(cfg.state_dir)
    stops: dict[str, float] = dict(state.get("stops") or {})
    rearm: set[str] = set(state.get("rearm") or [])
    rm = RiskManager(cfg.risk, RiskState.from_dict(state.get("risk")))
    rm.update(account.equity, prev_equity=account.last_equity)
    logger.log("risk_status", daily_return=rm.state.daily_return, drawdown=rm.drawdown,
               peak_equity=rm.state.peak_equity, halted=rm.halted, can_open_new=rm.can_open_new())
    echo(f"口座評価額 ${account.equity:,.2f} / 日次 {rm.state.daily_return:+.2%} / DD {rm.drawdown:.2%}")

    positions = {p.symbol: p for p in broker.get_positions() if p.qty != 0}

    def persist() -> None:
        if not dry_run:
            save_state(cfg.state_dir, {"risk": rm.state.to_dict(), "stops": stops,
                                       "rearm": sorted(rearm)})

    # 3) 最大DD到達 → 全停止（全ポジション決済）
    if rm.halted:
        res = RunResult(status="halted")
        logger.log("halted", reason=rm.state.halt_reason)
        echo(f"全停止中: {rm.state.halt_reason}。全ポジションを決済します。"
             f"再開するには {Path(cfg.state_dir) / STATE_FILE} を確認のうえ手動でリセットしてください。")
        for sym, p in positions.items():
            po = PlannedOrder(symbol=sym, side="sell", qty=abs(p.qty), reason="halt")
            res.planned.append(po)
            logger.log("planned_order", **asdict(po))
            if dry_run:
                continue
            try:
                o = broker.close_position(sym)
                res.submitted.append({"symbol": sym, "id": getattr(o, "id", None)})
                logger.log("position_closed", symbol=sym, order_id=getattr(o, "id", None))
                stops.pop(sym, None)
            except Exception as e:  # noqa: BLE001
                res.errors.append(f"{sym}: {e}")
                logger.log("order_error", symbol=sym, error=str(e))
        persist()
        return finish(res)

    # 4) データ・シグナル
    data = fetch_data(cfg.symbols)
    open_syms = broker.get_open_order_symbols()
    res = RunResult(status="ok")
    sells: list[PlannedOrder] = []
    candidates: list[tuple[str, float, float]] = []
    for sym in cfg.symbols:
        df = data.get(sym)
        if df is None or len(df) < 2:
            logger.log("data_missing", symbol=sym)
            echo(f"{sym}: データ不足のためスキップ")
            continue
        sig = int(strategy.generate_signals(df).iloc[-1])
        close = float(df["Close"].iloc[-1])
        a = float(atr_fn(df, cfg.risk.atr_period).iloc[-1])
        logger.log("signal", symbol=sym, bar_date=df.index[-1], signal=sig, close=close, atr=a)
        if sym in open_syms:
            logger.log("skip_open_order", symbol=sym)
            echo(f"{sym}: 未約定の注文があるためスキップ")
            continue
        held = positions.get(sym)
        if held is not None and held.qty > 0:
            stop = stops.get(sym)
            if stop is None and _valid(a):
                stop = held.avg_entry_price - cfg.risk.atr_stop_mult * a
                stops[sym] = stop
            if sig == 0:
                rearm.discard(sym)
                sells.append(PlannedOrder(sym, "sell", int(held.qty), "signal", ref_price=close))
            elif stop is not None and close <= stop:
                rearm.add(sym)
                sells.append(PlannedOrder(sym, "sell", int(held.qty), "stop", ref_price=close, stop=stop))
        else:
            if sig == 0:
                rearm.discard(sym)
                stops.pop(sym, None)
            elif sym in rearm:
                logger.log("skip_rearm", symbol=sym, message="ストップ後、シグナルが0に戻るまで再エントリーしない")
            else:
                candidates.append((sym, close, a))

    buys: list[PlannedOrder] = []
    if candidates:
        if not rm.can_open_new():
            logger.log("kill_switch", daily_return=rm.state.daily_return,
                       limit=cfg.risk.daily_loss_limit, skipped=[c[0] for c in candidates])
            echo(f"日次損失 {rm.state.daily_return:+.2%} が上限に到達。新規発注を停止します。")
        else:
            selling = {o.symbol for o in sells}
            exposure = sum(abs(p.market_value) for s, p in positions.items() if s not in selling)
            for sym, close, a in candidates:
                qty = rm.position_size(account.equity, close, a, current_exposure=exposure)
                if qty <= 0:
                    logger.log("size_zero", symbol=sym, close=close, atr=a)
                    continue
                buys.append(PlannedOrder(sym, "buy", qty, "signal", ref_price=close,
                                         stop=rm.stop_price(close, a)))
                exposure += qty * close

    # 5) 発注
    off = cfg.limit_offset_bps / 10_000.0
    for po in sells + buys:
        po.order_type = cfg.order_type
        if cfg.order_type == "limit" and po.ref_price:
            mult = 1 + off if po.side == "buy" else 1 - off
            po.limit_price = round(po.ref_price * mult, 2)
        res.planned.append(po)
        logger.log("planned_order", **asdict(po))
        lp = f" 指値 ${po.limit_price:.2f}" if po.limit_price else ""
        echo(f"{'[DRY-RUN] ' if dry_run else ''}{po.side.upper()} {po.symbol} {po.qty}株 "
             f"({po.order_type}{lp}, 理由: {po.reason})")
        if dry_run:
            continue
        try:
            o = broker.submit_order(po.symbol, po.qty, po.side, order_type=po.order_type,
                                    limit_price=po.limit_price, time_in_force="day")
        except Exception as e:  # noqa: BLE001
            res.errors.append(f"{po.symbol}: {e}")
            logger.log("order_error", symbol=po.symbol, error=str(e))
            echo(f"{po.symbol}: 発注エラー {e}")
            continue
        res.submitted.append({"symbol": po.symbol, "id": o.id, "side": po.side, "qty": po.qty})
        logger.log("order_submitted", symbol=po.symbol, order_id=o.id, side=po.side,
                   qty=po.qty, status=o.status)
        if po.side == "buy":
            stops[po.symbol] = po.stop
        else:
            stops.pop(po.symbol, None)

    if not res.planned:
        echo("発注予定はありません。")
    persist()
    return finish(res)
