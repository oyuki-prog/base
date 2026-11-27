"""売買戦略。

generate_signals(df) は各日の「目標ポジション」(0=ノーポジ, 1=ロング) を返す。
シグナルはその日の終値で確定し、翌営業日の始値で約定する前提。
t 日のシグナルは t 日以前のデータだけで決まる（ルックアヘッド禁止。テストで検証）。
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd

from trader.indicators import rsi, sma


class Strategy(ABC):
    """戦略の抽象基底クラス。"""

    name: str = "base"

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        """OHLCV の DataFrame から、各日の目標ポジション(0/1)の Series を返す。"""

    def params(self) -> dict:
        return {}

    def __repr__(self) -> str:
        p = ", ".join(f"{k}={v}" for k, v in self.params().items())
        return f"{type(self).__name__}({p})"


class TrendFollowing(Strategy):
    """トレンドフォロー: 短期SMA > 長期SMA かつ 終値 > レジームSMA でロング。"""

    name = "trend"

    def __init__(self, short: int = 20, long: int = 100, regime: int = 200):
        if short >= long:
            raise ValueError("short は long より小さくしてください")
        self.short = short
        self.long = long
        self.regime = regime

    def params(self) -> dict:
        return {"short": self.short, "long": self.long, "regime": self.regime}

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["Close"]
        s = sma(close, self.short)
        l = sma(close, self.long)
        r = sma(close, self.regime)
        cond = (s > l) & (close > r)  # NaN との比較は False → ウォームアップ中はノーポジ
        return cond.astype("int64").rename("signal")


class RSIMeanReversion(Strategy):
    """RSI(2) 逆張り: 終値 > レジームSMA の上昇相場で RSI < entry で買い、
    RSI > exit_rsi または max_hold 日保有で手仕舞い。"""

    name = "rsi"

    def __init__(self, rsi_period: int = 2, entry: float = 10.0, exit_rsi: float = 70.0,
                 max_hold: int = 5, regime: int = 200):
        self.rsi_period = rsi_period
        self.entry = entry
        self.exit_rsi = exit_rsi
        self.max_hold = max_hold
        self.regime = regime

    def params(self) -> dict:
        return {"rsi_period": self.rsi_period, "entry": self.entry, "exit_rsi": self.exit_rsi,
                "max_hold": self.max_hold, "regime": self.regime}

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["Close"]
        r = rsi(close, self.rsi_period).to_numpy()
        reg = (close > sma(close, self.regime)).to_numpy()
        out = np.zeros(len(df), dtype="int64")
        in_pos = False
        held = 0
        # 状態を持つため逐次処理（各ステップは過去の情報のみ参照）
        for i in range(len(df)):
            if in_pos:
                held += 1
                if (not np.isnan(r[i]) and r[i] > self.exit_rsi) or held >= self.max_hold:
                    in_pos = False
                    held = 0
            elif reg[i] and not np.isnan(r[i]) and r[i] < self.entry:
                in_pos = True
                held = 0
            out[i] = 1 if in_pos else 0
        return pd.Series(out, index=df.index, name="signal")


STRATEGIES = {"trend": TrendFollowing, "rsi": RSIMeanReversion}


def get_strategy(name: str, **params) -> Strategy:
    try:
        cls = STRATEGIES[name]
    except KeyError:
        raise ValueError(f"未知の戦略です: {name!r}（選択肢: {', '.join(STRATEGIES)}）") from None
    return cls(**params)
