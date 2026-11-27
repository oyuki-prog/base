"""リスク管理。

- ポジションサイズ: 1トレードの許容損失 = 口座 × risk_per_trade、ストップ幅 = ATR × atr_stop_mult
- 1銘柄の最大比率、総エクスポージャ上限（レバレッジなし）
- 日次損失上限に達したら当日の新規発注を停止（キルスイッチ）
- 最大ドローダウン上限に達したら全停止（手動で reset_halt するまで解除しない）
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from trader.config import RiskConfig


@dataclass
class RiskState:
    """永続化可能なリスク状態。"""

    peak_equity: float | None = None
    last_equity: float | None = None
    daily_return: float = 0.0
    halted: bool = False
    halt_reason: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "RiskState":
        d = d or {}
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


def _valid(x: float) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x)) and x > 0


class RiskManager:
    def __init__(self, config: RiskConfig | None = None, state: RiskState | None = None):
        self.config = config or RiskConfig()
        self.state = state or RiskState()

    # ---- サイズ計算 -------------------------------------------------------
    def stop_price(self, price: float, atr_value: float) -> float:
        return price - self.config.atr_stop_mult * atr_value

    def position_size(self, equity: float, price: float, atr_value: float,
                      current_exposure: float = 0.0) -> int:
        """新規ロングの株数（整数）を返す。条件を満たさなければ 0。"""
        if not (_valid(equity) and _valid(price) and _valid(atr_value)):
            return 0
        c = self.config
        risk_amount = equity * c.risk_per_trade
        stop_dist = atr_value * c.atr_stop_mult
        by_risk = risk_amount / stop_dist
        by_symbol = equity * c.max_position_pct / price
        room = equity * c.max_total_exposure - max(current_exposure, 0.0)
        by_exposure = max(room, 0.0) / price
        shares = math.floor(min(by_risk, by_symbol, by_exposure) + 1e-9)
        return max(shares, 0)

    # ---- 状態更新 ---------------------------------------------------------
    def update(self, equity: float, prev_equity: float | None = None) -> None:
        """日次の口座評価額で状態を更新する（1日1回呼ぶ）。"""
        st = self.state
        base = prev_equity if prev_equity is not None else st.last_equity
        st.daily_return = (equity / base - 1.0) if base and base > 0 else 0.0
        st.last_equity = equity
        st.peak_equity = equity if st.peak_equity is None else max(st.peak_equity, equity)
        if not st.halted and self.drawdown <= self.config.max_drawdown_limit:
            st.halted = True
            st.halt_reason = (f"最大ドローダウン {self.drawdown:.2%} が上限 "
                              f"{self.config.max_drawdown_limit:.2%} に到達")

    @property
    def drawdown(self) -> float:
        st = self.state
        if not st.peak_equity or st.last_equity is None:
            return 0.0
        return st.last_equity / st.peak_equity - 1.0

    @property
    def halted(self) -> bool:
        return self.state.halted

    @property
    def daily_limit_hit(self) -> bool:
        return self.state.daily_return <= self.config.daily_loss_limit + 1e-12

    def can_open_new(self) -> bool:
        return not self.halted and not self.daily_limit_hit

    def reset_halt(self) -> None:
        """全停止を手動解除する（ピークも現在値にリセット）。"""
        self.state.halted = False
        self.state.halt_reason = None
        self.state.peak_equity = self.state.last_equity
