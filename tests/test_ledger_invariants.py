"""The 'Always / never' section of rules/ledger.md as randomized tests.

Random sessions mix allocations, buys and sells with fills (random size, price and fee), the same fill
reported again, the same number with different content, fills nobody ordered, deposits, withdrawals,
corrections, restarts, kills in the middle of writing a fill, and clear-alarm commands. Checked after
every step:

- inv 1: ledger rows are never changed or removed (every earlier row is still there, unchanged);
- inv 2: every stored position, in both layers, is its ledger sum;
- inv 3: for every asset, all strategies plus 'unallocated' equal the whole account;
- inv 4: one fill number has at most one set of rows, and a fill is never only partly in the ledger;
- inv 5: while anything is negative, no buy reaches the exchange;
- inv 6: the alarm never clears by itself: only a clear command, given while nothing is negative.

Run the full budget with: HYPOTHESIS_PROFILE=thorough uv run pytest tests/test_ledger_invariants.py
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest
from hypothesis import event as hevent
from hypothesis import given, note, seed
from hypothesis import strategies as st

from tradebot import allocate as allocate_cmd
from tradebot import clear_alarm as clear_cmd
from tradebot import db, ledger
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.engine import Trader
from tradebot.ledger import Fill, Transfer
from tradebot.orders import Order, Side

from conftest import drop_database, fresh_database
from fakes import Crash, FakeExchange, Plan, at, query
from test_daily_loss_invariants import empty_database

SEED = 20261215

qty_st = st.sampled_from(["0.001", "0.004", "0.008", "0.01", "0.02", "0.05"])
price_st = st.integers(30_000, 70_000)
fee_st = st.sampled_from([("BTC", "0"), ("BTC", "0.00001"), ("USDT", "0.5"), ("BNB", "0.001")])
step_st = st.one_of(
    st.tuples(st.just("trade"), st.sampled_from([Side.BUY, Side.SELL]), qty_st, price_st, fee_st, st.booleans()),
    st.tuples(st.just("allocate"), st.sampled_from(["USDT", "BTC"]), st.sampled_from(["100", "1000", "0.005", "50000"])),
    st.tuples(st.just("again"),),        # the last fill reported again, same content
    st.tuples(st.just("conflict"),),     # the last fill number, different content
    st.tuples(st.just("stranger"), st.sampled_from([Side.BUY, Side.SELL]), qty_st, price_st),
    st.tuples(st.just("transfer"), st.sampled_from(["USDT", "BTC"]), st.sampled_from(["-300", "500", "-0.01", "-20000"])),
    st.tuples(st.just("correct"), st.sampled_from(["ma_cross", "unallocated"]), st.sampled_from(["USDT", "BTC"]),
              st.sampled_from(["-0.002", "0.002", "-100", "100"])),
    st.tuples(st.just("restart"),),
    st.tuples(st.just("kill_mid_fill"), st.sampled_from([Side.BUY, Side.SELL]), qty_st),
    st.tuples(st.just("clear"),),
    st.tuples(st.just("buy_now"),),
)
sessions = st.lists(step_st, min_size=5, max_size=40)


@pytest.fixture(scope="module")
def session_db(pg_admin_url):
    url = fresh_database(pg_admin_url)
    yield url
    drop_database(pg_admin_url, url)


def market() -> Account:
    return Account(cash=0, prices={"BTCUSDT": 50_000, "BNBUSDT": 600}, now=at(0, 9))


class Session:
    def __init__(self, url):
        self.url, self.ex, self.plan = url, FakeExchange({"USDT": D(10_000), "BTC": D("0.05")}), Plan()
        self.trader, self.n, self.last = None, 0, None
        self.restart()

    def restart(self):
        if self.trader is not None:
            self.trader.close()
        self.trader = Trader(self.ex, strategy=self.plan, database_url=self.url, out=lambda _l: None)
        assert self.trader.start(wait=False)

    def round(self, *orders):
        self.plan.orders = list(orders)
        sent_before = len(self.ex.received)
        results = self.trader.run_once(market())
        return results, self.ex.received[sent_before:]

    def trade_id(self):
        self.n += 1
        return str(self.n)

    def close(self):
        self.trader.close()


def ledger_rows(url):
    return query(url, "SELECT id, book, asset, qty, kind, source, note FROM ledger ORDER BY id")


def negatives(url):
    with db.connect(url) as conn:
        return ledger.negatives(conn)


def alarm(url):
    with db.connect(url) as conn:
        return ledger.alarm_raised(conn)


def check(url, seen_rows):
    rows = ledger_rows(url)
    assert rows[: len(seen_rows)] == seen_rows, "inv 1: a ledger row was changed or removed"
    strat = dict(((b, a), q) for b, a, q in query(url, "SELECT book, asset, qty FROM strategy_positions"))
    acct = dict(query(url, "SELECT asset, qty FROM account_positions"))
    sums, asums = {}, {}
    for _, b, a, q, *_ in rows:
        sums[(b, a)] = sums.get((b, a), D(0)) + q
        asums[a] = asums.get(a, D(0)) + q
    assert strat == sums, "inv 2: a strategy-layer position is not its ledger sum"
    assert acct == asums, "inv 2: an account-layer position is not its ledger sum"
    for asset, total in acct.items():
        assert sum((q for (b, a), q in strat.items() if a == asset), D(0)) == total, "inv 3: layers disagree"
    fills = query(url, "SELECT symbol || '#' || trade_id, fee_qty FROM fills")
    by_source = {}
    for _, b, a, q, kind, source, _ in rows:
        if kind in ("fill", "fee"):
            by_source.setdefault(source, []).append(kind)
    assert set(by_source) == {s for s, _ in fills}, "inv 4: a fill in the ledger without its fill record, or the other way"
    for source, fee in fills:
        want = ["fill", "fill"] + (["fee"] if fee > 0 else [])
        assert sorted(by_source[source]) == sorted(want), f"inv 4: fill {source} is only partly in the ledger"
    return rows


@seed(SEED)
@given(steps=sessions)
def test_inv_ledger_always_never(session_db, steps):
    with empty_database(session_db):
        assert resume_cmd.main([]) == 0
        s = Session(session_db)
        try:
            run(s, steps)
        finally:
            ledger._between_legs = lambda: None
            s.close()


def run(s: Session, steps):
    url = s.url
    s.round()
    seen = check(url, [])
    alarm_should_be = False
    for step in steps:
        note(repr(step))
        kind = step[0]
        neg_before = bool(negatives(url))
        if kind == "trade":
            _, side, qty, price, (fee_asset, fee), report = step
            results, sent = s.round(Order("BTCUSDT", side, float(qty)))
            if sent and report:
                coid = sent[0][0]
                s.last = Fill("BTCUSDT", s.trade_id(), side, D(qty), D(price), fee_asset, D(fee), coid)
                s.ex.events.append(s.last)
                s.round()
            if side is Side.BUY and sent:
                assert not neg_before and not alarm_should_be, "inv 5: a buy was sent while something was negative"
        elif kind == "allocate":
            allocate_cmd.main(["ma_cross", step[1], step[2]])
            s.round()
        elif kind == "again" and s.last is not None:
            s.ex.events.append(s.last)
            s.round()
        elif kind == "conflict" and s.last is not None:
            f = s.last
            s.ex.events.append(Fill(f.symbol, f.trade_id, f.side, f.qty * 2, f.price, f.fee_asset, f.fee_qty, f.client_order_id))
            s.round()
        elif kind == "stranger":
            _, side, qty, price = step
            s.ex.events.append(Fill("BTCUSDT", s.trade_id(), side, D(qty), D(price), "BTC", D(0), None))
            s.round()
        elif kind == "transfer":
            s.ex.events.append(Transfer(f"t{s.trade_id()}", step[1], D(step[2])))
            s.round()
        elif kind == "correct":
            with db.connect(url) as conn:
                ledger.adjust(conn, step[1], step[2], D(step[3]), "隨機更正")
            s.round()
        elif kind == "restart":
            s.restart()
        elif kind == "kill_mid_fill":
            _, side, qty = step
            _, sent = s.round(Order("BTCUSDT", side, float(qty)))
            if side is Side.BUY and sent:
                assert not neg_before and not alarm_should_be, "inv 5: a buy was sent while something was negative"
            if sent:
                def killed():
                    raise Crash("killed mid-fill")
                ledger._between_legs = killed
                s.ex.events.append(Fill("BTCUSDT", s.trade_id(), side, D(qty), D(50_000), "BTC", D(0), sent[0][0]))
                try:
                    s.round()
                except Crash:
                    hevent("killed in the middle of a fill")
                ledger._between_legs = lambda: None
                s.trader.abandon()
                s.trader = None
                s.ex.events.clear()
                s.restart()
        elif kind == "clear":
            clear_cmd.main([])
            neg_at_clear = bool(negatives(url))
            s.round()
            if alarm_should_be and not neg_at_clear:
                alarm_should_be = False
        elif kind == "buy_now":
            _, sent = s.round(Order("BTCUSDT", Side.BUY, 0.001))
            if sent:
                assert not neg_before and not alarm_should_be, "inv 5: a buy was sent while something was negative"
        seen = check(url, seen)
        if negatives(url):
            alarm_should_be = True
            hevent("something went negative")
        assert alarm(url) == alarm_should_be, "inv 6: the alarm changed without a clear command (or did not clear)"
