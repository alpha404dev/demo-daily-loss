"""One test per row of rules/trader-memory.md (M2-M15). Expected values are copied from the table.

M1 is tests/test_daily_loss_rules.py: every R1-R25 row, now run on the PostgreSQL record.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from tradebot import db
from tradebot import import_json as import_cmd
from tradebot import resume as resume_cmd
from tradebot.engine import Trader
from tradebot.orders import Order, Side

from fakes import BUY, SELL, Crash, FakeExchange, Plan, at, cash, order_statuses, query, risk_row

# Reasons, copied from the tables
STOPPED = "已停止，等待人工恢復"
DB_DOWN = "資料庫連不上"
STARTING = "啟動中"
NOT_RECORDED = "訂單記不下來"
WAITING = "另一個交易程式還在跑，等待中"


def trader(url, exchange=None, plan=None, **kw) -> Trader:
    t = Trader(exchange or FakeExchange(), strategy=plan or Plan(), database_url=url, **kw)
    assert t.start(wait=False) is True
    return t


@pytest.fixture
def first_use(db_url):
    """First use, as the README says: the one-line resume command."""
    assert resume_cmd.main([]) == 0
    return db_url


def stopped_at_9700(url):
    """08:00 baseline 10,000; 09:00 at 9,700 the stop triggers (R3)."""
    plan = Plan()
    t = trader(url, plan=plan)
    t.run_once(cash(10_000, at(0, 8)))
    t.run_once(cash(9_700, at(0, 9)))
    assert risk_row(url)[2] is True
    return t, plan


def test_M2_restart_same_day_keeps_record(first_use):
    t, _ = stopped_at_9700(first_use)
    t.close()
    plan = Plan()
    restarted = trader(first_use, plan=plan)
    plan.orders = [BUY]
    [r] = restarted.run_once(cash(10_000, at(0, 10)))
    assert (r.sent, r.reason) == (False, STOPPED)
    assert risk_row(first_use) == (date(2026, 12, 7), Decimal("10000"), True)


def test_M3_restart_across_0800_rolls_the_day(first_use):
    t = trader(first_use)
    t.run_once(cash(10_000, at(0, 8)))
    t.run_once(cash(10_000, at(1, 7, 50)))
    t.close()
    restarted = trader(first_use)
    restarted.run_once(cash(9_900, at(1, 8, 10)))
    assert risk_row(first_use) == (date(2026, 12, 8), Decimal("9900"), False)


def test_M4_old_json_record_moves_into_the_database(db_url, tmp_path):
    record = tmp_path / "daily_loss.json"
    content = json.dumps({"day": "2026-12-14", "baseline": "10000", "stopped": True})
    record.write_text(content, encoding="utf-8")
    assert import_cmd.main([str(record)]) == 0
    assert risk_row(db_url) == (date(2026, 12, 14), Decimal("10000"), True)
    plan = Plan()
    t = trader(db_url, plan=plan)
    plan.orders = [BUY]
    [r] = t.run_once(cash(10_000, at(7, 10)))  # 2026-12-14 10:00 Taiwan
    assert (r.sent, r.reason) == (False, STOPPED)
    assert record.read_text(encoding="utf-8") == content


def test_M5_import_never_overwrites_an_existing_record(first_use, tmp_path, capsys):
    t = trader(first_use)
    t.run_once(cash(9_800, at(0, 8)))
    t.close()
    assert risk_row(first_use) == (date(2026, 12, 7), Decimal("9800"), False)
    record = tmp_path / "daily_loss.json"
    record.write_text(json.dumps({"day": "2026-12-07", "baseline": "10000", "stopped": True}), encoding="utf-8")
    assert import_cmd.main([str(record)]) != 0
    assert "資料庫已有記錄，沒有搬" in capsys.readouterr().out
    assert risk_row(first_use) == (date(2026, 12, 7), Decimal("9800"), False)


def test_M6_resume_goes_through_the_controls_table(first_use):
    t, plan = stopped_at_9700(first_use)
    resumes_before = query(first_use, "SELECT count(*) FROM controls WHERE kind = 'resume'")[0][0]
    assert resume_cmd.main([]) == 0
    assert query(first_use, "SELECT count(*) FROM controls WHERE kind = 'resume'")[0][0] == resumes_before + 1
    plan.orders = [BUY]
    [r] = t.run_once(cash(9_700, at(0, 9, 30)))
    assert r.sent is True
    assert query(first_use, "SELECT count(*) FROM risk_events WHERE kind = '恢復'")[0][0] == resumes_before + 1
    assert risk_row(first_use) == (date(2026, 12, 7), Decimal("9700"), False)


def test_M7_database_down_nothing_is_sent_and_the_lock_is_retaken(first_use, pg_admin_url):
    down = {"now": False}

    def connect(url=None):
        if down["now"]:
            raise db.DatabaseUnavailable("connection refused (database stopped)")
        return db.connect(url)

    ex, plan = FakeExchange(), Plan()
    t = trader(first_use, ex, plan, connect=connect)
    t.run_once(cash(10_000, at(0, 8)))
    down["now"] = True  # the database stops: our connection is cut and nobody can connect
    query(pg_admin_url, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
          [first_use.rsplit("/", 1)[1]])
    plan.orders = [Order("BTCUSDT", Side.SELL, 0.05), Order("BTCUSDT", Side.BUY, 0.01)]
    for minute in range(0, 10, 2):  # ten seconds of rounds; minutes keep the example readable
        results = t.run_once(cash(10_000, at(0, 9, minute)))
        assert [(r.sent, r.reason) for r in results] == [(False, DB_DOWN), (False, DB_DOWN)]
    assert ex.received == []
    down["now"] = False  # the database is back
    results = t.run_once(cash(10_000, at(0, 9, 10)))
    assert [r.sent for r in results] == [True, True]
    held = query(pg_admin_url, "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %s AND granted",
                 [db.TRADER_LOCK])[0][0]
    assert held == 1  # it took the trading-program lock again before sending


def test_M8_a_second_trading_program_waits_and_writes_nothing(first_use):
    ex_a, plan_a = FakeExchange(), Plan()
    a = trader(first_use, ex_a, plan_a)
    a.run_once(cash(10_000, at(0, 8)))
    tables = ["risk_state", "risk_events", "controls", "orders", "order_events"]
    before = {tb: query(first_use, f"SELECT count(*) FROM {tb}")[0][0] for tb in tables}

    lines: list[str] = []
    ex_b, plan_b = FakeExchange(), Plan()
    plan_b.orders = [BUY]
    b = Trader(ex_b, strategy=plan_b, database_url=first_use, lock_retry_seconds=0.1, out=lines.append)
    stop = threading.Event()
    thread = threading.Thread(target=b.start, kwargs={"wait": True, "stop": stop})
    thread.start()
    try:
        time.sleep(0.6)
        assert not b.ready
        assert lines.count(WAITING) >= 2
        [rb] = b.run_once(cash(10_000, at(0, 9)))
        assert rb.sent is False
        assert ex_b.calls == 0
        assert {tb: query(first_use, f"SELECT count(*) FROM {tb}")[0][0] for tb in tables} == before
        plan_a.orders = [BUY]
        [ra] = a.run_once(cash(10_000, at(0, 9)))
        assert ra.sent is True
    finally:
        stop.set()
        thread.join(5)
    assert Trader(FakeExchange(), database_url=first_use).lock_retry_seconds == 5


def test_M9_when_the_old_program_ends_the_waiting_one_takes_over(first_use):
    ex_a, plan_a = FakeExchange(), Plan()
    a = trader(first_use, ex_a, plan_a)
    a.run_once(cash(10_000, at(0, 8)))
    ex_b, plan_b = FakeExchange(), Plan()
    b = Trader(ex_b, strategy=plan_b, database_url=first_use, lock_retry_seconds=0.1, out=lambda _l: None)
    thread = threading.Thread(target=b.start, kwargs={"wait": True})
    thread.start()
    time.sleep(0.3)
    plan_a.orders = [BUY]
    a.run_once(cash(10_000, at(0, 9)))
    a_sent = len(ex_a.received)
    a.close()
    thread.join(5)
    assert b.ready
    plan_b.orders = [BUY]
    [r] = b.run_once(cash(10_000, at(0, 9, 5)))
    assert r.sent is True
    assert len(ex_a.received) == a_sent  # A sent nothing once B was trading


def test_M10_starting_up_nothing_is_sent(first_use):
    ex, plan = FakeExchange(), Plan()
    t = Trader(ex, strategy=plan, database_url=first_use)
    plan.orders = [SELL]
    [r] = t.run_once(cash(10_000, at(0, 8)))
    assert (r.sent, r.reason) == (False, STARTING)
    assert ex.received == []
    assert t.start(wait=False) is True
    [r] = t.run_once(cash(10_000, at(0, 8, 1)))
    assert r.sent is True


def test_M11_every_order_is_recorded_before_it_is_sent(first_use):
    ex, plan = FakeExchange(), Plan()
    seen_at_send = {}
    ex.on_send = lambda order, coid: seen_at_send.update(
        status=query(first_use, "SELECT status, strategy, side, qty FROM orders WHERE client_order_id = %s", [coid]))
    t = trader(first_use, ex, plan)
    plan.orders = [Order("BTCUSDT", Side.BUY, 0.01)]
    [r] = t.run_once(cash(10_000, at(0, 8)))
    assert seen_at_send["status"] == [("NEW", "ma_cross", "buy", Decimal("0.01"))]
    assert ex.received[0][0] == r.client_order_id
    assert query(first_use, "SELECT status FROM orders WHERE client_order_id = %s", [r.client_order_id]) == [("SENT",)]
    assert order_statuses(first_use, r.client_order_id) == ["NEW", "SENT"]


def test_M12_an_order_that_cannot_be_recorded_is_not_sent(first_use):
    ex, plan = FakeExchange(), Plan()
    t = trader(first_use, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    query(first_use, """CREATE FUNCTION fail_write() RETURNS trigger LANGUAGE plpgsql AS $$
                        BEGIN RAISE EXCEPTION 'could not extend file: No space left on device'; END $$;
                        CREATE TRIGGER disk_full BEFORE INSERT ON orders FOR EACH ROW EXECUTE FUNCTION fail_write();""")
    plan.orders = [SELL]
    [r] = t.run_once(cash(10_000, at(0, 9)))
    assert (r.sent, r.reason) == (False, NOT_RECORDED)
    assert ex.received == []


def test_M13_after_a_restart_unfinished_orders_are_pending_check_and_not_resent(first_use):
    ex, plan = FakeExchange(), Plan()
    t = trader(first_use, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    plan.orders = [BUY]
    [p] = t.run_once(cash(10_000, at(0, 9)))  # P: sent, no report yet
    ex.behaviour[2] = "crash"  # Q: recorded, then the program is killed before it leaves
    with pytest.raises(Crash):
        t.run_once(cash(10_000, at(0, 9, 1)))
    t.abandon()  # killed: no clean shutdown, the database connection just drops
    [(q,)] = query(first_use, "SELECT client_order_id FROM orders WHERE client_order_id <> %s", [p.client_order_id])

    restarted = trader(first_use, ex, Plan())
    restarted.run_once(cash(10_000, at(0, 9, 5)))
    rows = dict(query(first_use, "SELECT client_order_id, status FROM orders"))
    assert rows == {p.client_order_id: "UNKNOWN", q: "UNKNOWN"}
    assert order_statuses(first_use, p.client_order_id) == ["NEW", "SENT", "UNKNOWN"]
    assert order_statuses(first_use, q) == ["NEW", "UNKNOWN"]
    notes = query(first_use, "SELECT DISTINCT note FROM order_events WHERE status = 'UNKNOWN'")
    assert notes == [("重開時未完成",)]
    assert [c for c, _ in ex.received] == [p.client_order_id]  # neither P nor Q was sent again


def test_M14_no_answer_when_sending_means_pending_check_never_resent(first_use):
    ex, plan = FakeExchange(), Plan()
    t = trader(first_use, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    ex.behaviour[1] = "timeout"
    plan.orders = [Order("BTCUSDT", Side.BUY, 0.01)]
    [r] = t.run_once(cash(10_000, at(0, 9)))
    assert r.status == "UNKNOWN"
    assert order_statuses(first_use, r.client_order_id) == ["NEW", "UNKNOWN"]
    plan.orders = []
    for m in range(1, 4):
        t.run_once(cash(10_000, at(0, 9, m)))
    assert ex.calls == 1


def test_M15_known_limit_pending_orders_are_not_checked_and_do_not_block(first_use):
    ex, plan = FakeExchange(), Plan()
    t = trader(first_use, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    plan.orders = [BUY]
    [p] = t.run_once(cash(10_000, at(0, 9)))
    t.abandon()
    plan2 = Plan()
    restarted = trader(first_use, ex, plan2)
    restarted.run_once(cash(10_000, at(0, 9, 5)))
    assert query(first_use, "SELECT status FROM orders WHERE client_order_id = %s", [p.client_order_id]) == [("UNKNOWN",)]
    plan2.orders = [BUY]
    [r] = restarted.run_once(cash(10_000, at(0, 9, 10)))
    assert r.sent is True


# ---- open red card 17 (rules/trader-memory.md): taking over while an order may still be in flight
def _takeover_after_a_crash_mid_send(url, **kw):
    ex, plan = FakeExchange(), Plan()
    t = trader(url, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    ex.behaviour[1] = "crash"  # recorded as NEW, the program dies while the order may be on its way
    plan.orders = [BUY]
    with pytest.raises(Crash):
        t.run_once(cash(10_000, at(0, 9)))
    t.abandon()
    lines = []
    plan2 = Plan()
    plan2.orders = [BUY]
    restarted = trader(url, ex, plan2, out=lines.append, **kw)
    return restarted, ex, lines


def test_card17_takeover_waits_while_an_order_may_be_in_flight(first_use):
    restarted, ex, lines = _takeover_after_a_crash_mid_send(first_use)
    assert restarted.takeover_wait_seconds == 10
    [r] = restarted.run_once(cash(10_000, at(0, 9, 1)))
    assert (r.sent, r.reason) == (False, "啟動中")
    assert any(line.startswith("上一個交易程式可能還有單在路上，等") for line in lines), lines
    assert ex.received == []
    restarted.close()
    fast, ex2, _ = _takeover_after_a_crash_mid_send(fresh_url(first_use), takeover_wait_seconds=0.3)
    [r1] = fast.run_once(cash(10_000, at(0, 9, 1)))
    time.sleep(0.35)
    [r2] = fast.run_once(cash(10_000, at(0, 9, 2)))
    assert (r1.reason, r2.sent) == ("啟動中", True)


@pytest.mark.xfail(strict=True, reason="open red card 17, option b (not chosen): take over and send at once")
def test_card17_option_b_takeover_sends_at_once(first_use):
    restarted, ex, _ = _takeover_after_a_crash_mid_send(first_use)
    [r] = restarted.run_once(cash(10_000, at(0, 9, 1)))
    assert r.sent is True


def fresh_url(url):
    """Same server, an empty database (the card's second half needs a clean start)."""
    from conftest import fresh_database
    admin = url.rsplit("/", 1)[0] + "/postgres"
    new = fresh_database(admin)
    import os
    os.environ["DATABASE_URL"] = new
    assert resume_cmd.main([]) == 0
    return new
