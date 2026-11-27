import numpy as np
import pandas as pd
import pytest

from trader.indicators import atr, ema, rsi, sma


def test_sma_known_values():
    s = pd.Series([1.0, 2, 3, 4, 5])
    out = sma(s, 3)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])
    assert out.iloc[2:].tolist() == [2.0, 3.0, 4.0]


def test_ema_matches_recursive_formula():
    s = pd.Series([10.0, 11, 12, 11, 13, 14])
    out = ema(s, 3)
    alpha = 2 / (3 + 1)
    expected = [s.iloc[0]]
    for v in s.iloc[1:]:
        expected.append(alpha * v + (1 - alpha) * expected[-1])
    # 最初の period-1 本は NaN（ウォームアップ）
    assert out.iloc[:2].isna().all()
    np.testing.assert_allclose(out.iloc[2:].values, expected[2:])


def test_rsi_bounds_and_extremes(uptrend):
    r = rsi(uptrend["Close"], 14).dropna()
    assert ((r >= 0) & (r <= 100)).all()
    up = pd.Series(np.arange(1, 30, dtype=float))
    assert rsi(up, 2).dropna().iloc[-1] == pytest.approx(100.0)
    down = pd.Series(np.arange(30, 1, -1, dtype=float))
    assert rsi(down, 2).dropna().iloc[-1] == pytest.approx(0.0)


def test_atr_constant_range():
    n = 50
    df = pd.DataFrame({
        "Open": np.full(n, 100.0), "High": np.full(n, 101.0),
        "Low": np.full(n, 99.0), "Close": np.full(n, 100.0),
    })
    out = atr(df, 14)
    assert out.iloc[:13].isna().all()
    np.testing.assert_allclose(out.iloc[13:].values, 2.0)


@pytest.mark.parametrize("fn", [
    lambda df: sma(df["Close"], 20),
    lambda df: ema(df["Close"], 20),
    lambda df: rsi(df["Close"], 2),
    lambda df: atr(df, 14),
])
def test_indicators_have_no_lookahead(uptrend, fn):
    full = fn(uptrend)
    for t in [50, 200, 500]:
        part = fn(uptrend.iloc[: t + 1])
        np.testing.assert_allclose(part.values, full.iloc[: t + 1].values, equal_nan=True)
