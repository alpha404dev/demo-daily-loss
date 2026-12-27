"""One test per row of rules/market-data.md. The expected answers come from the table."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from fakes import Account, FakeExchange, Plan, BUY, query, risk_row
from tradebot import feed, resume
from tradebot.engine import Trader
from tradebot.market import MarketData, MarketStatus
from tradebot.orders import Order, Side

UTC = timezone.utc
T0 = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)  # 14:00:00 Taiwan
SELL = Order("BTCUSDT", Side.SELL, 0.05)


def s(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def bars(first: datetime, n: int) -> list[tuple]:
    return [(first + timedelta(minutes=i), 50_000, 50_000, 50_000, 50_000) for i in range(n)]


def ready_market(network: str = "production", until: datetime = T0, price=50_000) -> MarketData:
    """History complete up to `until`, last price made at `until`."""
    m = MarketData(network)
    m.add_bars(bars(until - timedelta(minutes=60), 60))
    m.on_trade(price, until)
    return m


@pytest.fixture(autouse=True)
def first_use(db_url):
    """First use needs a person's go-ahead (rules/daily-loss.md); every test here starts after it."""
    assert resume.main([]) == 0


@pytest.fixture
def bot(db_url):
    class Bot:
        def __init__(self):
            self.ex, self.plan, self.lines = FakeExchange(), Plan(), []
            # a frozen stopwatch, so "exactly 10 seconds" is exactly 10 seconds
            self.t = Trader(self.ex, strategy=self.plan, out=self.lines.append, market_clock=lambda: 0.0)
            assert self.t.start(wait=False)

        def ask(self, order, market: MarketData, now: datetime):
            self.plan.orders = [order]
            snap = market.snapshot(now)
            object.__setattr__(snap.market, "taken", 0.0) if snap.market else None
            return self.t.run_once(snap)[0]
    b = Bot()
    yield b
    b.t.close()


def test_K1_fresh_price_buys(bot):
    assert bot.ask(BUY, ready_market(), s(3)).sent


def test_K2_exactly_at_the_limit_buys(bot):
    assert bot.ask(BUY, ready_market(), s(10)).sent


def test_K3_over_the_limit_blocks_buys_without_stopping(bot, db_url):
    r = bot.ask(BUY, ready_market(), s(11))
    assert (r.sent, r.reason) == (False, "資料不足")
    assert bot.ex.received == []
    row = risk_row(db_url)
    assert row is None or row[2] is False


def test_K4_blocks_even_with_no_bitcoin(db_url):
    ex, plan = FakeExchange(balances={"USDT": 10_000}), Plan()
    t = Trader(ex, strategy=plan, out=lambda _l: None)
    assert t.start(wait=False)
    plan.orders = [BUY]
    r = t.run_once(ready_market().snapshot(s(11)))[0]
    t.close()
    assert (r.sent, r.reason) == (False, "資料不足")


def test_K5_sells_go_through(bot):
    assert bot.ask(SELL, ready_market(), s(11)).sent


def test_K6_age_counts_from_the_exchange_time_not_arrival(bot):
    m = ready_market(until=T0 - timedelta(minutes=1))
    m.add_bars(bars(T0 - timedelta(minutes=1), 2))
    m.on_trade(50_000, T0)  # arrives only now, at 14:01:00
    r = bot.ask(BUY, m, s(60))
    assert (r.sent, r.reason) == (False, "資料不足")


def test_K7_late_old_price_never_replaces_a_newer_one():
    m = ready_market()
    m.on_trade(50_000, s(5))
    m.on_trade(51_000, s(1))
    snap = m.snapshot(s(6))
    assert float(snap.prices["BTCUSDT"]) == 50_000
    assert snap.market.price_times["BTCUSDT"] == s(5)


def test_K8_connected_but_silent_blocks(bot):
    m = ready_market()  # nothing reports a disconnect; the price just stops
    assert bot.ask(BUY, m, s(1)).sent
    r = bot.ask(BUY, m, s(11))
    assert (r.sent, r.reason) == (False, "資料不足")


def test_K9_retry_delays():
    assert [feed.retry_delay(n) for n in range(1, 9)] == [1, 2, 4, 8, 16, 32, 60, 60]


def gap_market() -> MarketData:
    m = ready_market()  # last bar 13:59; line lost at 14:00
    m.on_trade(50_000, s(302))
    return m


def test_K10_gap_in_history_blocks(bot):
    r = bot.ask(BUY, gap_market(), s(303))
    assert (r.sent, r.reason) == (False, "資料不足")


def test_K10_a_hole_in_the_middle_still_blocks(bot):
    m = gap_market()
    m.add_bars(bars(T0, 2) + bars(s(180), 2))  # 14:02 is missing
    r = bot.ask(BUY, m, s(303))
    assert (r.sent, r.reason) == (False, "資料不足")
    assert m.missing_from(s(303)) == s(120)


def test_K11_resumes_by_itself_once_filled(bot):
    m = gap_market()
    assert not bot.ask(BUY, m, s(303)).sent
    m.add_bars(bars(T0, 5))
    assert bot.ask(BUY, m, s(303)).sent


def test_K12_daily_loss_is_judged_first_after_recovery(bot, db_url):
    day = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)  # 08:00 Taiwan
    assert bot.ask(BUY, ready_market(until=day, price=10_000), day).sent  # 1 BTC: baseline 10,000
    m = ready_market(price=9_800)
    assert bot.ask(BUY, m, s(1)).sent
    assert bot.ask(BUY, m, s(200)).reason == "資料不足"
    assert risk_row(db_url)[2] is False
    m.on_trade(9_650, s(302))
    m.add_bars(bars(T0, 5))
    r = bot.ask(BUY, m, s(303))
    assert (r.sent, r.reason) == (False, "當日虧損達 3%")
    assert risk_row(db_url)[2] is True
    m.on_trade(10_000, s(304))
    assert bot.ask(BUY, m, s(304)).reason == "已停止，等待人工恢復"


def test_K13_no_price_yet_blocks(bot):
    m = MarketData("production")
    m.add_bars(bars(T0 - timedelta(minutes=60), 60))
    r = bot.ask(BUY, m, s(1))
    assert (r.sent, r.reason) == (False, "資料不足")


@pytest.mark.parametrize("network, sent", [("testnet", True), ("production", False)])
def test_K14_limit_follows_the_market(bot, network, sent):
    assert bot.ask(BUY, ready_market(network), s(11)).sent is sent


def test_K14_testnet_still_has_a_limit(bot):
    assert bot.ask(BUY, ready_market("testnet"), s(30)).sent
    assert not bot.ask(BUY, ready_market("testnet"), s(31)).sent


def test_K14_unknown_market_is_refused():
    with pytest.raises(ValueError):
        MarketData("somewhere")


def test_K15_slow_host_clock_blocks_and_says_so(bot):
    m = ready_market()
    r = bot.ask(BUY, m, T0 - timedelta(minutes=5))
    assert (r.sent, r.reason) == (False, "資料不足")
    assert any("主機時鐘不準" in line for line in bot.lines)


def test_K15_one_second_ahead_is_normal(bot):
    m = ready_market(until=T0)
    m.on_trade(50_000, s(4))
    assert bot.ask(BUY, m, s(3)).sent


def test_notice_once_on_entering_and_once_on_leaving(bot, db_url):
    m = ready_market()
    for sec in (1, 11, 12, 13):
        bot.ask(BUY, m, s(sec))
    m.on_trade(50_000, s(14))
    bot.ask(BUY, m, s(14))
    bot.ask(BUY, m, s(15))
    kinds = [k for (k,) in query(db_url, "SELECT kind FROM risk_events ORDER BY id") if k in ("資料不足", "行情恢復")]
    assert kinds == ["資料不足", "行情恢復"]


def test_unknown_freshness_blocks(bot):
    """Not knowing how old the price is counts as not good enough."""
    bot.plan.orders = [BUY]
    r = bot.t.run_once(Account(prices={"BTCUSDT": 50_000}, now=T0, market=None))[0]
    assert (r.sent, r.reason) == (False, "資料不足")


def test_stale_price_never_becomes_the_baseline(bot, db_url):
    """08:00 passes while the price is old: no baseline until fresh data returns (R24, known limit)."""
    day = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    m = ready_market(until=day - timedelta(minutes=2), price=10_000)
    bot.ask(BUY, m, day + timedelta(minutes=1))
    assert risk_row(db_url) is None or risk_row(db_url)[1] is None
    m.add_bars(bars(day - timedelta(minutes=2), 7))
    m.on_trade(9_800, day + timedelta(minutes=5))
    assert bot.ask(BUY, m, day + timedelta(minutes=5)).sent
    assert float(risk_row(db_url)[1]) == 9_800


def test_price_that_ages_while_an_earlier_order_is_being_sent_blocks_the_next(db_url):
    clock = {"t": 0.0}
    ex, plan = FakeExchange(), Plan()
    ex.on_send = lambda *_a: clock.__setitem__("t", clock["t"] + 11)
    t = Trader(ex, strategy=plan, out=lambda _l: None, market_clock=lambda: clock["t"])
    assert t.start(wait=False)
    plan.orders = [BUY, BUY]
    snap = ready_market().snapshot(s(0))
    object.__setattr__(snap.market, "taken", 0.0)
    first, second = t.run_once(snap)
    t.close()
    assert first.sent and (second.sent, second.reason) == (False, "資料不足")


def test_K12_a_stop_survives_losing_and_regaining_market_data(bot, db_url):
    """Found missing by break-it: recovery of the feed must never lift the daily-loss stop."""
    day = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    assert bot.ask(BUY, ready_market(until=day, price=10_000), day).sent
    m = ready_market(price=9_650)
    assert bot.ask(BUY, m, s(1)).reason == "當日虧損達 3%"
    bot.ask(BUY, m, s(200))  # line lost
    m.on_trade(9_900, s(302))
    m.add_bars(bars(T0, 5))
    r = bot.ask(BUY, m, s(303))
    assert (r.sent, r.reason) == (False, "已停止，等待人工恢復")
    assert risk_row(db_url)[2] is True


def test_unknown_freshness_blocks_with_nothing_held(db_url):
    """Found missing by break-it: with no holdings the account value needs no price, so only this check is left."""
    ex, plan = FakeExchange(balances={"USDT": 10_000}), Plan()
    t = Trader(ex, strategy=plan, out=lambda _l: None)
    assert t.start(wait=False)
    plan.orders = [BUY]
    r = t.run_once(Account(prices={"BTCUSDT": 50_000}, now=T0, market=None))[0]
    t.close()
    assert (r.sent, r.reason) == (False, "資料不足")
