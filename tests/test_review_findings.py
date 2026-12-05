"""Failing cases found by the adversarial review (Sonnet subagent), one test per kept finding,
named after the rule row it breaks. Reproductions were rerun by the author before adding them."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import JsonFileStateStore

BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.01)
LIMIT_HIT = "當日虧損達 3%"
STOPPED = "已停止，等待人工恢復"
NO_RECORD = "記錄讀不到"
UTC = timezone.utc


def cash(value, when):
    return Account(cash=value, now=when)


@pytest.fixture
def record(tmp_path):
    path = tmp_path / "daily_loss.json"
    assert resume_cmd.main([str(path)]) == 0
    return path


def write(record, payload) -> None:
    record.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")


class HookStore(JsonFileStateStore):
    """Runs `hook` right after reading the record, before the gate writes it back."""

    hook = None

    def load(self):
        state = super().load()
        hook, self.hook = self.hook, None
        if hook:
            hook()
        return state


def test_R15_a_stop_one_gate_reported_survives_a_second_gate_on_the_same_record(record):
    """Finding F1: two programs on one record (e.g. old and new process overlapping at restart)."""
    write(record, {"day": "2026-12-04", "baseline": "10000", "stopped": False})
    a_store = HookStore(record)
    gate_a, gate_b = RiskGate(a_store), RiskGate(JsonFileStateStore(record))
    b_result = {}

    def program_b():
        b_result["d"] = gate_b.check(BUY, cash(9_500, datetime(2026, 12, 4, 23, 0, tzinfo=UTC)))

    def start_b_mid_way():
        t = threading.Thread(target=program_b)
        t.start()
        b_result["thread"] = t
        time.sleep(0.3)  # give B every chance to run while A sits between reading and writing

    a_store.hook = start_b_mid_way
    gate_a.check(BUY, cash(9_900, datetime(2026, 12, 5, 0, 0, tzinfo=UTC)))
    b_result["thread"].join(5)
    fresh = RiskGate(JsonFileStateStore(record)).check(BUY, cash(9_900, datetime(2026, 12, 5, 0, 5, tzinfo=UTC)))
    if b_result["d"].reason == LIMIT_HIT:  # B told the world trading stopped: it must stay stopped
        assert (fresh.approved, fresh.reason) == (False, STOPPED)


@pytest.mark.parametrize(
    "payload",
    [
        {"day": "2026-12-05", "baseline": True, "stopped": False},
        {"day": "2026-12-05", "baseline": 10000, "stopped": False},
        {"day": "2026-12-05", "baseline": "-5", "stopped": False},
        {"day": "2026-12-05", "baseline": None, "stopped": False},
        {"day": None, "baseline": "10000", "stopped": False},
        "[" * 200_000,
    ],
    ids=["baseline-true", "baseline-number", "baseline-negative", "day-without-baseline", "baseline-without-day", "deep-nesting"],
)
def test_R19_record_with_wrong_content_is_unreadable(record, payload):
    """Findings F3a, F4, F5: damaged-but-parseable records must count as unreadable."""
    write(record, payload)
    gate = RiskGate(JsonFileStateStore(record))
    d = gate.check(BUY, cash(5_000, datetime(2026, 12, 5, 3, 0, tzinfo=UTC)))
    assert (d.approved, d.reason) == (False, NO_RECORD)
    assert gate.check(SELL, cash(5_000, datetime(2026, 12, 5, 3, 0, tzinfo=UTC))).approved is True


def test_R19_resume_repairs_a_deeply_nested_record(record, capsys):
    """Finding F4: resume must not crash on a damaged record."""
    write(record, "[" * 200_000)
    assert resume_cmd.main([str(record)]) == 0
    assert json.loads(record.read_text()) == {"day": None, "baseline": None, "stopped": False}


def test_R9_stopped_reason_even_when_the_record_cannot_be_written(record):
    """Finding F6: stopped yesterday, new day, folder read-only -> still '已停止，等待人工恢復'."""
    write(record, {"day": "2026-12-04", "baseline": "10000", "stopped": True})
    os.chmod(record.parent, 0o500)
    try:
        d = RiskGate(JsonFileStateStore(record)).check(BUY, cash(9_900, datetime(2026, 12, 5, 1, 0, tzinfo=UTC)))
    finally:
        os.chmod(record.parent, 0o700)
    assert (d.approved, d.reason) == (False, STOPPED)


@pytest.mark.parametrize("now", [datetime.min.replace(tzinfo=timezone(timedelta(hours=8))),
                                 datetime.max.replace(tzinfo=timezone(timedelta(hours=-8)))])
def test_R7_stopped_reason_with_an_extreme_clock(record, now):
    """Finding F6: in the stop state the reason stays '已停止，等待人工恢復' whatever the clock says."""
    write(record, {"day": "2026-12-05", "baseline": "10000", "stopped": True})
    d = RiskGate(JsonFileStateStore(record)).check(BUY, cash(9_900, now))
    assert (d.approved, d.reason) == (False, STOPPED)


def test_R2_just_under_3_percent_is_allowed_beyond_28_digits(record):
    """Finding F7: exact arithmetic, not 28-digit rounding."""
    gate = RiskGate(JsonFileStateStore(record))
    t0 = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)
    gate.update(cash(Decimal("1000000000000000000000000000000"), t0))
    d = gate.check(BUY, cash(Decimal("970000000000000000000000000000.1"), t0 + timedelta(hours=1)))
    assert d.approved is True


@pytest.mark.parametrize(
    "stuck",
    [
        {"day": "2026-12-05", "baseline": "0", "stopped": False},  # day started with an empty account
        {"day": "2027-06-01", "baseline": "9800", "stopped": False},  # one reading from a clock far ahead
    ],
    ids=["zero-baseline", "future-day"],
)
def test_R10_resume_is_a_way_out_of_a_stuck_record(record, stuck):
    """Finding F3: buys blocked all day with no stop to release; the person's resume must restart the count."""
    write(record, stuck)
    gate = RiskGate(JsonFileStateStore(record))
    t = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)
    assert gate.check(BUY, cash(10_000, t)).approved is False
    assert resume_cmd.main([str(record)]) == 0
    assert gate.check(BUY, cash(10_000, t + timedelta(minutes=1))).approved is True


@pytest.mark.xfail(strict=True, reason="red card F2 waiting for the owner: a stop that could not be written is lost on restart")
def test_R15_stop_that_could_not_be_written_survives_a_restart(record):
    write(record, {"day": "2026-12-05", "baseline": "10000", "stopped": False})
    t = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)
    os.chmod(record.parent, 0o500)
    try:
        assert RiskGate(JsonFileStateStore(record)).check(BUY, cash(9_700, t)).approved is False
        restarted = RiskGate(JsonFileStateStore(record))
        d = restarted.check(BUY, cash(9_900, t + timedelta(minutes=5)))
    finally:
        os.chmod(record.parent, 0o700)
    assert (d.approved, d.reason) == (False, STOPPED)
