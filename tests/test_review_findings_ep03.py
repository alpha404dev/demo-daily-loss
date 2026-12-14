"""Failing cases found by the EP03 part 3-1 adversarial review (a fresh agent), one test per kept finding,
named after the rule row it breaks. Written by the reviewer; F2 rewritten after the fix (see its docstring)."""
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
from tradebot.state import PgStateStore

from fakes import BUY, SELL, FakeExchange, Plan, at, cash, order_statuses, query, risk_row

STOPPED = "已停止，等待人工恢復"


def started(url, ex=None, plan=None, **kw):
    t = Trader(ex or FakeExchange(), strategy=plan or Plan(), database_url=url, **kw)
    assert t.start(wait=False) is True
    return t


def kill_backend(admin_url, conn):
    query(admin_url, "SELECT pg_terminate_backend(%s)", [conn.info.backend_pid])


# ---- F1: a stop is lost when the connection drops after the stop is written but before it is committed
def test_R8_F1_stop_survives_a_connection_lost_before_commit(db_url, pg_admin_url, monkeypatch):
    assert resume_cmd.main([]) == 0
    ex, plan = FakeExchange(), Plan()
    t = started(db_url, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))  # baseline 10,000

    orig = PgStateStore.save
    armed = {"on": True}

    def save(self, state, applied_controls=()):
        orig(self, state, applied_controls)
        if armed["on"] and state.stopped:
            armed["on"] = False
            kill_backend(pg_admin_url, self.conn)  # database connection drops right here, before COMMIT

    monkeypatch.setattr(PgStateStore, "save", save)
    plan.orders = [BUY]
    [r1] = t.run_once(cash(9_700, at(0, 9)))  # 3.00% loss: R3 stop
    print("09:00 at 9,700 ->", r1.sent, r1.reason, "| record:", risk_row(db_url))
    [r2] = t.run_once(cash(9_900, at(0, 9, 5)))  # price recovers (R8): must stay stopped
    print("09:05 at 9,900 ->", r2.sent, r2.reason, "| record:", risk_row(db_url), "| buys at exchange:", len(ex.buys()))
    assert (r2.sent, r2.reason) == (False, STOPPED)
    assert ex.buys() == []


# ---- F2: two trading programs send at the same time (A's in-flight order arrives after B took over)
def test_M9_F2_new_program_waits_while_an_old_order_may_be_in_flight(db_url, pg_admin_url):
    """Reviewer's scenario: A records an order; while A's call to the exchange is in progress A's database
    connection drops; B takes the lock. Rewritten after the fix (the original indexed B's first order, which
    no longer exists during A's send): B sends nothing until the order A may still be sending is older than
    B's takeover wait (open red card 17), and A's order reaches the exchange before any of B's."""
    assert resume_cmd.main([]) == 0
    shared = FakeExchange()
    plan_a, plan_b = Plan(), Plan()
    a = started(db_url, shared, plan_a)
    a.run_once(cash(10_000, at(0, 8)))
    b = Trader(shared, strategy=plan_b, database_url=db_url, lock_retry_seconds=0.1, out=lambda _l: None,
               takeover_wait_seconds=1.0)
    during: list = []

    def on_send(order, coid):
        if shared.calls != 1:
            return
        kill_backend(pg_admin_url, a.conn)  # A's database connection drops; A itself keeps running
        assert b.start(wait=False) is True
        plan_b.orders = [BUY]
        during.extend(b.run_once(cash(10_000, at(0, 9))))

    shared.on_send = on_send
    plan_a.orders = [BUY]
    [ra] = a.run_once(cash(10_000, at(0, 9)))
    assert [(r.sent, r.reason) for r in during] == [(False, "啟動中")]
    assert [c for c, _ in shared.received] == [ra.client_order_id]
    time.sleep(1.1)
    [rb] = b.run_once(cash(10_000, at(0, 9, 1)))
    assert rb.sent is True
    assert [c for c, _ in shared.received] == [ra.client_order_id, rb.client_order_id]


# ---- F3: a resume issued before the import clears the imported stop (M4)
def test_M4_F3_resume_issued_before_the_import_does_not_clear_the_imported_stop(db_url, tmp_path):
    assert resume_cmd.main([]) == 0  # README: "First use and every resume: uv run python -m tradebot.resume"
    print("risk_state after resume command:", risk_row(db_url))
    record = tmp_path / "daily_loss.json"
    record.write_text(json.dumps({"day": "2026-12-14", "baseline": "10000", "stopped": True}), encoding="utf-8")
    assert import_cmd.main([str(record)]) == 0
    print("after import:", risk_row(db_url))
    ex, plan = FakeExchange(), Plan()
    t = started(db_url, ex, plan)
    plan.orders = [BUY]
    [r] = t.run_once(cash(10_000, at(7, 10)))
    print("buy ->", r.sent, repr(r.reason), "| record:", risk_row(db_url))
    assert (r.sent, r.reason) == (False, STOPPED)
    assert risk_row(db_url) == (date(2026, 12, 14), Decimal("10000"), True)


# ---- F4: an exchange that gives no answer for 10 s (and later answers) never makes the order UNKNOWN (M14)
def test_M14_F4_exchange_silent_for_10s_makes_the_order_pending_check(db_url):
    assert resume_cmd.main([]) == 0

    class SilentExchange(FakeExchange):
        def send_order(self, order, coid):
            if self.calls == 0:
                time.sleep(11)  # no answer for 10 s
            return super().send_order(order, coid)

    ex, plan = SilentExchange(), Plan()
    t = started(db_url, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    plan.orders = [BUY]
    t0 = time.monotonic()
    [r] = t.run_once(cash(10_000, at(0, 9)))
    print(f"run_once returned after {time.monotonic() - t0:.1f}s: sent={r.sent} status={r.status}",
          order_statuses(db_url, r.client_order_id))
    assert order_statuses(db_url, r.client_order_id)[:2] == ["NEW", "UNKNOWN"]


# ---- F5: M5's exact message is not printed while a trading program is running
def test_M5_F5_import_with_existing_record_while_trader_runs(db_url, tmp_path, capsys):
    assert resume_cmd.main([]) == 0
    t = started(db_url)
    t.run_once(cash(9_800, at(0, 8)))
    capsys.readouterr()
    record = tmp_path / "daily_loss.json"
    record.write_text(json.dumps({"day": "2026-12-07", "baseline": "10000", "stopped": True}), encoding="utf-8")
    rc = import_cmd.main([str(record)])
    out = capsys.readouterr().out
    print("rc", rc, "out:", out)
    assert "資料庫已有記錄，沒有搬" in out


# ---- F6: an exchange order id that is a number (Binance's orderId is an integer) leaves a sent order at NEW
def test_M11_F6_numeric_exchange_order_id_still_marks_sent(db_url):
    assert resume_cmd.main([]) == 0

    class IntIdExchange(FakeExchange):
        def send_order(self, order, coid):
            super().send_order(order, coid)
            return 8_389_765_501  # Binance returns orderId as a JSON integer

    ex, plan = IntIdExchange(), Plan()
    t = started(db_url, ex, plan)
    t.run_once(cash(10_000, at(0, 8)))
    plan.orders = [BUY]
    [r] = t.run_once(cash(10_000, at(0, 9)))
    print("result:", r.sent, r.status, "| db:", order_statuses(db_url, r.client_order_id), "| exchange got:", len(ex.received))
    assert order_statuses(db_url, r.client_order_id) == ["NEW", "SENT"]
