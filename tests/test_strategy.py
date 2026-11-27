import numpy as np
import pandas as pd
import pytest

from trader.strategy import RSIMeanReversion, TrendFollowing, get_strategy


def test_trend_defaults():
    s = TrendFollowing()
    assert (s.short, s.long, s.regime) == (20, 100, 200)


def test_trend_long_in_uptrend_flat_in_downtrend(uptrend, downtrend):
    s = TrendFollowing()
    up = s.generate_signals(uptrend)
    down = s.generate_signals(downtrend)
    assert set(up.unique()) <= {0, 1}
    assert up.iloc[:199].eq(0).all()  # 200日SMAが出るまではノーポジ
    assert up.iloc[250:].mean() > 0.5
    assert down.iloc[250:].mean() < 0.05


def test_signals_index_matches_input(uptrend):
    for s in [TrendFollowing(), RSIMeanReversion()]:
        sig = s.generate_signals(uptrend)
        assert sig.index.equals(uptrend.index)
        assert sig.dtype.kind in "iu"


@pytest.mark.parametrize("strategy", [TrendFollowing(), RSIMeanReversion(),
                                      TrendFollowing(short=5, long=10, regime=20)])
@pytest.mark.parametrize("which", ["uptrend", "ranging"])
def test_no_lookahead(strategy, which, request):
    """t 日までのデータだけで計算したシグナルと、全データで計算したシグナルの t 日目が一致する。"""
    df = request.getfixturevalue(which)
    full = strategy.generate_signals(df)
    for t in range(210, len(df), 37):
        part = strategy.generate_signals(df.iloc[: t + 1])
        assert part.iloc[-1] == full.iloc[t], f"t={t}"
        assert part.equals(full.iloc[: t + 1])


def test_future_change_does_not_affect_past(uptrend):
    s = TrendFollowing()
    base = s.generate_signals(uptrend)
    mod = uptrend.copy()
    mod.iloc[600:, :4] *= 0.3  # 未来を暴落させる
    changed = s.generate_signals(mod)
    assert base.iloc[:600].equals(changed.iloc[:600])


def test_rsi_entries_only_in_regime_and_low_rsi(uptrend):
    from trader.indicators import rsi, sma
    s = RSIMeanReversion()
    sig = s.generate_signals(uptrend)
    r = rsi(uptrend["Close"], 2)
    reg = uptrend["Close"] > sma(uptrend["Close"], 200)
    entries = sig.diff().fillna(sig.iloc[0]) == 1
    assert entries.sum() > 0
    assert (r[entries] < s.entry).all()
    assert reg[entries].all()


def test_rsi_max_hold_respected(uptrend):
    s = RSIMeanReversion(exit_rsi=101, max_hold=3)  # RSIでは手仕舞わない→N日で必ず手仕舞う
    sig = s.generate_signals(uptrend).values
    run = 0
    for v in sig:
        run = run + 1 if v == 1 else 0
        assert run <= 3


def test_rsi_exit_on_high_rsi():
    # 上昇相場の押し目→急反発でRSI(2)>70となり翌日以降ノーポジ
    closes = np.concatenate([np.linspace(50, 100, 240), [97, 94, 96, 99, 101, 103]])
    from tests.conftest import make_ohlcv
    df = make_ohlcv(closes)
    df["Close"] = closes
    sig = RSIMeanReversion(max_hold=10).generate_signals(df)
    assert sig.iloc[241] == 1  # 下落2日目でエントリー
    assert sig.iloc[-1] == 0


def test_get_strategy():
    assert isinstance(get_strategy("trend"), TrendFollowing)
    assert isinstance(get_strategy("rsi"), RSIMeanReversion)
    with pytest.raises(ValueError):
        get_strategy("unknown")
