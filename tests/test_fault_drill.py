"""Fault drill: the record file and the exchange misbehave on purpose during realistic sessions.

Each scenario ends by checking what the fake exchange actually received against the rule table.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from tradebot import engine
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import JsonFileStateStore, StateWriteFailed

TW = timezone(timedelta(hours=8))
DAY0 = datetime(2026, 12, 7, tzinfo=TW)
BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.01)


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return DAY0 + timedelta(days=day, hours=hh, minutes=mm)


def cash(value: float, when: datetime) -> Account:
    return Account(cash=value, now=when)


class FakeExchange:
    """Keeps its own record of every order it accepted; can time out on chosen calls."""

    def __init__(self, timeout_on: set[int] | None = None) -> None:
        self.accepted: list[tuple[datetime | None, Order]] = []
        self.calls = 0
        self.timeout_on = timeout_on or set()
        self.now: datetime | None = None

    def send_order(self, order: Order) -> str:
        self.calls += 1
        if self.calls in self.timeout_on:
            # the worst kind of timeout: the order went through but the caller never hears back
            self.accepted.append((self.now, order))
            raise TimeoutError("exchange did not answer in time")
        self.accepted.append((self.now, order))
        return f"id{self.calls}"


class FaultyStore(JsonFileStateStore):
    """The real file store, plus switches to make writes fail or to run something between load and save."""

    def __init__(self, path) -> None:
        super().__init__(path)
        self.fail_saves = False
        self.after_load = None

    def load(self):
        state = super().load()
        if self.after_load is not None:
            hook, self.after_load = self.after_load, None
            hook()
        return state


def resume_from_another_program(record, results: list):
    """Start the resume command in parallel (as the person would, from another window) and give it time to run."""

    def run():
        results.append(resume_cmd.main([str(record)]))

    def hook():
        t = threading.Thread(target=run)
        t.start()
        results.append(t)
        time.sleep(0.3)

    return hook

    def save(self, state) -> None:
        if self.fail_saves:
            raise StateWriteFailed("disk full (injected)")
        super().save(state)


def run_round(acct: Account, gate: RiskGate, exchange: FakeExchange, orders: list[Order]):
    exchange.now = acct.now
    original = engine.moving_average_cross
    engine.moving_average_cross = lambda _a: list(orders)
    try:
        return engine.run_once(acct, gate, exchange)
    finally:
        engine.moving_average_cross = original


@pytest.fixture
def record(tmp_path):
    path = tmp_path / "daily_loss.json"
    assert resume_cmd.main([str(path)]) == 0
    return path


def buys_after(exchange: FakeExchange, moment: datetime) -> list:
    return [(t, o) for t, o in exchange.accepted if o.side is Side.BUY and t is not None and t >= moment]


def test_drill_disk_full_at_the_moment_of_the_stop(record):
    """Write fails exactly when the stop triggers, keeps failing for an hour, then recovers; then a restart."""
    store = FaultyStore(record)
    gate = RiskGate(store)
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), gate, ex, [BUY])
    store.fail_saves = True
    d = gate.check(BUY, cash(9_700, at(0, 9)))
    assert d.approved is False
    for m in range(0, 60, 10):
        run_round(cash(9_950, at(0, 9, m)), gate, ex, [BUY, SELL])
    store.fail_saves = False
    run_round(cash(9_950, at(0, 10)), gate, ex, [BUY, SELL])
    restarted = RiskGate(JsonFileStateStore(record))
    run_round(cash(9_950, at(0, 11)), restarted, ex, [BUY, SELL])
    assert buys_after(ex, at(0, 9)) == []  # no buy reached the exchange after the trigger
    assert sum(o.side is Side.SELL for _, o in ex.accepted) == 8  # every sell went through
    assert json.loads(record.read_text())["stopped"] is True  # the stop reached the record once writes worked


def test_drill_crash_between_write_and_rename_keeps_old_record(record, monkeypatch):
    gate = RiskGate(JsonFileStateStore(record))
    gate.update(cash(10_000, at(0, 8)))
    before = record.read_text()

    def crash(*_a, **_k):
        raise OSError("power cut during rename (injected)")

    monkeypatch.setattr(os, "replace", crash)
    d = gate.check(BUY, cash(9_700, at(0, 9)))
    monkeypatch.undo()
    assert d.approved is False
    assert record.read_text() == before  # old record intact, still readable
    assert not list(record.parent.glob("*.tmp"))  # no half-written leftovers
    assert gate.check(BUY, cash(9_950, at(0, 9, 5))).approved is False  # still stopped in this process
    assert json.loads(record.read_text())["stopped"] is True  # and written on the next successful save


@pytest.mark.parametrize(
    "content",
    [
        b'{"day": "2026-12-06", "baseline": "10000", "stopped": "false"}',
        b'{"day": "2026-12-06", "baseline": "NaN", "stopped": false}',
        b'{"day": "yesterday", "baseline": "10000", "stopped": false}',
        b'{"baseline": "10000", "stopped": false}',
        b"[]",
        b"\xff\xfe garbage",
    ],
)
def test_drill_record_damaged_while_stopped_never_resumes_by_itself(record, content):
    gate = RiskGate(JsonFileStateStore(record))
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), gate, ex, [])
    run_round(cash(9_700, at(0, 9)), gate, ex, [])  # stop triggers on a round with no orders
    record.write_bytes(content)
    for h in (10, 11, 12):
        run_round(cash(10_100, at(0, h)), gate, ex, [BUY, SELL])
    assert buys_after(ex, at(0, 9)) == []
    assert record.read_bytes() == content  # the program did not overwrite the evidence


def test_drill_record_deleted_while_stopped(record):
    gate = RiskGate(JsonFileStateStore(record))
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), gate, ex, [])
    run_round(cash(9_700, at(0, 9)), gate, ex, [])
    record.unlink()
    run_round(cash(10_100, at(0, 10)), gate, ex, [BUY])
    run_round(cash(10_100, at(1, 8, 30)), RiskGate(JsonFileStateStore(record)), ex, [BUY])
    assert buys_after(ex, at(0, 9)) == []


def test_drill_exchange_timeout_does_not_lose_the_stop(record):
    """The exchange times out (order actually filled) mid-session; the stop must still hold afterwards."""
    gate = RiskGate(JsonFileStateStore(record))
    ex = FakeExchange(timeout_on={2})
    run_round(cash(10_000, at(0, 8)), gate, ex, [BUY])
    with pytest.raises(TimeoutError):
        run_round(cash(9_800, at(0, 9)), gate, ex, [BUY])  # round aborted before the end-of-round look
    run_round(cash(9_690, at(0, 9, 5)), gate, ex, [SELL])  # only a sell this round: the end-of-round look stops it
    run_round(cash(9_950, at(0, 9, 10)), gate, ex, [BUY])
    assert buys_after(ex, at(0, 9, 5)) == []
    assert [o.side for _, o in ex.accepted] == [Side.BUY, Side.BUY, Side.SELL]  # exchange's own record


def test_drill_clock_jumps_back_across_0800(record):
    """Clock correction moves time from 08:05 back to 07:55 (previous trading day)."""
    gate = RiskGate(JsonFileStateStore(record))
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), gate, ex, [])
    run_round(cash(9_000, at(1, 8, 5)), gate, ex, [])  # new day, baseline 9,000
    run_round(cash(8_950, at(1, 7, 55)), gate, ex, [BUY])  # clock went back: treat as bad data (loss only 0.56%)
    run_round(cash(9_000, at(1, 8, 10)), gate, ex, [BUY])  # clock fine again, no loss vs 9,000
    assert [t for t, o in ex.accepted if o.side is Side.BUY] == [at(1, 8, 10)]
    assert json.loads(record.read_text())["baseline"] == "9000"  # not moved back to the earlier day


def test_drill_resume_lands_while_a_check_is_running(record):
    """The person runs resume while the program is between reading and writing the record (same day).
    The record lock makes the resume wait its turn; it takes effect right after."""
    store = FaultyStore(record)
    gate = RiskGate(store)
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), gate, ex, [])
    run_round(cash(9_700, at(0, 9)), gate, ex, [])
    results: list = []
    store.after_load = resume_from_another_program(record, results)
    run_round(cash(9_700, at(0, 9, 30)), gate, ex, [BUY])  # this check had already read "stopped"
    results[0].join(5)
    assert results[1] == 0
    run_round(cash(9_700, at(0, 9, 35)), gate, ex, [BUY])  # next round sees the resume
    assert [t for t, o in ex.accepted if o.side is Side.BUY] == [at(0, 9, 35)]


def test_drill_resume_racing_the_0800_rollover_is_not_lost(record):
    """Stopped yesterday; the person resumes at the very moment the program writes the new day's baseline."""
    store = FaultyStore(record)
    gate = RiskGate(store)
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), gate, ex, [])
    run_round(cash(9_700, at(0, 9)), gate, ex, [])
    results: list = []
    store.after_load = resume_from_another_program(record, results)
    run_round(cash(9_700, at(1, 8)), gate, ex, [BUY])  # program writes the rollover; resume waits for the lock
    results[0].join(5)
    assert results[1] == 0
    run_round(cash(9_700, at(1, 8, 5)), gate, ex, [BUY])
    assert [t for t, o in ex.accepted if o.side is Side.BUY] == [at(1, 8, 5)]


def test_drill_two_bot_processes_overlap_during_a_restart(record):
    """Old and new process both running for a moment; the old one triggers the stop while the new one is mid-check."""
    old_store = FaultyStore(record)
    old_gate, new_gate = RiskGate(old_store), RiskGate(FaultyStore(record))
    ex = FakeExchange()
    run_round(cash(10_000, at(0, 8)), old_gate, ex, [])
    new_store = new_gate._store

    def old_process_sees_the_drop():
        t = threading.Thread(target=lambda: run_round(cash(9_600, at(0, 9)), old_gate, ex, [BUY]))
        t.start()
        time.sleep(0.3)
        holder.append(t)

    holder: list = []
    new_store.after_load = old_process_sees_the_drop
    run_round(cash(9_800, at(0, 9)), new_gate, ex, [BUY])  # new process read the record before the drop
    holder[0].join(5)
    run_round(cash(9_900, at(0, 9, 5)), new_gate, ex, [BUY])
    run_round(cash(9_900, at(0, 9, 5)), old_gate, ex, [BUY])
    assert json.loads(record.read_text())["stopped"] is True
    assert buys_after(ex, at(0, 9, 1)) == []


def test_drill_resume_from_a_real_second_process_waits_for_the_lock(record):
    """Cross-process check of the record lock: a real `python -m tradebot.resume` waits while the bot holds it."""
    import subprocess
    import sys

    store = JsonFileStateStore(record)
    with store.locked():
        proc = subprocess.Popen([sys.executable, "-m", "tradebot.resume", str(record)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1.0)
        assert proc.poll() is None  # still waiting for the bot to finish with the record
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0 and "已" in out
