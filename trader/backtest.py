"""イベント駆動の日次バックテスト。

約定ルール:
- t 日の終値でシグナル・発注内容を確定し、t+1 日の始値で約定（ルックアヘッドなし）。
- 買いは始値×(1+スリッページ)、売りは始値×(1-スリッページ)。手数料も控除。
- ATRストップ: 保有中に安値がストップ価格以下になったら、min(始値, ストップ価格) で決済。
  ストップ後はシグナルが一度 0 に戻るまで再エントリーしない。
- RiskManager によるサイズ計算・日次キルスイッチ・最大DDでの全停止（全決済）。
- 現金不足時は買える株数まで減らす（レバレッジなし）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np
import pandas as pd

from trader.config import CostConfig, RiskConfig
from trader.indicators import atr as atr_fn
from trader.risk import RiskManager
from trader.strategy import Strategy

TRADING_DAYS = 252


@dataclass
class BacktestResult:
    equity: pd.Series
    cash_series: pd.Series
    exposure_series: pd.Series
    fills: list[dict] = field(default_factory=list)
    trades: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    halted: bool = False
    halt_date: pd.Timestamp | None = None
    label: str = ""


# ---------------------------------------------------------------------------
# 指標
# ---------------------------------------------------------------------------
def compute_metrics(equity: pd.Series, trades: list[dict], initial: float | None = None,
                    exposure: pd.Series | None = None) -> dict:
    """成績指標を計算する。initial を渡すと初期資金を起点にする。"""
    eq = equity.astype(float)
    if initial is not None:
        curve = pd.concat([pd.Series([float(initial)]), eq.reset_index(drop=True)], ignore_index=True)
    else:
        curve = eq.reset_index(drop=True)
    rets = curve.pct_change().dropna()
    n = len(rets)
    total = curve.iloc[-1] / curve.iloc[0] - 1.0 if len(curve) else 0.0
    years = n / TRADING_DAYS
    cagr = (curve.iloc[-1] / curve.iloc[0]) ** (1 / years) - 1.0 if years > 0 and curve.iloc[-1] > 0 else float("nan")
    std = rets.std(ddof=1) if n > 1 else 0.0
    ann_vol = std * math.sqrt(TRADING_DAYS) if n > 1 else 0.0
    sharpe = rets.mean() / std * math.sqrt(TRADING_DAYS) if n > 1 and std > 0 else 0.0
    dd = (curve / curve.cummax() - 1.0).min() if len(curve) else 0.0
    pnls = [t["pnl"] for t in trades]
    return {
        "start": equity.index[0] if len(equity) else None,
        "end": equity.index[-1] if len(equity) else None,
        "final_equity": float(curve.iloc[-1]) if len(curve) else float("nan"),
        "total_return": float(total),
        "cagr": float(cagr),
        "ann_vol": float(ann_vol),
        "sharpe": float(sharpe),
        "max_drawdown": float(min(dd, 0.0)),
        "num_trades": len(trades),
        "win_rate": float(np.mean([p > 0 for p in pnls])) if pnls else float("nan"),
        "avg_pnl": float(np.mean(pnls)) if pnls else float("nan"),
        "exposure": float(exposure.mean()) if exposure is not None and len(exposure) else float("nan"),
    }


# ---------------------------------------------------------------------------
# 補助
# ---------------------------------------------------------------------------
def _prepare(data: dict[str, pd.DataFrame], start, end) -> tuple[dict[str, pd.DataFrame], pd.DatetimeIndex]:
    if not data:
        raise ValueError("データが空です")
    trimmed = {}
    for sym, df in data.items():
        missing = {"Open", "High", "Low", "Close"} - set(df.columns)
        if missing:
            raise ValueError(f"{sym}: 列が不足しています {sorted(missing)}")
        d = df.sort_index()
        if end is not None:
            d = d.loc[: pd.Timestamp(end)]
        trimmed[sym] = d
    all_dates = pd.DatetimeIndex(sorted(set().union(*[d.index for d in trimmed.values()])))
    if start is not None:
        all_dates = all_dates[all_dates >= pd.Timestamp(start)]
    if len(all_dates) == 0:
        raise ValueError("指定期間にデータがありません")
    return trimmed, all_dates


def _commission(costs: CostConfig, notional: float) -> float:
    return costs.commission_per_order + abs(notional) * costs.commission_pct


# ---------------------------------------------------------------------------
# 本体
# ---------------------------------------------------------------------------
def run_backtest(data: dict[str, pd.DataFrame], strategy: Strategy, cash: float = 10_000.0,
                 risk: RiskConfig | None = None, costs: CostConfig | None = None,
                 start=None, end=None, label: str = "") -> BacktestResult:
    """バックテストを実行する。

    data には start より前のウォームアップ期間を含めてよい（指標計算に使い、売買は start 以降）。
    """
    risk = risk or RiskConfig()
    costs = costs or CostConfig()
    slip = costs.slippage_bps / 10_000.0
    full, dates = _prepare(data, start, end)
    symbols = list(full)

    # シグナル・ATR は全期間で計算（各値は過去データのみに依存）→ 売買期間に揃える
    arr: dict[str, dict[str, np.ndarray]] = {}
    for sym, df in full.items():
        sig = strategy.generate_signals(df)
        a = atr_fn(df, risk.atr_period)
        aligned = df.reindex(dates)
        arr[sym] = {
            "open": aligned["Open"].to_numpy(float),
            "low": aligned["Low"].to_numpy(float),
            "close": aligned["Close"].to_numpy(float),
            "signal": sig.reindex(dates).to_numpy(float),
            "atr": a.reindex(dates).to_numpy(float),
        }

    cash_initial = float(cash)
    rm = RiskManager(risk)
    positions: dict[str, dict] = {}
    pending: list[dict] = []
    rearm: set[str] = set()
    last_close: dict[str, float] = {}
    fills: list[dict] = []
    trades: list[dict] = []
    eq_list, cash_list, expo_list = [], [], []
    halted, halt_date = False, None

    def close_position(sym: str, price: float, date, reason: str) -> None:
        nonlocal cash
        pos = positions.pop(sym)
        notional = pos["qty"] * price
        comm = _commission(costs, notional)
        cash += notional - comm
        fills.append({"date": date, "symbol": sym, "side": "sell", "qty": pos["qty"],
                      "price": price, "commission": comm, "reason": reason})
        pnl = notional - comm - pos["cost"]
        trades.append({"symbol": sym, "entry_date": pos["entry_date"], "exit_date": date,
                       "qty": pos["qty"], "entry_price": pos["entry_price"], "exit_price": price,
                       "pnl": pnl, "return": pnl / pos["cost"] if pos["cost"] else 0.0,
                       "reason": reason})

    for i, date in enumerate(dates):
        # 1) 前日に決めた注文を本日始値で約定（売り→買いの順）
        orders, pending = pending, []
        for o in sorted(orders, key=lambda x: x["side"] != "sell"):
            sym = o["symbol"]
            op = arr[sym]["open"][i]
            if np.isnan(op):
                continue  # 本日データなし → 取り消し（翌日改めて判断）
            if o["side"] == "sell":
                if sym in positions:
                    close_position(sym, op * (1 - slip), date, o["reason"])
            else:
                price = op * (1 + slip)
                per_share = price * (1 + costs.commission_pct)
                affordable = math.floor(max(cash - costs.commission_per_order, 0.0) / per_share)
                qty = min(o["qty"], affordable)
                if qty <= 0 or sym in positions:
                    continue
                notional = qty * price
                comm = _commission(costs, notional)
                cash -= notional + comm
                positions[sym] = {"qty": qty, "entry_price": price, "entry_date": date,
                                  "stop": o["stop"], "cost": notional + comm}
                fills.append({"date": date, "symbol": sym, "side": "buy", "qty": qty,
                              "price": price, "commission": comm, "reason": o["reason"]})

        # 2) ATRストップ（日中）
        for sym in list(positions):
            low, op = arr[sym]["low"][i], arr[sym]["open"][i]
            stop = positions[sym]["stop"]
            if not np.isnan(low) and low <= stop:
                close_position(sym, min(op, stop) * (1 - slip), date, "stop")
                rearm.add(sym)

        # 3) 終値で時価評価
        for sym in symbols:
            c = arr[sym]["close"][i]
            if not np.isnan(c):
                last_close[sym] = c
        pos_value = sum(p["qty"] * last_close[s] for s, p in positions.items())
        equity = cash + pos_value
        eq_list.append(equity)
        cash_list.append(cash)
        expo_list.append(pos_value / equity if equity > 0 else 0.0)

        # 4) リスク状態更新
        if i == 0:
            rm.update(equity, prev_equity=float(cash_initial))
        else:
            rm.update(equity)

        if halted:
            continue
        if rm.halted:
            halted, halt_date = True, date
            pending = [{"symbol": s, "side": "sell", "qty": p["qty"], "reason": "halt"}
                       for s, p in positions.items()]
            continue

        # 5) 翌日の注文を決定
        selling: set[str] = set()
        candidates: list[str] = []
        for sym in symbols:
            sig = arr[sym]["signal"][i]
            if np.isnan(sig) or np.isnan(arr[sym]["close"][i]):
                continue
            if sig <= 0:
                rearm.discard(sym)
                if sym in positions:
                    pending.append({"symbol": sym, "side": "sell", "qty": positions[sym]["qty"],
                                    "reason": "signal"})
                    selling.add(sym)
            elif sym not in positions and sym not in rearm:
                candidates.append(sym)

        if candidates and rm.can_open_new():
            exposure = sum(p["qty"] * last_close[s] for s, p in positions.items() if s not in selling)
            for sym in candidates:
                c, a = arr[sym]["close"][i], arr[sym]["atr"][i]
                qty = rm.position_size(equity, c, a, current_exposure=exposure)
                if qty > 0:
                    pending.append({"symbol": sym, "side": "buy", "qty": qty, "reason": "signal",
                                    "stop": rm.stop_price(c, a)})
                    exposure += qty * c

    equity_s = pd.Series(eq_list, index=dates, name="equity")
    expo_s = pd.Series(expo_list, index=dates, name="exposure")
    res = BacktestResult(
        equity=equity_s,
        cash_series=pd.Series(cash_list, index=dates, name="cash"),
        exposure_series=expo_s,
        fills=fills, trades=trades, halted=halted, halt_date=halt_date,
        label=label or repr(strategy),
    )
    res.metrics = compute_metrics(equity_s, trades, initial=cash_initial, exposure=expo_s)
    return res


# ---------------------------------------------------------------------------
# ベンチマーク・期間分割
# ---------------------------------------------------------------------------
def buy_and_hold(data: dict[str, pd.DataFrame], cash: float = 10_000.0,
                 costs: CostConfig | None = None, start=None, end=None) -> BacktestResult:
    """同期間・等金額のバイ&ホールド（初日の始値で買い、最後まで保有）。"""
    costs = costs or CostConfig()
    slip = costs.slippage_bps / 10_000.0
    full, dates = _prepare(data, start, end)
    budget = cash / len(full)
    remaining = float(cash)
    holdings: dict[str, int] = {}
    fills = []
    closes = pd.DataFrame({s: df["Close"].reindex(dates) for s, df in full.items()}).ffill()
    for sym, df in full.items():
        d = df.loc[df.index >= dates[0]]
        if d.empty:
            continue
        price = d["Open"].iloc[0] * (1 + slip)
        qty = math.floor(max(budget - costs.commission_per_order, 0) / (price * (1 + costs.commission_pct)))
        if qty <= 0:
            continue
        notional = qty * price
        remaining -= notional + _commission(costs, notional)
        holdings[sym] = qty
        fills.append({"date": d.index[0], "symbol": sym, "side": "buy", "qty": qty,
                      "price": price, "commission": _commission(costs, notional), "reason": "buy_hold"})
    # 各銘柄の初回約定日より前は保有していないものとして扱う
    pos_value = pd.Series(0.0, index=dates)
    for sym, qty in holdings.items():
        first = next(f["date"] for f in fills if f["symbol"] == sym)
        v = (closes[sym] * qty).where(dates >= first, 0.0).fillna(0.0)
        pos_value = pos_value + v
    spent_before = pd.Series(0.0, index=dates)
    for f in fills:
        spent_before = spent_before + np.where(dates >= f["date"], f["qty"] * f["price"] + f["commission"], 0.0)
    cash_s = cash - spent_before
    equity = (cash_s + pos_value).rename("equity")
    expo = (pos_value / equity).rename("exposure")
    res = BacktestResult(equity=equity, cash_series=cash_s.rename("cash"), exposure_series=expo,
                         fills=fills, trades=[], label="Buy&Hold")
    res.metrics = compute_metrics(equity, [], initial=cash, exposure=expo)
    return res


def split_backtest(data: dict[str, pd.DataFrame], strategy: Strategy, split_date,
                   start=None, end=None, **kwargs) -> dict[str, BacktestResult]:
    """期間を in-sample / out-of-sample に分割して、それぞれ独立にバックテストする。"""
    split = pd.Timestamp(split_date)
    ins = run_backtest(data, strategy, start=start, end=split - pd.Timedelta(days=1),
                       label="in-sample", **kwargs)
    oos = run_backtest(data, strategy, start=split, end=end, label="out-of-sample", **kwargs)
    return {"in_sample": ins, "out_of_sample": oos}


def walk_forward(data: dict[str, pd.DataFrame], strategy_factory: Callable[..., Strategy],
                 param_grid: Iterable[dict], n_splits: int = 4, warmup: int = 250,
                 metric: str = "sharpe", start=None, end=None, **kwargs) -> list[dict]:
    """ローリング型ウォークフォワード分析。

    ウォームアップ後の期間を n_splits+1 個に等分し、k 番目の区間でパラメータを選び
    （metric 最大）、k+1 番目の区間（未使用データ）で検証する。
    """
    grid = list(param_grid)
    if not grid:
        raise ValueError("param_grid が空です")
    _, dates = _prepare(data, None, end)
    usable = dates[warmup:]
    if start is not None:
        usable = usable[usable >= pd.Timestamp(start)]
    if len(usable) < (n_splits + 1) * 20:
        raise ValueError("ウォークフォワードにはデータが不足しています")
    chunks = np.array_split(np.arange(len(usable)), n_splits + 1)
    folds = []
    for k in range(n_splits):
        tr, te = usable[chunks[k]], usable[chunks[k + 1]]
        best, best_score, best_res = None, -np.inf, None
        for params in grid:
            r = run_backtest(data, strategy_factory(**params), start=tr[0], end=tr[-1], **kwargs)
            score = r.metrics.get(metric, float("nan"))
            score = -np.inf if score is None or np.isnan(score) else score
            if best is None or score > best_score:
                best, best_score, best_res = params, score, r
        test = run_backtest(data, strategy_factory(**best), start=te[0], end=te[-1],
                            label=f"fold{k + 1}-test", **kwargs)
        folds.append({"fold": k + 1, "params": best, "train_start": tr[0], "train_end": tr[-1],
                      "test_start": te[0], "test_end": te[-1], "train": best_res, "test": test})
    return folds
