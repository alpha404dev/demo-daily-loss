"""The 'Always / never' section of rules/daily-loss.md as randomized tests.

Random sessions over several days mix price moves, missing data, buys, sells, restarts, resumes,
damaged records, rounds with no orders, and clocks that jump. A small reference model, written
from the table's definitions with exact fractions (not the code under test), tracks the baseline.

Run the full budget with: HYPOTHESIS_PROFILE=thorough uv run pytest tests/test_daily_loss_invariants.py
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

from hypothesis import event as hevent
from hypothesis import given, note, seed
from hypothesis import strategies as st

from tradebot import engine
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import JsonFileStateStore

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

    def reading(self, now: datetime | None, value: Fraction | None) -> None:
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
        if self.readable and not self.stopped:
            return  # nothing to resume: baseline unchanged
        self.readable, self.stopped, self.day, self.baseline = True, False, None, None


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


def run_session(session, use_engine: bool):
    (cash_cents, qty_e4, price0), steps = session
    cash, qty, price = Fraction(cash_cents), Fraction(qty_e4, 10_000), Fraction(price0)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "daily_loss.json"
        assert resume_cmd.main([str(path)]) == 0  # first use
        gate = RiskGate(JsonFileStateStore(path))
        model = Model()
        now = START
        for step in steps:
            kind = step[0]
            if kind == "restart":
                gate = RiskGate(JsonFileStateStore(path))
                continue
            if kind == "resume":
                resume_cmd.main([str(path)])
                model.resume()
                continue
            if kind == "corrupt":
                path.write_text("{damaged", encoding="utf-8")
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
            yield gate, model, acct, side, data_ok, before_day, when, value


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
@given(sessions)
def test_always_never_hold_for_random_sessions(steps):
    for gate, model, acct, side, data_ok, before_day, when, value in run_session(steps, use_engine=False):
        model.reading(when, value)
        went_back = data_ok and before_day is not None and when.astimezone(timezone.utc).date() < before_day
        if side is None:
            gate.update(acct)
            continue
        d = gate.check(Order("BTCUSDT", side, 0.01), acct)
        check_invariants(model, side, d.approved, data_ok, went_back)


class RecordingExchange:
    """Fake exchange: keeps every order it receives."""

    def __init__(self) -> None:
        self.received: list[Order] = []

    def send_order(self, order: Order) -> str:
        self.received.append(order)
        return f"id{len(self.received)}"


@seed(SEED)
@given(sessions)
def test_engine_never_sends_a_buy_the_rule_forbids(steps):
    """Through the real engine: rounds with no orders still count as readings, and no buy
    reaches the exchange in the stop state, with missing data, or with an unreadable record."""
    exchange = RecordingExchange()
    for gate, model, acct, side, data_ok, before_day, when, value in run_session(steps, use_engine=True):
        model.reading(when, value)
        went_back = data_ok and before_day is not None and when.astimezone(timezone.utc).date() < before_day
        orders = [] if side is None else [Order("BTCUSDT", side, 0.01)]
        sent_before = len(exchange.received)
        original = engine.moving_average_cross
        engine.moving_average_cross = lambda _acct, _o=orders: list(_o)
        try:
            engine.run_once(acct, gate, exchange)
        finally:
            engine.moving_average_cross = original
        sent = exchange.received[sent_before:]
        if side is not None:
            check_invariants(model, side, bool(sent), data_ok, went_back)
