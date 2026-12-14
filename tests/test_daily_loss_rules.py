"""One test per row of rules/daily-loss.md. Expected values are copied from the table.

Since EP03 the record lives in PostgreSQL: running every row here on the database is
rules/trader-memory.md M1 ("R1-R25 behave exactly as before").
"""
from datetime import datetime, timedelta, timezone

import pytest

from tradebot import db
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import PgStateStore

TW = timezone(timedelta(hours=8))  # Taiwan / Hong Kong time; the trading day starts 08:00 here
DAY0 = datetime(2026, 12, 7, tzinfo=TW)

# Reasons, copied from the table
LIMIT_HIT = "當日虧損達 3%"
STOPPED = "已停止，等待人工恢復"
NO_DATA = "資料不足"
NO_RECORD = "記錄讀不到"

BUY = Order("BTCUSDT", Side.BUY, 0.01)
SELL = Order("BTCUSDT", Side.SELL, 0.05)


def at(day: int, hh: int, mm: int = 0) -> datetime:
    """Taiwan wall-clock time on DAY0 + day."""
    return DAY0 + timedelta(days=day, hours=hh, minutes=mm)


def cash(value: float, when: datetime) -> Account:
    return Account(cash=value, now=when)


def new_gate(url) -> RiskGate:
    """A fresh gate on the same database = the program after a restart."""
    return RiskGate(PgStateStore(db.connect(url)))


def blocked(decision, reason: str) -> bool:
    return decision.approved is False and decision.reason == reason


@pytest.fixture
def state_file(db_url):
    """The record (in the test's own database). First use: the one-line resume command."""
    assert resume_cmd.main([]) == 0
    return db_url


@pytest.fixture
def gate(state_file):
    g = new_gate(state_file)
    g.update(cash(10_000, at(0, 8)))  # 08:00 Taiwan: day starts, baseline 10,000
    return g


def assert_in_stop_state(gate: RiskGate, when: datetime) -> None:
    """'進入停止狀態' observed from outside: a buy with no loss at all is still refused."""
    d = gate.check(BUY, cash(10_000, when))
    assert blocked(d, STOPPED), d


def trigger_stop(gate: RiskGate) -> None:
    d = gate.check(BUY, cash(9_700, at(0, 9)))
    assert blocked(d, LIMIT_HIT), d


def test_R1_below_3_percent_buys_allowed(gate):
    assert gate.check(BUY, cash(9_800, at(0, 10))).approved is True


def test_R2_2_99_percent_still_allowed(gate):
    assert gate.check(BUY, cash(9_701, at(0, 10))).approved is True


def test_R3_exactly_3_percent_stops(gate):
    d = gate.check(BUY, cash(9_700, at(0, 10)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(gate, at(0, 10, 1))


def test_R4_above_3_percent_stops(gate):
    d = gate.check(BUY, cash(9_500, at(0, 10)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(gate, at(0, 10, 1))


def test_R5_unrealized_loss_counts(state_file):
    g = new_gate(state_file)
    g.update(Account(cash=5_000, positions={"BTCUSDT": 0.1}, prices={"BTCUSDT": 50_000}, now=at(0, 8)))
    d = g.check(BUY, Account(cash=5_000, positions={"BTCUSDT": 0.1}, prices={"BTCUSDT": 47_000}, now=at(0, 10)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(g, at(0, 10, 1))


def test_R6_after_stop_sells_still_allowed(gate):
    trigger_stop(gate)
    assert gate.check(SELL, cash(9_700, at(0, 10))).approved is True


def test_R7_after_stop_every_buy_blocked_even_tiny(gate):
    trigger_stop(gate)
    d = gate.check(Order("BTCUSDT", Side.BUY, 0.001), cash(9_700, at(0, 10)))
    assert blocked(d, STOPPED), d


def test_R8_price_recovery_does_not_resume(gate):
    trigger_stop(gate)
    d = gate.check(BUY, cash(9_900, at(0, 12)))
    assert blocked(d, STOPPED), d


def test_R9_new_day_does_not_resume(gate):
    trigger_stop(gate)
    d = gate.check(BUY, cash(9_700, at(1, 8)))
    assert blocked(d, STOPPED), d


def test_R10_only_a_person_resumes(gate, state_file):
    trigger_stop(gate)
    assert blocked(gate.check(BUY, cash(9_900, at(0, 10))), STOPPED)
    assert resume_cmd.main([]) == 0
    assert gate.check(BUY, cash(9_900, at(0, 10, 5))).approved is True


def test_R11_new_day_new_baseline_yesterdays_loss_not_carried(state_file):
    g = new_gate(state_file)
    g.update(cash(10_000, at(0, 8)))
    g.update(cash(9_800, at(1, 8)))
    assert g.check(BUY, cash(9_600, at(1, 10))).approved is True


def test_R12_new_day_judged_against_new_baseline(state_file):
    g = new_gate(state_file)
    g.update(cash(10_000, at(0, 8)))
    g.update(cash(9_800, at(1, 8)))
    d = g.check(BUY, cash(9_506, at(1, 10)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(g, at(1, 10, 1))


def test_R13_taiwan_0759_still_previous_day(gate):
    d = gate.check(BUY, cash(9_700, at(1, 7, 59)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(gate, at(1, 8))


def test_R14_restart_remembers_todays_baseline(gate, state_file):
    restarted = new_gate(state_file)
    restarted.update(cash(9_800, at(0, 12)))
    d = restarted.check(BUY, cash(9_700, at(0, 14)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(restarted, at(0, 14, 1))


def test_R15_restart_remembers_stop(gate, state_file):
    trigger_stop(gate)
    restarted = new_gate(state_file)
    d = restarted.check(BUY, cash(10_000, at(0, 11)))
    assert blocked(d, STOPPED), d


NO_BTC_PRICE = dict(cash=5_000, positions={"BTCUSDT": 0.1}, prices={})


def test_R16_missing_price_blocks_buys_without_stopping(gate):
    d = gate.check(BUY, Account(**NO_BTC_PRICE, now=at(0, 10)))
    assert blocked(d, NO_DATA), d
    # not a stop: once data is back at a 1% loss, buys are allowed again
    back = Account(cash=5_000, positions={"BTCUSDT": 0.1}, prices={"BTCUSDT": 49_000}, now=at(0, 10, 5))
    assert gate.check(BUY, back).approved is True


def test_R17_missing_price_sells_still_allowed(gate):
    assert gate.check(SELL, Account(**NO_BTC_PRICE, now=at(0, 10))).approved is True


def test_R18_data_back_normal_judgement(gate):
    gate.check(BUY, Account(**NO_BTC_PRICE, now=at(0, 10)))
    back = Account(cash=5_000, positions={"BTCUSDT": 0.1}, prices={"BTCUSDT": 49_000}, now=at(0, 10, 5))
    assert gate.check(BUY, back).approved is True  # 5,000 + 4,900 = 9,900, loss 1.00%


@pytest.mark.parametrize("damage", ["baseline-without-day", "negative-baseline", "missing"])
def test_R19_unreadable_record_blocks_buys_sells_still_allowed(gate, state_file, damage):
    """The database is reachable but the record is damaged or missing (R19 as worded since EP03)."""
    with db.connect(state_file) as conn:
        if damage == "missing":
            conn.execute("DELETE FROM risk_state")
        else:  # someone removed the database's own checks first, then wrote nonsense
            conn.execute("ALTER TABLE risk_state DROP CONSTRAINT IF EXISTS risk_state_check, DROP CONSTRAINT IF EXISTS risk_state_baseline_check")
            conn.execute("UPDATE risk_state SET day = NULL" if damage == "baseline-without-day" else "UPDATE risk_state SET baseline = -5")
    d = gate.check(BUY, cash(10_000, at(0, 10)))
    assert blocked(d, NO_RECORD), d
    assert gate.check(SELL, cash(10_000, at(0, 10))).approved is True


def test_R20_no_loss_no_block(gate):
    assert gate.check(BUY, cash(10_000, at(0, 10))).approved is True


def test_R21_known_limit_withdrawal_counts_as_loss(gate):
    d = gate.check(BUY, cash(10_000 - 300, at(0, 10)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(gate, at(0, 10, 1))


def test_R22_resume_rebaselines_at_current_value(gate, state_file):
    trigger_stop(gate)
    assert resume_cmd.main([]) == 0
    assert gate.check(BUY, cash(9_700, at(0, 10))).approved is True


def test_R23_after_resume_another_3_percent_stops_again(gate, state_file):
    trigger_stop(gate)
    assert resume_cmd.main([]) == 0
    assert gate.check(BUY, cash(9_700, at(0, 10))).approved is True
    d = gate.check(BUY, cash(9_409, at(0, 11)))
    assert blocked(d, LIMIT_HIT), d
    assert_in_stop_state(gate, at(0, 11, 1))


def test_R24_system_off_at_0800_first_reading_is_baseline(gate, state_file):
    # gate set yesterday's (DAY0) baseline 10,000; the program is off at DAY1 08:00
    restarted = new_gate(state_file)
    restarted.update(cash(9_900, at(1, 10)))
    assert restarted.check(BUY, cash(9_700, at(1, 11))).approved is True


# R25 (known limit: price age is not judged) has no automated test: it describes a check the
# system deliberately does not make, and account data carries no price timestamp to vary.
