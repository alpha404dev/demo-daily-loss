"""One test per row R26-R32 of rules/daily-loss.md (EP03 part 3-3: deposits and withdrawals are not
profit or loss), through the real trading program and the ledger.

Prices stay the same in every example, so a change of total value that is not a deposit or withdrawal is
written as a correction (an 'adjustment' row, which counts as profit or loss), e.g. "total value falls to
9,409" = a correction of −291 USDT.
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from itertools import accumulate

import pytest
from hypothesis import assume, given, note, seed, settings
from hypothesis import strategies as st

from tradebot import allocate as allocate_cmd
from tradebot import db, ledger
from tradebot import resume as resume_cmd
from tradebot.ledger import Transfer

from conftest import drop_database, fresh_database
from fakes import at, query
from test_ledger_rules import B_BUY, Desk

LIMIT_HIT = "當日虧損達 3%"
NO_DATA = "資料不足"


@pytest.fixture
def day(db_url):
    """Opening 10,000 USDT; 08:00 today's baseline 10,000."""
    assert resume_cmd.main([]) == 0
    d = Desk(db_url, {"USDT": D(10_000)})
    d.round(when=at(0, 8))
    yield d
    d.close()


def withdraw(d, qty, tid):
    d.ex.events.append(Transfer(tid, "USDT", D(-qty)))


def deposit(d, qty, tid):
    d.ex.events.append(Transfer(tid, "USDT", D(qty)))


def pnl(d, qty):
    with db.connect(d.url) as conn:
        ledger.adjust(conn, ledger.UNALLOCATED, "USDT", D(qty), "測試：價格不變下的盈虧")


def total(d):
    return d.acct("USDT")


def record(d):
    return query(d.url, "SELECT baseline, stopped FROM risk_state")[0]


def test_R26_a_withdrawal_is_not_a_loss(day):
    withdraw(day, 300, "w1")
    [r] = day.round(B_BUY, when=at(0, 10))
    assert total(day) == 9_700
    assert r.sent is True
    assert record(day) == (D(10_000), False)


def test_R27_after_a_withdrawal_a_real_3_percent_loss_still_stops(day):
    withdraw(day, 300, "w1")
    day.round(when=at(0, 10))
    pnl(day, -291)
    [r] = day.round(B_BUY, when=at(0, 11))
    assert total(day) == 9_409
    assert (r.sent, r.reason) == (False, LIMIT_HIT)
    assert record(day)[1] is True


def test_R28_just_under_the_line_with_the_adjusted_baseline(day):
    withdraw(day, 300, "w1")
    day.round(when=at(0, 10))
    pnl(day, -290)
    [r] = day.round(B_BUY, when=at(0, 11))
    assert total(day) == 9_410
    assert r.sent is True


def test_R29_a_deposit_does_not_cover_a_loss(day):
    deposit(day, 500, "d1")
    day.round(when=at(0, 10))
    pnl(day, -315)
    [r] = day.round(B_BUY, when=at(0, 11))
    assert total(day) == 10_185
    assert (r.sent, r.reason) == (False, LIMIT_HIT)
    assert record(day)[1] is True


def test_R30_transfers_before_the_baseline_was_taken_are_not_counted_again(day):
    withdraw(day, 300, "w1")
    day.round(when=at(0, 10))
    assert resume_cmd.main([]) == 0  # 11:00: not stopped, resume = start counting again
    day.round(when=at(0, 11))
    assert record(day) == (D(9_700), False)
    pnl(day, -291)
    [r] = day.round(B_BUY, when=at(0, 13))
    assert total(day) == 9_409
    assert (r.sent, r.reason) == (False, LIMIT_HIT)
    assert record(day) == (D(9_700), True)


def test_R31_withdrawing_everything_is_missing_data_not_a_stop(day):
    withdraw(day, 10_000, "w1")
    [r] = day.round(B_BUY, when=at(0, 10))
    assert total(day) == 0
    assert (r.sent, r.reason) == (False, NO_DATA)
    assert record(day)[1] is False


def test_R32_an_allocation_is_not_a_transfer(day):
    assert allocate_cmd.main(["ma_cross", "USDT", "1000"]) == 0
    [r] = day.round(B_BUY, when=at(0, 10))
    assert day.pos("ma_cross", "USDT") == 1000 and total(day) == 10_000
    assert r.sent is True
    assert record(day) == (D(10_000), False)


# ---- always / never (as corrected, see rules/daily-loss.md): with prices unchanged, a deposit or withdrawal
# never changes today's loss amount (adjusted baseline - total value). The percentage's denominator does move.

@pytest.fixture(scope="module")
def module_db(pg_admin_url):
    return pg_admin_url


transfer_st = st.lists(st.integers(-4_000, 4_000).filter(lambda x: x != 0), min_size=1, max_size=6)


@seed(20261215)
@settings(max_examples=int(os.environ.get("TRANSFER_EXAMPLES", "60")))
@given(loss=st.integers(0, 600), transfers=transfer_st, resume_at=st.one_of(st.none(), st.integers(0, 6)))
def test_inv_transfers_never_change_the_loss_amount(module_db, loss, transfers, resume_at):
    """Model: adjusted baseline = 10,000 + every transfer of the day, whether or not a resume came in
    between (R30); a real loss L stops trading exactly when L >= 3% of the adjusted baseline."""
    prefix = list(accumulate(transfers, initial=10_000))
    assume(min(prefix) > 0 and prefix[-1] - loss > 0)  # never below zero: that is R31 / the ledger alarm
    url = fresh_database(module_db)
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        assert resume_cmd.main([]) == 0
        d = Desk(url, {"USDT": D(10_000)})
        d.round(when=at(0, 8))
        for i, qty in enumerate(transfers):
            if resume_at == i:
                assert resume_cmd.main([]) == 0
                d.round(when=at(0, 9))
            d.ex.events.append(Transfer(f"t{i}", "USDT", D(qty)))
            d.round(when=at(0, 9, i + 1))
        if resume_at is not None and resume_at >= len(transfers):
            assert resume_cmd.main([]) == 0
            d.round(when=at(0, 9, 30))
        pnl(d, -loss)
        [r] = d.round(B_BUY, when=at(0, 12))
        adjusted = prefix[-1]
        stops = loss * 100 >= 3 * adjusted
        note(f"adjusted {adjusted}, loss {loss}, total {total(d)} -> {r}")
        assert total(d) == adjusted - loss
        assert (r.sent, r.reason if not r.sent else "", record(d)[1]) == \
            ((False, LIMIT_HIT, True) if stops else (True, "", False))
        d.close()
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old
        drop_database(module_db, url)
