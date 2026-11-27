"""テクニカル指標（pandas の純関数）。

いずれも t 日の値は t 日以前のデータのみから計算される（ルックアヘッドなし）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(series: pd.Series, period: int) -> pd.Series:
    """単純移動平均。"""
    return series.rolling(window=period, min_periods=period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    """指数移動平均（alpha = 2/(period+1)、最初の period-1 本は NaN）。"""
    out = series.ewm(span=period, adjust=False).mean()
    out.iloc[: period - 1] = np.nan
    return out


def _wilder(series: pd.Series, period: int) -> pd.Series:
    """ワイルダーの平滑化（alpha = 1/period）。"""
    return series.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """RSI（ワイルダー方式）。0〜100。"""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = _wilder(gain.iloc[1:], period).reindex(close.index)
    avg_loss = _wilder(loss.iloc[1:], period).reindex(close.index)
    rs = avg_gain / avg_loss
    out = 100.0 - 100.0 / (1.0 + rs)
    # 損失ゼロ → 100、利益ゼロ → 0
    out = out.where(avg_loss != 0, 100.0)
    out = out.where(~((avg_gain == 0) & (avg_loss != 0)), 0.0)
    out = out.where(~((avg_gain == 0) & (avg_loss == 0)), 50.0)
    return out.where(avg_gain.notna() & avg_loss.notna())


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["Close"].shift(1)
    ranges = pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev_close).abs(), (df["Low"] - prev_close).abs()],
        axis=1,
    )
    return ranges.max(axis=1, skipna=True)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ATR（ワイルダー方式）。最初の period-1 本は NaN。"""
    return _wilder(true_range(df), period)
