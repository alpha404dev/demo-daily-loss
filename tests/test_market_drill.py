"""Fault drills for rules/market-data.md: the real feed and trading program against a misbehaving local exchange.

The limit is 1 second instead of 10 so each drill takes seconds; the judge uses the fake exchange's own record.
"""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest

from fakes import BUY, SELL, FakeExchange, risk_row
from hostile_feed import HostileFeed
from tradebot import resume
from tradebot.engine import Trader
from tradebot.feed import Feed
from tradebot.market import MarketData

LIMIT = 1.0
SLACK = 0.3  # time between the gate's decision and the order arriving


class Rig:
    def __init__(self, url: str) -> None:
        assert resume.main([]) == 0
        self.server = HostileFeed()
        self.market = MarketData("production", max_age=timedelta(seconds=LIMIT))
        self.lines: list[str] = []
        self.feed = Feed(self.market, self.server.ws_url, self.server.rest_url, out=self.lines.append, delay=lambda n: 0.1 * n)
        self.ex = FakeExchange()
        self.buys: list[tuple[float, float]] = []  # (when it arrived, age of the newest price the exchange had sent)
        self.sells: list[float] = []
        self.blocked = 0
        self.ex.on_send = self._arrived
        self.trader = Trader(self.ex, strategy=lambda _a: [BUY, SELL], out=self.lines.append)
        assert self.trader.start(wait=False)
        self._stop = threading.Event()
        self.crash: BaseException | None = None
        self._loop = threading.Thread(target=self._run, daemon=True)
        self.feed.start()
        self._loop.start()

    def _arrived(self, order, _coid) -> None:
        now = time.time()
        if order.side is BUY.side:
            self.buys.append((now, now - self.server.newest_sent))
        else:
            self.sells.append(now)

    def _run(self) -> None:
        try:
            while not self._stop.wait(0.03):
                self.blocked += sum(not r.sent for r in self.trader.run_once(self.market.snapshot()))
        except BaseException as e:  # noqa: BLE001
            self.crash = e

    def until_buying(self, seconds: float = 8) -> None:
        since, end = time.time(), time.time() + seconds
        while time.time() < end:
            if any(t > since for t, _ in self.buys):
                return
            time.sleep(0.02)
        raise AssertionError(f"no buys within {seconds}s: {self.lines[-5:]}")

    def between(self, a: float, b: float) -> tuple[int, int]:
        return sum(a < t < b for t, _ in self.buys), sum(a < t < b for t in self.sells)

    def finish(self) -> None:
        self._stop.set()
        self._loop.join(5)
        self.feed.stop()
        self.server.close()
        self.trader.close()
        assert self.crash is None, repr(self.crash)
        assert all(age <= LIMIT + SLACK for _, age in self.buys), max(self.buys, key=lambda x: x[1])


@pytest.fixture
def rig(db_url):
    r = Rig(db_url)
    r.until_buying()
    yield r
    r.finish()


def quiet(rig: Rig, start: float, seconds: float) -> None:
    """From just past the limit until `seconds`: no buys, sells go on."""
    time.sleep(max(0, start + seconds - time.time()))
    buys, sells = rig.between(start + LIMIT + SLACK, start + seconds)
    assert buys == 0
    assert sells > 0


def test_drill_line_drops_then_comes_back(rig):
    t = time.time()
    rig.server.mode = "down"
    quiet(rig, t, 3)
    rig.server.mode = "normal"
    rig.until_buying()
    assert rig.server.connections >= 2


def test_drill_line_open_but_price_frozen(rig):
    before = rig.server.connections
    t = time.time()
    rig.server.mode = "frozen"
    quiet(rig, t, 3)
    assert rig.server.connections == before  # the line never dropped; only the price's age gave it away
    rig.server.mode = "normal"
    rig.until_buying()


def test_drill_old_prices_arrive_first_after_reconnecting(rig):
    t = time.time()
    rig.server.mode = "down"
    time.sleep(1.5)
    rig.server.replay_old = 30.0
    rig.server.mode = "normal"
    quiet(rig, t, 4)
    assert rig.server.connections >= 2 and rig.server.replay_old == 0.0
    rig.server.mode = "normal"
    rig.until_buying()


def test_drill_price_crashes_while_the_line_is_down(rig, db_url):
    t = time.time()
    rig.server.mode = "down"
    quiet(rig, t, 2)
    assert risk_row(db_url)[2] is False
    rig.server.price = 48_000  # 1 BTC held: down 4%
    back = time.time()
    rig.server.mode = "normal"
    end = time.time() + 8
    while not risk_row(db_url)[2] and time.time() < end:
        time.sleep(0.02)
    assert risk_row(db_url)[2] is True
    time.sleep(1)
    assert rig.between(back, time.time())[0] == 0  # not one buy between recovery and the stop, or after


def test_drill_history_cannot_be_downloaded(db_url):
    r = Rig.__new__(Rig)
    original = HostileFeed.__init__

    def without_bars(self, *a, **k):
        original(self, *a, **k)
        self.bars_available = False

    HostileFeed.__init__ = without_bars
    try:
        r.__init__(db_url)
    finally:
        HostileFeed.__init__ = original
    time.sleep(2.5)
    assert r.buys == [] and r.sells
    r.server.bars_available = True
    r.until_buying()
    r.finish()
