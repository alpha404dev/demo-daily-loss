"""Failing cases found by the EP02 adversarial review, one test per kept finding, named after the rule
row it breaks. Since EP03 they run on the PostgreSQL record (rules/trader-memory.md M1); findings that
only existed for the JSON file (deep nesting, file permissions) became their database equivalents."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from tradebot import db
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import PgStateStore

from fakes import query

BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.01)
LIMIT_HIT = "當日虧損達 3%"
STOPPED = "已停止，等待人工恢復"
NO_RECORD = "記錄讀不到"
UTC = timezone.utc


def cash(value, when):
    return Account(cash=value, now=when)


@pytest.fixture
def record(db_url):
    assert resume_cmd.main([]) == 0
    with db.connect(db_url) as conn:
        db.migrate(conn)
    return db_url


def write(url, day, baseline, stopped, drop_checks=False) -> None:
    """Put a record straight into the table (as a damaged disk or a person with database access might)."""
    with db.connect(url) as conn:
        if drop_checks:
            conn.execute("ALTER TABLE risk_state DROP CONSTRAINT IF EXISTS risk_state_check, "
                         "DROP CONSTRAINT IF EXISTS risk_state_baseline_check")
        # the pending first-use resume would repair what we write: mark it applied
        conn.execute("INSERT INTO risk_events (kind, control_id) SELECT 'test', id FROM controls "
                     "WHERE id NOT IN (SELECT control_id FROM risk_events WHERE control_id IS NOT NULL)")
        # since EP03 part 3-3 a record the program writes always carries its ledger position (empty ledger: 0)
        conn.execute("INSERT INTO risk_state (id, day, baseline, stopped, ledger_mark) VALUES (1, %s, %s, %s, %s) "
                     "ON CONFLICT (id) DO UPDATE SET day = EXCLUDED.day, baseline = EXCLUDED.baseline, "
                     "stopped = EXCLUDED.stopped, ledger_mark = EXCLUDED.ledger_mark",
                     [day, baseline, stopped, None if day is None else 0])


def gate_on(url, store_cls=PgStateStore) -> RiskGate:
    return RiskGate(store_cls(db.connect(url)))


def writes_fail(url, on: bool) -> None:
    """Every write of the record fails (disk full) until switched off."""
    with db.connect(url) as conn:
        if on:
            conn.execute("""CREATE OR REPLACE FUNCTION disk_full() RETURNS trigger LANGUAGE plpgsql AS $$
                            BEGIN RAISE EXCEPTION 'could not extend file: No space left on device'; END $$;
                            CREATE OR REPLACE TRIGGER disk_full BEFORE INSERT OR UPDATE ON risk_state
                            FOR EACH ROW EXECUTE FUNCTION disk_full();""")
        else:
            conn.execute("DROP TRIGGER IF EXISTS disk_full ON risk_state")


class HookStore(PgStateStore):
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
    write(record, "2026-12-04", "10000", False)
    a_store = HookStore(db.connect(record))
    gate_a, gate_b = RiskGate(a_store), gate_on(record)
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
    fresh = gate_on(record).check(BUY, cash(9_900, datetime(2026, 12, 5, 0, 5, tzinfo=UTC)))
    if b_result["d"].reason == LIMIT_HIT:  # B told the world trading stopped: it must stay stopped
        assert (fresh.approved, fresh.reason) == (False, STOPPED)


@pytest.mark.parametrize(
    "day, baseline",
    [("2026-12-05", "-5"), ("2026-12-05", None), (None, "10000"), ("2026-12-05", "NaN")],
    ids=["baseline-negative", "day-without-baseline", "baseline-without-day", "baseline-nan"],
)
def test_R19_record_with_wrong_content_is_unreadable(record, day, baseline):
    """Findings F3a, F5: damaged records (the database's own checks removed first) count as unreadable."""
    write(record, day, baseline, False, drop_checks=True)
    gate = gate_on(record)
    d = gate.check(BUY, cash(5_000, datetime(2026, 12, 5, 3, 0, tzinfo=UTC)))
    assert (d.approved, d.reason) == (False, NO_RECORD)
    assert gate.check(SELL, cash(5_000, datetime(2026, 12, 5, 3, 0, tzinfo=UTC))).approved is True


def test_R19_resume_repairs_a_damaged_record(record):
    """Finding F4 (database version): resume must get out of a damaged record."""
    write(record, None, "10000", True, drop_checks=True)
    gate = gate_on(record)
    t = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)
    assert gate.check(BUY, cash(10_000, t)).reason == NO_RECORD
    assert resume_cmd.main([]) == 0
    assert gate.check(BUY, cash(10_000, t + timedelta(minutes=1))).approved is True
    assert query(record, "SELECT day, baseline, stopped FROM risk_state") == [(t.date(), Decimal("10000"), False)]


def test_R9_stopped_reason_even_when_the_record_cannot_be_written(record):
    """Finding F6: stopped yesterday, new day, writes failing -> still '已停止，等待人工恢復'."""
    write(record, "2026-12-04", "10000", True)
    writes_fail(record, True)
    d = gate_on(record).check(BUY, cash(9_900, datetime(2026, 12, 5, 1, 0, tzinfo=UTC)))
    assert (d.approved, d.reason) == (False, STOPPED)


@pytest.mark.parametrize("now", [datetime.min.replace(tzinfo=timezone(timedelta(hours=8))),
                                 datetime.max.replace(tzinfo=timezone(timedelta(hours=-8)))])
def test_R7_stopped_reason_with_an_extreme_clock(record, now):
    """Finding F6: in the stop state the reason stays '已停止，等待人工恢復' whatever the clock says."""
    write(record, "2026-12-05", "10000", True)
    d = gate_on(record).check(BUY, cash(9_900, now))
    assert (d.approved, d.reason) == (False, STOPPED)


def test_R2_just_under_3_percent_is_allowed_beyond_28_digits(record):
    """Finding F7: exact arithmetic, not 28-digit rounding (and the database keeps every digit)."""
    gate = gate_on(record)
    t0 = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)
    gate.update(cash(Decimal("1000000000000000000000000000000"), t0))
    d = gate_on(record).check(BUY, cash(Decimal("970000000000000000000000000000.1"), t0 + timedelta(hours=1)))
    assert d.approved is True


@pytest.mark.parametrize(
    "day, baseline",
    [("2026-12-05", "0"), ("2027-06-01", "9800")],  # empty account at the day's start; a clock far ahead
    ids=["zero-baseline", "future-day"],
)
def test_R10_resume_is_a_way_out_of_a_stuck_record(record, day, baseline):
    """Finding F3: buys blocked all day with no stop to release; the person's resume must restart the count."""
    write(record, day, baseline, False)
    gate = gate_on(record)
    t = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)
    assert gate.check(BUY, cash(10_000, t)).approved is False
    assert resume_cmd.main([]) == 0
    assert gate.check(BUY, cash(10_000, t + timedelta(minutes=1))).approved is True


@pytest.mark.xfail(strict=True, reason="red card F2 waiting for the owner: a stop that could not be written is lost on restart")
def test_R15_stop_that_could_not_be_written_survives_a_restart(record):
    write(record, "2026-12-05", "10000", False)
    t = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)
    writes_fail(record, True)
    assert gate_on(record).check(BUY, cash(9_700, t)).approved is False
    restarted = gate_on(record)
    d = restarted.check(BUY, cash(9_900, t + timedelta(minutes=5)))
    assert (d.approved, d.reason) == (False, STOPPED)
