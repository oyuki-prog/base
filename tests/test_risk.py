import pytest

from trader.config import RiskConfig
from trader.risk import RiskManager, RiskState


def rm(**kw):
    return RiskManager(RiskConfig(**kw))


def test_default_risk_config():
    c = RiskConfig()
    assert c.risk_per_trade == 0.01
    assert c.atr_stop_mult == 2.0
    assert c.max_position_pct == 0.20
    assert c.max_total_exposure == 1.0
    assert c.daily_loss_limit == -0.03
    assert c.max_drawdown_limit == -0.15


def test_atr_based_sizing():
    # 口座10万ドル, 1%=1000ドルの許容損失, ATR=2.5 → ストップ幅5ドル → 200株
    # 最大比率20%=2万ドル / 50ドル = 400株 → 200株が採用
    assert rm().position_size(100_000, 50.0, 2.5) == 200


def test_sizing_capped_by_max_position_pct():
    # ATRが小さいと 1000/(0.1*2)=5000株 だが 20%上限 20000/50=400株
    assert rm().position_size(100_000, 50.0, 0.1) == 400


def test_sizing_capped_by_total_exposure():
    # 既に9万ドル保有 → 残り1万ドル / 50 = 200株
    assert rm().position_size(100_000, 50.0, 0.1, current_exposure=90_000) == 200
    assert rm().position_size(100_000, 50.0, 0.1, current_exposure=100_000) == 0


def test_sizing_invalid_inputs_return_zero():
    r = rm()
    assert r.position_size(100_000, 50.0, 0.0) == 0
    assert r.position_size(100_000, 50.0, float("nan")) == 0
    assert r.position_size(0, 50.0, 1.0) == 0
    assert r.position_size(100_000, 0.0, 1.0) == 0


def test_stop_price():
    assert rm().stop_price(100.0, 3.0) == pytest.approx(94.0)


def test_daily_loss_kill_switch():
    r = rm()
    r.update(100_000)
    assert r.can_open_new()
    r.update(96_900)  # -3.1%
    assert not r.can_open_new()
    assert not r.halted
    r.update(97_500)  # 翌日は回復(+0.6%) → 新規発注再開
    assert r.can_open_new()


def test_daily_loss_with_explicit_prev_equity():
    r = rm()
    r.update(97_000, prev_equity=100_000)  # ちょうど -3%
    assert not r.can_open_new()


def test_max_drawdown_halts_permanently():
    r = rm()
    r.update(100_000)
    for eq in [98_000, 96_000, 94_000, 92_000, 90_000, 88_000, 86_000, 84_000]:
        r.update(eq)
    assert r.drawdown < -0.15
    assert r.halted
    assert not r.can_open_new()
    r.update(200_000)  # 回復しても手動リセットまで停止のまま
    assert r.halted
    r.reset_halt()
    assert not r.halted


def test_state_roundtrip():
    r = rm()
    r.update(100_000)
    r.update(80_000)
    d = r.state.to_dict()
    r2 = RiskManager(RiskConfig(), RiskState.from_dict(d))
    assert r2.halted and r2.state.peak_equity == 100_000
