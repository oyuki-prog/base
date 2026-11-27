"""設定（dataclass）。環境変数（.env）から読み込む。

APIキーは repr に出さない（ログや例外メッセージへの漏洩防止）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

DEFAULT_SYMBOLS = ["SPY", "QQQ"]


@dataclass
class RiskConfig:
    """リスク管理の設定。"""

    risk_per_trade: float = 0.01       # 1トレードの許容損失（口座比）
    atr_period: int = 14               # ATR の期間
    atr_stop_mult: float = 2.0         # ストップ幅 = ATR × この値
    max_position_pct: float = 0.20     # 1銘柄の最大比率
    max_total_exposure: float = 1.0    # 総エクスポージャ上限（1.0 = レバレッジなし）
    daily_loss_limit: float = -0.03    # 日次損失がこれ以下なら新規発注停止（キルスイッチ）
    max_drawdown_limit: float = -0.15  # 最大ドローダウンがこれ以下なら全停止


@dataclass
class CostConfig:
    """取引コストの設定（バックテスト用）。"""

    slippage_bps: float = 5.0          # 片道スリッページ（bps）
    commission_per_order: float = 0.0  # 1注文あたりの固定手数料（USD）
    commission_pct: float = 0.0        # 約定代金に対する手数料率


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    v = value.strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"真偽値として解釈できません: {value!r}")


@dataclass
class Config:
    """システム全体の設定。"""

    symbols: list[str] = field(default_factory=lambda: list(DEFAULT_SYMBOLS))
    strategy: str = "trend"
    risk: RiskConfig = field(default_factory=RiskConfig)
    costs: CostConfig = field(default_factory=CostConfig)
    api_key: str | None = field(default=None, repr=False)
    secret_key: str | None = field(default=None, repr=False)
    paper: bool = True                 # 既定は必ずペーパー
    data_feed: str = "iex"
    order_type: str = "market"         # market | limit
    limit_offset_bps: float = 20.0     # 指値: 前日終値からの許容幅
    lookback_days: int = 450           # ライブ実行時に取得する暦日数（200日SMAのウォームアップ用）
    log_dir: Path = Path("logs")
    cache_dir: Path = Path("data/cache")
    state_dir: Path = Path("data/state")

    def __post_init__(self) -> None:
        self.log_dir = Path(self.log_dir)
        self.cache_dir = Path(self.cache_dir)
        self.state_dir = Path(self.state_dir)
        if self.order_type not in ("market", "limit"):
            raise ValueError(f"TRADER_ORDER_TYPE は market か limit です: {self.order_type!r}")

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_key and self.secret_key)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        """環境変数から設定を作る。env 省略時は os.environ を使う。"""
        e = os.environ if env is None else env

        def f(name: str, default: float) -> float:
            v = e.get(name)
            return default if v in (None, "") else float(v)

        risk_d = RiskConfig()
        risk = RiskConfig(
            risk_per_trade=f("TRADER_RISK_PER_TRADE", risk_d.risk_per_trade),
            atr_period=int(f("TRADER_ATR_PERIOD", risk_d.atr_period)),
            atr_stop_mult=f("TRADER_ATR_STOP_MULT", risk_d.atr_stop_mult),
            max_position_pct=f("TRADER_MAX_POSITION_PCT", risk_d.max_position_pct),
            max_total_exposure=f("TRADER_MAX_TOTAL_EXPOSURE", risk_d.max_total_exposure),
            daily_loss_limit=f("TRADER_DAILY_LOSS_LIMIT", risk_d.daily_loss_limit),
            max_drawdown_limit=f("TRADER_MAX_DRAWDOWN_LIMIT", risk_d.max_drawdown_limit),
        )
        cost_d = CostConfig()
        costs = CostConfig(
            slippage_bps=f("TRADER_SLIPPAGE_BPS", cost_d.slippage_bps),
            commission_per_order=f("TRADER_COMMISSION_PER_ORDER", cost_d.commission_per_order),
            commission_pct=f("TRADER_COMMISSION_PCT", cost_d.commission_pct),
        )
        raw_symbols = e.get("TRADER_SYMBOLS", "")
        symbols = [s.strip().upper() for s in raw_symbols.split(",") if s.strip()] or list(DEFAULT_SYMBOLS)
        return cls(
            symbols=symbols,
            strategy=e.get("TRADER_STRATEGY", "trend") or "trend",
            risk=risk,
            costs=costs,
            api_key=e.get("ALPACA_API_KEY") or None,
            secret_key=e.get("ALPACA_SECRET_KEY") or None,
            paper=_parse_bool(e.get("ALPACA_PAPER"), True),
            data_feed=e.get("ALPACA_DATA_FEED", "iex") or "iex",
            order_type=(e.get("TRADER_ORDER_TYPE", "market") or "market").lower(),
            limit_offset_bps=f("TRADER_LIMIT_OFFSET_BPS", 20.0),
            lookback_days=int(f("TRADER_LOOKBACK_DAYS", 450)),
            log_dir=Path(e.get("TRADER_LOG_DIR", "logs") or "logs"),
            cache_dir=Path(e.get("TRADER_CACHE_DIR", "data/cache") or "data/cache"),
            state_dir=Path(e.get("TRADER_STATE_DIR", "data/state") or "data/state"),
        )
