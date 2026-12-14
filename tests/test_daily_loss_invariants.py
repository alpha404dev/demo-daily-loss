"""The 'Always / never' section of rules/daily-loss.md as randomized tests.

Random sessions over several days mix price moves, missing data, buys, sells, restarts, resumes,
damaged records, rounds with no orders, and clocks that jump. A small reference model, written
from the table's definitions with exact fractions (not the code under test), tracks the baseline.

Since EP03 every session runs on PostgreSQL (rules/trader-memory.md M1): a damaged record is a
deleted row, a restart is a new connection (and, through the engine, a new trading program).

Run the full budget with: HYPOTHESIS_PROFILE=thorough uv run pytest tests/test_daily_loss_invariants.py
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import event as hevent
from hypothesis import given, note, seed
from hypothesis import strategies as st

from tradebot import db, ledger
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.orders import Order, Side
from tradebot.engine import Trader
from tradebot.risk import RiskGate
from tradebot.state import PgStateStore

from conftest import drop_database, fresh_database
from fakes import FakeExchange, Plan

SEED = 20261205
LIMIT = Fraction(3, 100)
START = datetime(2026, 12, 7, 6, 0, tzinfo=timezone(timedelta(hours=8)))


@dataclass
class Model:
    """The table's definitions, independently: baseline = first full reading of the UTC day
    (or after a resume); stopped once a full reading is 3% or more below it; only resume clears it."""

    readable: bool = True
    stopped: bool = False
    day: date | None = None
    baseline: Fraction | None = None
    resume_pending: bool = False

    def reading(self, now: datetime | None, value: Fraction | None) -> None:
        if self.resume_pending:  # M6: a resume waits in the controls table until the next check
            self.readable, self.stopped, self.day, self.baseline = True, False, None, None
            self.resume_pending = False
        if not self.readable or now is None or now.utcoffset() is None or value is None:
            return
        d = now.astimezone(timezone.utc).date()
        if self.day is None or d > self.day:
            self.day, self.baseline = d, value
        elif d < self.day:
            return
        if self.baseline > 0 and self.baseline - value >= LIMIT * self.baseline:
            self.stopped = True

    def resume(self) -> None:
        # the person's resume always restarts the count (also from a damaged or stuck record),
        # applied by the program at its next check (rules/trader-memory.md M6)
        self.resume_pending = True


def exact_value(acct: Account) -> Fraction | None:
    """Account total from the table's definition, or None when a held coin has no price."""
    total = Fraction(str(acct.cash))
    for sym, qty in acct.positions.items():
        if qty == 0:
            continue
        if sym not in acct.prices:
            return None
        total += Fraction(str(qty)) * Fraction(str(acct.prices[sym]))
    return total


# Prices and cash move as a random walk in 0.01% steps, so sessions spend time near the 3% line.
bp_move = st.one_of(st.integers(-60, 60), st.integers(-400, 400))  # basis points per tick
minutes = st.one_of(st.integers(0, 90), st.integers(0, 2 * 1440), st.integers(-180, -1))  # clock may jump back
clock = st.sampled_from(["ok"] * 8 + ["missing", "naive"])
start = st.tuples(st.integers(1_000, 15_000), st.integers(0, 2_000), st.integers(30_000, 100_000))  # cash, qty in 1e-4 BTC, price

tick = st.tuples(st.just("tick"), minutes, bp_move, bp_move, st.just(None),
                 st.sampled_from([False] * 12 + [True]), clock, st.sampled_from([None, Side.BUY, Side.BUY, Side.SELL]))
special = st.sampled_from([("restart",), ("resume",), ("corrupt",)])
event = st.integers(0, 19).flatmap(lambda r: special if r == 0 else tick)  # about 1 in 20 is a restart/resume/damage
sessions = st.tuples(start, st.lists(event, min_size=10, max_size=80))


@pytest.fixture(scope="module")
def session_db(pg_admin_url):
    url = fresh_database(pg_admin_url)
    yield url
    drop_database(pg_admin_url, url)


@contextmanager
def empty_database(url: str):
    """Every session starts from an empty database; DATABASE_URL points at it for the commands."""
    with db.connect(url) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old


class GateProgram:
    """The risk gate alone, on its own connection; restart = a new connection and a new gate."""

    def __init__(self, url):
        self.url, self.conn = url, None
        self.restart()

    def restart(self):
        if self.conn is not None:
            self.conn.close()
        self.conn = db.connect(self.url)
        self.gate = RiskGate(PgStateStore(self.conn))

    def close(self):
        self.conn.close()


class TraderProgram:
    """The whole trading program; restart = stop it and start a new one."""

    def __init__(self, url, exchange):
        self.url, self.exchange, self.plan, self.trader = url, exchange, Plan(), None
        self.restart()

    def restart(self):
        if self.trader is not None:
            self.trader.close()
        self.trader = Trader(self.exchange, strategy=self.plan, database_url=self.url, out=lambda _l: None)
        assert self.trader.start(wait=False)

    def close(self):
        self.trader.close()

    def mirror(self, acct):
        """Since EP03 part 3-2 the trading program reads holdings from the ledger (rules/ledger.md B15):
        put the same holdings there (as corrections under 'unallocated') before the round."""
        want = {"USDT": Decimal(repr(acct.cash)), "BTC": Decimal(repr(acct.positions["BTCUSDT"]))}
        with db.connect(self.url) as conn:
            have = ledger.account_layer(conn)
            for asset, qty in want.items():
                delta = qty - have.get(asset, Decimal(0))
                if delta:
                    ledger.adjust(conn, ledger.UNALLOCATED, asset, delta, "測試：照快照擺出持有量")


def run_session(session, url, program):
    (cash_cents, qty_e4, price0), steps = session
    cash, qty, price = Fraction(cash_cents), Fraction(qty_e4, 10_000), Fraction(price0)
    with empty_database(url):
        assert resume_cmd.main([]) == 0  # first use
        prog = program()
        try:
            yield from _steps(prog, url, steps, cash, qty, price)
        finally:
            prog.close()


def _steps(prog, url, steps, cash, qty, price):
    if True:
        model = Model()
        model.resume()  # the first-use resume above is applied at the first check, like any other
        now = START
        for step in steps:
            kind = step[0]
            if kind == "restart":
                prog.restart()
                continue
            if kind == "resume":
                resume_cmd.main([])
                model.resume()
                continue
            if kind == "corrupt":
                with db.connect(url) as conn:
                    conn.execute("DELETE FROM risk_state")
                model.readable = False
                continue
            _, mins, cash_bp, price_bp, _unused, price_missing, clk, side = step
            now = now + timedelta(minutes=mins)
            cash = (cash * (10_000 + cash_bp) / 10_000).limit_denominator(100)  # keep to whole cents
            price = (price * (10_000 + price_bp) / 10_000).limit_denominator(100)
            when = {"ok": now, "missing": None, "naive": now.replace(tzinfo=None)}[clk]
            acct = Account(cash=float(cash), positions={"BTCUSDT": float(qty)},
                           prices={} if price_missing else {"BTCUSDT": float(price)}, now=when)
            value = exact_value(acct)
            data_ok = clk == "ok" and value is not None
            before_day = model.day
            note(f"{step} -> value={value}")
            yield prog, model, acct, side, data_ok, before_day, when, value


def check_invariants(model: Model, side, approved: bool, data_ok: bool, clock_went_back: bool):
    if side is Side.BUY and model.stopped and model.readable and data_ok:
        hevent("reached: buy attempted in the stop state")
    if side is Side.SELL:
        assert approved, "the rule never blocks a sell"
        return
    if not approved:
        return
    assert model.readable, "a buy was approved while the record was unreadable"
    assert data_ok, "a buy was approved while data was missing"
    assert not clock_went_back, "a buy was approved while the clock had gone backwards"
    assert not model.stopped, "a buy was approved in the stop state (or at a loss of 3% or more)"


@seed(SEED)
@given(steps=sessions)
def test_always_never_hold_for_random_sessions(session_db, steps):
    for prog, model, acct, side, data_ok, before_day, when, value in run_session(steps, session_db, lambda: GateProgram(session_db)):
        gate = prog.gate
        model.reading(when, value)
        went_back = data_ok and before_day is not None and when.astimezone(timezone.utc).date() < before_day
        if side is None:
            gate.update(acct)
            continue
        d = gate.check(Order("BTCUSDT", side, 0.01), acct)
        check_invariants(model, side, d.approved, data_ok, went_back)


@seed(SEED)
@given(steps=sessions)
def test_engine_never_sends_a_buy_the_rule_forbids(session_db, steps):
    """Through the real trading program: rounds with no orders still count as readings, and no buy
    reaches the exchange in the stop state, with missing data, or with an unreadable record."""
    exchange = FakeExchange()
    for prog, model, acct, side, data_ok, before_day, when, value in run_session(
            steps, session_db, lambda: TraderProgram(session_db, exchange)):
        model.reading(when, value)
        went_back = data_ok and before_day is not None and when.astimezone(timezone.utc).date() < before_day
        prog.plan.orders = [] if side is None else [Order("BTCUSDT", side, 0.01)]
        sent_before = len(exchange.received)
        prog.mirror(acct)
        prog.trader.run_once(acct)
        sent = exchange.received[sent_before:]
        if side is not None:
            check_invariants(model, side, bool(sent), data_ok, went_back)
