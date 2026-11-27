"""ブローカー抽象と実装（Alpaca / テスト用 Fake）。

alpaca-py の import は AlpacaBroker の内部に遅延させ、未インストールでもテストが動くようにする。
"""
from __future__ import annotations

import itertools
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class Account:
    equity: float
    cash: float
    buying_power: float
    last_equity: float | None = None   # 前営業日終了時の評価額（日次損益の基準）
    trading_blocked: bool = False
    currency: str = "USD"


@dataclass
class Position:
    symbol: str
    qty: int
    avg_entry_price: float
    market_value: float
    current_price: float
    unrealized_pl: float = 0.0


@dataclass
class Order:
    id: str
    symbol: str
    qty: int
    side: str                     # buy | sell
    order_type: str = "market"    # market | limit
    time_in_force: str = "day"
    limit_price: float | None = None
    status: str = "accepted"


class Broker(ABC):
    @abstractmethod
    def get_account(self) -> Account: ...

    @abstractmethod
    def get_positions(self) -> list[Position]: ...

    @abstractmethod
    def submit_order(self, symbol: str, qty: int, side: str, order_type: str = "market",
                     limit_price: float | None = None, time_in_force: str = "day") -> Order: ...

    @abstractmethod
    def close_position(self, symbol: str) -> Order | None: ...

    @abstractmethod
    def is_market_open(self) -> bool: ...

    def get_open_order_symbols(self) -> set[str]:
        """未約定注文がある銘柄（重複発注防止用）。"""
        return set()


# ---------------------------------------------------------------------------
class AlpacaBroker(Broker):
    """alpaca-py の TradingClient を使うブローカー。paper=True が既定。"""

    def __init__(self, api_key: str, secret_key: str, paper: bool = True):
        if not api_key or not secret_key:
            raise ValueError("ALPACA_API_KEY / ALPACA_SECRET_KEY が設定されていません（.env を確認）")
        try:
            from alpaca.trading.client import TradingClient
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("alpaca-py がインストールされていません: pip install alpaca-py") from e
        self.paper = paper
        self._client = TradingClient(api_key, secret_key, paper=paper)

    def __repr__(self) -> str:  # キーを出さない
        return f"AlpacaBroker(paper={self.paper})"

    def get_account(self) -> Account:
        a = self._client.get_account()
        return Account(
            equity=float(a.equity), cash=float(a.cash), buying_power=float(a.buying_power),
            last_equity=float(a.last_equity) if a.last_equity is not None else None,
            trading_blocked=bool(a.trading_blocked or a.account_blocked),
            currency=str(a.currency or "USD"),
        )

    def get_positions(self) -> list[Position]:
        out = []
        for p in self._client.get_all_positions():
            out.append(Position(
                symbol=p.symbol, qty=int(float(p.qty)), avg_entry_price=float(p.avg_entry_price),
                market_value=float(p.market_value or 0.0), current_price=float(p.current_price or 0.0),
                unrealized_pl=float(p.unrealized_pl or 0.0),
            ))
        return out

    def submit_order(self, symbol: str, qty: int, side: str, order_type: str = "market",
                     limit_price: float | None = None, time_in_force: str = "day") -> Order:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest, MarketOrderRequest

        common = dict(symbol=symbol, qty=qty,
                      side=OrderSide.BUY if side == "buy" else OrderSide.SELL,
                      time_in_force=TimeInForce(time_in_force))
        if order_type == "limit":
            if limit_price is None:
                raise ValueError("指値注文には limit_price が必要です")
            req = LimitOrderRequest(limit_price=round(limit_price, 2), **common)
        else:
            req = MarketOrderRequest(**common)
        o = self._client.submit_order(req)
        return Order(id=str(o.id), symbol=symbol, qty=qty, side=side, order_type=order_type,
                     time_in_force=time_in_force, limit_price=limit_price,
                     status=str(getattr(o.status, "value", o.status)))

    def close_position(self, symbol: str) -> Order | None:
        o = self._client.close_position(symbol)
        return Order(id=str(getattr(o, "id", "")), symbol=symbol, qty=int(float(getattr(o, "qty", 0) or 0)),
                     side="sell", status=str(getattr(getattr(o, "status", ""), "value", "")))

    def is_market_open(self) -> bool:
        return bool(self._client.get_clock().is_open)

    def get_open_order_symbols(self) -> set[str]:
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        orders = self._client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))
        return {o.symbol for o in orders}


# ---------------------------------------------------------------------------
class FakeBroker(Broker):
    """テスト用のインメモリブローカー。発注は prices の価格で即時約定する。"""

    def __init__(self, cash: float = 100_000.0, positions: dict[str, tuple[int, float]] | None = None,
                 prices: dict[str, float] | None = None, market_open: bool = False,
                 last_equity: float | None = None, trading_blocked: bool = False):
        self.cash = float(cash)
        self.positions: dict[str, list] = {s: [q, p] for s, (q, p) in (positions or {}).items()}
        self.prices = dict(prices or {})
        self.market_open = market_open
        self.trading_blocked = trading_blocked
        self.orders: list[Order] = []
        self.closed: list[str] = []
        self.open_orders_symbols: set[str] = set()
        self._last_equity = last_equity
        self._ids = itertools.count(1)

    def _price(self, symbol: str) -> float:
        if symbol in self.prices:
            return self.prices[symbol]
        if symbol in self.positions:
            return self.positions[symbol][1]
        return 0.0

    def get_account(self) -> Account:
        equity = self.cash + sum(q * self._price(s) for s, (q, _) in self.positions.items())
        return Account(equity=equity, cash=self.cash, buying_power=self.cash,
                       last_equity=self._last_equity if self._last_equity is not None else equity,
                       trading_blocked=self.trading_blocked)

    def get_positions(self) -> list[Position]:
        return [Position(symbol=s, qty=q, avg_entry_price=p, market_value=q * self._price(s),
                         current_price=self._price(s), unrealized_pl=q * (self._price(s) - p))
                for s, (q, p) in self.positions.items()]

    def submit_order(self, symbol: str, qty: int, side: str, order_type: str = "market",
                     limit_price: float | None = None, time_in_force: str = "day") -> Order:
        o = Order(id=str(next(self._ids)), symbol=symbol, qty=qty, side=side, order_type=order_type,
                  time_in_force=time_in_force, limit_price=limit_price, status="filled")
        self.orders.append(o)
        price = self.prices.get(symbol) or limit_price or self._price(symbol)
        if side == "buy":
            q, p = self.positions.get(symbol, [0, 0.0])
            self.positions[symbol] = [q + qty, (q * p + qty * price) / (q + qty)]
            self.cash -= qty * price
        else:
            q, p = self.positions.get(symbol, [0, 0.0])
            self.cash += min(qty, q) * price
            if q - qty <= 0:
                self.positions.pop(symbol, None)
            else:
                self.positions[symbol] = [q - qty, p]
        return o

    def close_position(self, symbol: str) -> Order | None:
        if symbol not in self.positions:
            return None
        self.closed.append(symbol)
        price = self._price(symbol)
        q, _ = self.positions.pop(symbol)
        self.cash += q * price
        return Order(id=str(next(self._ids)), symbol=symbol, qty=q, side="sell", status="filled")

    def is_market_open(self) -> bool:
        return self.market_open

    def get_open_order_symbols(self) -> set[str]:
        return set(self.open_orders_symbols)
