"""テスト共通: ネットワーク不要の合成データ生成。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


def make_ohlcv(closes: np.ndarray, seed: int = 0, start: str = "2015-01-02") -> pd.DataFrame:
    """終値系列から OHLCV を合成する（営業日インデックス）。"""
    rng = np.random.default_rng(seed)
    n = len(closes)
    idx = pd.bdate_range(start, periods=n, name="Date")
    prev = np.concatenate([[closes[0]], closes[:-1]])
    opens = prev * (1 + rng.normal(0, 0.002, n))
    highs = np.maximum(opens, closes) * (1 + np.abs(rng.normal(0, 0.004, n)))
    lows = np.minimum(opens, closes) * (1 - np.abs(rng.normal(0, 0.004, n)))
    vol = rng.integers(1_000_000, 5_000_000, n).astype(float)
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vol},
        index=idx,
    )


def make_trend(n: int = 800, drift: float = 0.0008, vol: float = 0.01, seed: int = 42,
               start_price: float = 100.0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, n)
    closes = start_price * np.exp(np.cumsum(rets))
    return make_ohlcv(closes, seed=seed)


def make_range(n: int = 800, vol: float = 0.01, seed: int = 7, start_price: float = 100.0) -> pd.DataFrame:
    """平均回帰するレンジ相場（OU過程）。"""
    rng = np.random.default_rng(seed)
    x = np.zeros(n)
    for i in range(1, n):
        x[i] = x[i - 1] * 0.95 + rng.normal(0, vol)
    closes = start_price * np.exp(x)
    return make_ohlcv(closes, seed=seed)


@pytest.fixture
def uptrend() -> pd.DataFrame:
    return make_trend()


@pytest.fixture
def downtrend() -> pd.DataFrame:
    return make_trend(drift=-0.0015, seed=3)


@pytest.fixture
def ranging() -> pd.DataFrame:
    return make_range()
