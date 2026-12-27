"""Problems another AI found in EP04, each reproduced first, now fixed (numbers as in verification/ep04-report.md)."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import psycopg
import pytest

from fakes import Account, BUY, SELL, FakeExchange, Plan, order_statuses, query, risk_row
from tradebot import feed as feed_module, ledger, resume
from tradebot.engine import Trader
from tradebot.feed import Feed
from tradebot.market import MarketData

UTC = timezone.utc
T0 = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def s(x):
    return T0 + timedelta(seconds=x)


def bars(first, n):
    return [(first + i * MIN, 1, 1, 1, 1) for i in range(n)]


def ready(network="production", until=T0, price=10_000):
    m = MarketData(network)
    m.add_bars(bars(until - 60 * MIN, 60))
    m.on_trade(price, until)
    return m


class Clock:
    """Fake stopwatch used by both the market data and the gate."""

    def __init__(self, monkeypatch):
        self.t = 1000.0
        monkeypatch.setattr("tradebot.market.time.monotonic", lambda: self.t)

    def __call__(self):
        return self.t


@pytest.fixture
def make(db_url):
    assert resume.main([]) == 0
    made = []

    def build(clock=time.monotonic, ex=None):
        plan, lines = Plan(), []
        t = Trader(ex or FakeExchange(), strategy=plan, out=lines.append, market_clock=clock)
        assert t.start(wait=False)
        made.append(t)
        return t, t.exchange, plan, lines
    yield build
    for t in made:
        t.close()


def test_F1_one_streamed_bar_is_not_a_full_history():
    m = MarketData("production")
    f = Feed(m, out=lambda _l: None)
    now = datetime.now(UTC).replace(second=5, microsecond=0)
    opened = now.replace(second=0) - MIN
    k = {"t": int(opened.timestamp() * 1000), "o": "1", "h": "1", "l": "1", "c": "1", "x": True}
    import json
    f._handle(json.dumps({"data": {"e": "kline", "k": k}}))
    assert m.missing_from(now) == now.replace(second=0) - 60 * MIN
    m.on_trade(1, now)
    assert m.snapshot(now).market.problem("BTCUSDT", now) is not None


def test_F2_slow_host_clock_cannot_make_a_dead_price_fresh(monkeypatch, make):
    clock = Clock(monkeypatch)
    t, ex, plan, _ = make(clock)
    plan.orders = [BUY]
    m = ready()  # price made at 14:00:00 true time, but the host clock says 13:55:00
    clock.t += 300  # line dead for 5 minutes; the host clock now says 14:00:00
    r = t.run_once(m.snapshot(T0))[0]
    assert (r.sent, r.reason) == (False, "資料不足")


def test_F3_price_that_ages_while_the_order_is_written_down_is_not_sent(monkeypatch, make, db_url):
    clock = Clock(monkeypatch)
    t, ex, plan, _ = make(clock)
    plan.orders = [BUY]


    from tradebot import order_log
    record = order_log.record_new

    def slow(*a):
        record(*a)
        clock.t += 13

    monkeypatch.setattr("tradebot.engine.order_log.record_new", slow)
    r = t.run_once(ready().snapshot(T0))[0]
    assert ex.received == [] and (r.sent, r.reason) == (False, "資料不足")
    assert order_statuses(db_url, r.client_order_id) == ["NEW", "CANCELLED"]  # never left, so nothing to look up


def test_F3_sell_is_still_sent_after_the_same_delay(monkeypatch, make):
    clock = Clock(monkeypatch)
    t, ex, plan, _ = make(clock)
    plan.orders = [SELL]
    from tradebot import order_log
    record = order_log.record_new
    monkeypatch.setattr("tradebot.engine.order_log.record_new", lambda *a: (record(*a), setattr(clock, "t", clock.t + 13)))
    assert t.run_once(ready().snapshot(T0))[0].sent


def test_F4_gap_that_opens_during_the_round_blocks(monkeypatch, make):
    clock = Clock(monkeypatch)
    ex = FakeExchange()
    ex.on_send = lambda order, _c: setattr(clock, "t", clock.t + 9)
    t, ex, plan, _ = make(clock, ex)
    plan.orders = [SELL, BUY]
    m = ready("testnet")
    m.on_trade(10_000, s(69))
    sell, buy = t.run_once(m.snapshot(s(69)))  # bar 14:00 is due by 14:01:10
    assert sell.sent and (buy.sent, buy.reason) == (False, "資料不足")


def test_F5_deposit_is_never_valued_at_an_old_price(monkeypatch, make, db_url):
    clock = Clock(monkeypatch)
    t, ex, plan, _ = make(clock)
    plan.orders = [BUY]
    m = ready(price=10_000)
    assert t.run_once(m.snapshot(s(1)))[0].sent
    ex.events = [ledger.Transfer("d1", "BTC", Decimal(10))]
    clock.t += 300
    t.run_once(m.snapshot(s(300)))
    assert query(db_url, "SELECT value_usdt FROM ledger WHERE kind = 'deposit'") == [(None,)]
    m.add_bars(bars(T0, 5))
    m.on_trade(9_690, s(301))
    r = t.run_once(m.snapshot(s(301)))[0]
    assert (r.sent, r.reason) == (False, "資料不足")  # daily-loss red card 20: until the next baseline
    assert risk_row(db_url)[2] is False


def test_F6_clock_warning_is_not_swallowed_at_start_up(make):
    t, ex, plan, lines = make(lambda: 0.0)
    plan.orders = [BUY]
    t.run_once(MarketData("production").snapshot(T0))
    for _ in range(3):
        t.run_once(ready().snapshot(T0 - timedelta(minutes=5)))
    assert sum("主機時鐘不準" in line for line in lines) == 1


def test_F7_one_absurd_future_trade_does_not_block_everything_after_it():
    m = MarketData("production")
    now = datetime.now(UTC)
    m.on_trade(1, now + timedelta(hours=1))
    m.on_trade(2, now)
    snap = m.snapshot(now)
    assert snap.market.price_times["BTCUSDT"] == now and snap.prices["BTCUSDT"] == 2


def test_F9_a_dripping_download_is_given_up(monkeypatch):
    class Drip(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Drip)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(feed_module, "DOWNLOAD_SECONDS", 0.5, raising=False)
    began = time.monotonic()
    with pytest.raises(TimeoutError):
        feed_module.download_bars(f"http://127.0.0.1:{server.server_port}", "BTCUSDT", T0, T0)
    assert time.monotonic() - began < 2
    server.shutdown()


def test_F10_the_final_bar_from_the_stream_replaces_a_downloaded_unfinished_one():
    m = MarketData("production")
    f = Feed(m, out=lambda _l: None)
    m.add_bars([(T0, "1", "1", "1", "100")])
    import json
    k = {"t": int(T0.timestamp() * 1000), "o": "1", "h": "1", "l": "1", "c": "90", "x": True}
    f._handle(json.dumps({"data": {"e": "kline", "k": k}}))
    assert m._bars[T0][4] == "90"


def test_F11_a_time_without_a_zone_blocks_buys_and_lets_sells_go(make):
    t, ex, plan, _ = make()
    plan.orders = [BUY, SELL]
    snap = ready().snapshot(T0)
    snap.now = T0.replace(tzinfo=None)
    buy, sell = t.run_once(snap)
    assert not buy.sent and sell.sent


def test_line_that_only_repeats_old_trades_counts_as_silent():
    m = ready()
    import json
    old = json.dumps({"data": {"e": "trade", "p": "1", "T": int((T0 - MIN).timestamp() * 1000)}})
    assert not Feed(m, out=lambda _l: None)._handle(old)


def test_feed_survives_a_failing_screen():
    def broken(_line):
        raise OSError("screen closed")

    m = MarketData("production")
    f = Feed(m, ws_host="ws://127.0.0.1:1", rest_host="http://127.0.0.1:1", out=broken, delay=lambda _n: 0.05)
    f.start()
    time.sleep(0.6)
    assert f.failures > 3 and all(t.is_alive() for t in f._threads)
    f.stop()
