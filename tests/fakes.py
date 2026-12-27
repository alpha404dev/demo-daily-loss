"""Test doubles and helpers shared by the EP03 tests. The fake exchange stands in for Binance
(tradebot/exchange.py is still an empty shell)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg

from tradebot import account as _account
from tradebot.market import MarketStatus
from tradebot.orders import Order, Side

TW = timezone(timedelta(hours=8))  # Taiwan / Hong Kong; the trading day starts 08:00 here
DAY0 = datetime(2026, 12, 7, tzinfo=TW)

BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.05)


def at(day: int, hh: int, mm: int = 0) -> datetime:
    """Taiwan wall-clock time on DAY0 + day."""
    return DAY0 + timedelta(days=day, hours=hh, minutes=mm)


def cash(value, when: datetime) -> Account:
    """An account worth `value` USDT: 1 BTC (the fake exchange's default opening balance) priced at `value`.

    Since EP03 part 3-2 the trading program takes holdings from the ledger and only prices and the time
    from this snapshot (rules/ledger.md B15), so the value moves with the price of the 1 BTC it holds."""
    return Account(cash=0, positions={"BTCUSDT": 1}, prices={"BTCUSDT": value}, now=when)


def _later(now):
    try:
        return now + timedelta(days=1)
    except (TypeError, OverflowError):  # no clock, or one at the very edge of the calendar
        return now


def Account(*, now=None, market="fresh", **kw):
    """Rows older than EP04 assume market data is fine: price as of `now`, history complete.
    A test about market data passes its own `market` (None = freshness unknown)."""
    if market == "fresh":
        market = MarketStatus(price_times={"BTCUSDT": now, "BNBUSDT": now}, history_until=_later(now))
    return _account.Account(cash=kw.pop("cash", 0), now=now, market=market, **kw)


class Crash(BaseException):
    """Stands for the program being killed at that exact point (nothing after it runs)."""


class FakeExchange:
    """Accepts orders and keeps its own list of what it received. Can be told to time out or fail
    on a given call number, and can run a hook at the moment an order arrives."""

    def __init__(self, balances: dict | None = None) -> None:
        self.balance = {"BTC": Decimal(1)} if balances is None else {a: Decimal(str(q)) for a, q in balances.items()}
        self.events: list = []  # fills and transfers waiting to be reported (rules/ledger.md)
        self.received: list[tuple[str, Order]] = []
        self.calls = 0
        self.behaviour: dict[int, str] = {}  # call number -> "timeout" | "error" | "crash"
        self.on_send = None

    def send_order(self, order: Order, client_order_id: str) -> str:
        self.calls += 1
        if self.on_send is not None:
            self.on_send(order, client_order_id)
        how = self.behaviour.get(self.calls)
        if how == "crash":
            raise Crash("program killed before the order left")
        if how == "timeout":
            self.received.append((client_order_id, order))  # worst case: it arrived, the answer did not
            raise TimeoutError("exchange did not answer within 10 s")
        if how == "error":
            raise ConnectionError("connection reset")
        self.received.append((client_order_id, order))
        return f"ex-{self.calls}"

    def balances(self) -> dict:
        return dict(self.balance)

    def take_events(self) -> list:
        out, self.events = self.events, []
        return out

    def buys(self) -> list[Order]:
        return [o for _, o in self.received if o.side is Side.BUY]


class Plan:
    """A strategy whose orders the test sets before each round."""

    def __init__(self) -> None:
        self.orders: list[Order] = []

    def __call__(self, _account) -> list[Order]:
        return list(self.orders)


def query(url: str, sql: str, params=None):
    with psycopg.connect(url, autocommit=True) as conn:
        cur = conn.execute(sql, params or [])
        return cur.fetchall() if cur.description else []


def risk_row(url: str):
    rows = query(url, "SELECT day, baseline, stopped FROM risk_state WHERE id = 1")
    return rows[0] if rows else None


def order_statuses(url: str, coid: str) -> list[str]:
    return [r[0] for r in query(url, "SELECT status FROM order_events WHERE client_order_id = %s ORDER BY id", [coid])]
