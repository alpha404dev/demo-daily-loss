"""Fault drill (EP02 scenarios, on the database since EP03): the record and the exchange misbehave on
purpose during realistic sessions. Each scenario ends by checking what the fake exchange actually
received against the rule table.

EP02's "crash between write and rename" has no database equivalent (a transaction is all or nothing;
the EP03 drills in tests/test_drill_processes.py kill real processes instead)."""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from decimal import Decimal

import pytest

from tradebot import db
from tradebot import resume as resume_cmd
from tradebot.engine import Trader
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import PgStateStore

from fakes import FakeExchange, Plan, at, cash, query, risk_row
from test_review_findings import HookStore, write, writes_fail

BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.01)


class Program:
    """The trading program with a fake exchange; `round` sets this round's orders and runs it."""

    def __init__(self, url, exchange=None):
        self.url, self.ex, self.plan = url, exchange or FakeExchange(), Plan()
        self.trader = Trader(self.ex, strategy=self.plan, database_url=url, out=lambda _l: None)
        assert self.trader.start(wait=False)
        self.sent_at: list[tuple[datetime, Order]] = []

    def round(self, value, when, orders=()):
        self.plan.orders = list(orders)
        results = self.trader.run_once(cash(value, when))
        self.sent_at += [(when, r.order) for r in results if r.sent or r.status == "UNKNOWN"]
        return results

    def restart(self):
        self.trader.close()
        new = Program(self.url, self.ex)
        new.sent_at = self.sent_at
        return new


@pytest.fixture
def record(db_url):
    assert resume_cmd.main([]) == 0
    return db_url


def buys_after(prog: Program, moment: datetime) -> list:
    return [(t, o) for t, o in prog.sent_at if o.side is Side.BUY and t >= moment]


def test_drill_disk_full_at_the_moment_of_the_stop(record):
    """Writes fail exactly when the stop triggers and keep failing for an hour, then recover; then a restart."""
    p = Program(record)
    p.round(10_000, at(0, 8), [BUY])
    writes_fail(record, True)
    p.round(9_700, at(0, 9), [BUY])
    for m in range(0, 60, 10):
        p.round(9_950, at(0, 9, m), [BUY, SELL])
    writes_fail(record, False)
    p.round(9_950, at(0, 10), [BUY, SELL])
    p = p.restart()
    p.round(9_950, at(0, 11), [BUY, SELL])
    assert buys_after(p, at(0, 9)) == []  # no buy reached the exchange after the trigger
    assert sum(o.side is Side.SELL for _, o in p.ex.received) == 8  # every sell went through
    assert risk_row(record)[2] is True  # the stop reached the record once writes worked


@pytest.mark.parametrize(
    "day, baseline",
    [("2026-12-07", "-5"), (None, "10000"), ("2026-12-07", "NaN")],
    ids=["negative", "baseline-without-day", "nan"],
)
def test_drill_record_damaged_while_stopped_never_resumes_by_itself(record, day, baseline):
    p = Program(record)
    p.round(10_000, at(0, 8))
    p.round(9_700, at(0, 9))  # stop triggers on a round with no orders
    write(record, day, baseline, False, drop_checks=True)  # damaged, and "stopped" lost with it
    damaged = query(record, "SELECT day::text, baseline::text, stopped FROM risk_state")
    for h in (10, 11, 12):
        p.round(10_100, at(0, h), [BUY, SELL])
    assert buys_after(p, at(0, 9)) == []
    assert query(record, "SELECT day::text, baseline::text, stopped FROM risk_state") == damaged  # evidence kept


def test_drill_record_deleted_while_stopped(record):
    p = Program(record)
    p.round(10_000, at(0, 8))
    p.round(9_700, at(0, 9))
    query(record, "DELETE FROM risk_state")
    p.round(10_100, at(0, 10), [BUY])
    p = p.restart()
    p.round(10_100, at(1, 8, 30), [BUY])
    assert buys_after(p, at(0, 9)) == []


def test_drill_exchange_timeout_does_not_lose_the_stop(record):
    """The exchange times out (the order actually arrived); the order is 待查 and the stop still holds."""
    ex = FakeExchange()
    ex.behaviour[2] = "timeout"
    p = Program(record, ex)
    p.round(10_000, at(0, 8), [BUY])
    [r] = p.round(9_800, at(0, 9), [BUY])
    assert r.status == "UNKNOWN"
    p.round(9_690, at(0, 9, 5), [SELL])  # only a sell this round: the end-of-round look stops it
    p.round(9_950, at(0, 9, 10), [BUY])
    assert buys_after(p, at(0, 9, 5)) == []
    assert [o.side for _, o in ex.received] == [Side.BUY, Side.BUY, Side.SELL]  # exchange's own record


def test_drill_clock_jumps_back_across_0800(record):
    """Clock correction moves time from 08:05 back to 07:55 (previous trading day)."""
    p = Program(record)
    p.round(10_000, at(0, 8))
    p.round(9_000, at(1, 8, 5))  # new day, baseline 9,000
    p.round(8_950, at(1, 7, 55), [BUY])  # clock went back: treat as bad data (loss only 0.56%)
    p.round(9_000, at(1, 8, 10), [BUY])  # clock fine again, no loss vs 9,000
    assert [t for t, o in p.sent_at if o.side is Side.BUY] == [at(1, 8, 10)]
    assert risk_row(record)[1] == Decimal("9000")  # not moved back to the earlier day


def _hooked_program(url):
    """A program whose record store can run something between reading and writing the record."""
    p = Program(url)
    hook_store = HookStore(p.trader.store.conn)
    p.trader.store = hook_store
    p.trader.gate = RiskGate(hook_store)
    return p, hook_store


def test_drill_resume_lands_while_a_check_is_running(record):
    """The person runs resume while the program is between reading and writing the record (same day):
    the instruction waits in the controls table and takes effect at the next check."""
    p, store = _hooked_program(record)
    p.round(10_000, at(0, 8))
    p.round(9_700, at(0, 9))
    store.hook = lambda: resume_cmd.main([])
    p.round(9_700, at(0, 9, 30), [BUY])  # this check had already read "stopped"
    p.round(9_700, at(0, 9, 35), [BUY])  # next round sees the resume
    assert [t for t, o in p.sent_at if o.side is Side.BUY] == [at(0, 9, 35)]


def test_drill_resume_racing_the_0800_rollover_is_not_lost(record):
    """Stopped yesterday; the person resumes at the very moment the program writes the new day's baseline."""
    p, store = _hooked_program(record)
    p.round(10_000, at(0, 8))
    p.round(9_700, at(0, 9))
    store.hook = lambda: resume_cmd.main([])
    p.round(9_700, at(1, 8), [BUY])
    p.round(9_700, at(1, 8, 5), [BUY])
    assert [t for t, o in p.sent_at if o.side is Side.BUY] == [at(1, 8, 5)]


def test_drill_resume_from_a_real_second_process_while_the_program_runs(record):
    """A real `python -m tradebot.resume` from another window, while the trading program holds its lock."""
    p = Program(record)
    p.round(10_000, at(0, 8))
    p.round(9_700, at(0, 9))
    started = time.monotonic()
    out = subprocess.run([sys.executable, "-m", "tradebot.resume"], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0 and "已送出恢復指令" in out.stdout
    assert time.monotonic() - started < 10  # it does not wait for the program
    p.round(9_700, at(0, 9, 5), [BUY])
    assert [t for t, o in p.sent_at if o.side is Side.BUY] == [at(0, 9, 5)]


def test_drill_two_gates_on_one_record_during_a_check(record):
    """Old and new gate both checking for a moment (the trading-program lock prevents this for whole
    programs, M8); the record lock still keeps a stop one of them wrote."""
    write(record, "2026-12-07", "10000", False)
    old_store = HookStore(db.connect(record))
    old_gate, new_gate = RiskGate(old_store), RiskGate(PgStateStore(db.connect(record)))
    import threading

    results = {}

    def new_sees_the_drop():
        t = threading.Thread(target=lambda: results.update(d=new_gate.check(BUY, cash(9_600, at(0, 9)))))
        t.start()
        time.sleep(0.3)
        results["t"] = t

    old_store.hook = new_sees_the_drop
    old_gate.check(BUY, cash(9_800, at(0, 9)))
    results["t"].join(5)
    assert results["d"].approved is False
    assert risk_row(record)[2] is True
    assert old_gate.check(BUY, cash(9_900, at(0, 9, 5))).approved is False
