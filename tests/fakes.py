"""Test doubles and helpers shared by the EP03 tests. The fake exchange stands in for Binance
(tradebot/exchange.py is still an empty shell)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg

from tradebot.account import Account
from tradebot.orders import Order, Side

TW = timezone(timedelta(hours=8))  # Taiwan / Hong Kong; the trading day starts 08:00 here
DAY0 = datetime(2026, 12, 7, tzinfo=TW)

BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.05)


def at(day: int, hh: int, mm: int = 0) -> datetime:
    """Taiwan wall-clock time on DAY0 + day."""
    return DAY0 + timedelta(days=day, hours=hh, minutes=mm)


def cash(value, when: datetime) -> Account:
    return Account(cash=value, now=when)


class Crash(BaseException):
    """Stands for the program being killed at that exact point (nothing after it runs)."""


class FakeExchange:
    """Accepts orders and keeps its own list of what it received. Can be told to time out or fail
    on a given call number, and can run a hook at the moment an order arrives."""

    def __init__(self) -> None:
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
