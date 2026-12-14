"""The 'Always / never' section of rules/trader-memory.md as randomized tests.

Random sessions mix rounds with buys and sells, prices drifting around the 3% line, exchange timeouts,
errors and crashes mid-send, lost database connections, clean restarts, kills, resumes and a full disk
for orders. Checked after every step:

- inv 1: no order reaches the exchange unless the database already holds it as NEW;
- inv 2: no order number reaches the exchange twice (pending orders are never resent);
- inv 3: a restart never clears a stop, and within the same trading day never changes the baseline.

(Two trading programs at once is drilled with real processes in tests/test_drill_processes.py.)
Run the full budget with: HYPOTHESIS_PROFILE=thorough uv run pytest tests/test_trader_memory_invariants.py
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest
from hypothesis import event as hevent
from hypothesis import given, note, seed
from hypothesis import strategies as st

from tradebot import db
from tradebot import resume as resume_cmd
from tradebot.engine import Trader
from tradebot.orders import Order, Side

from conftest import drop_database, fresh_database
from fakes import Crash, FakeExchange, Plan, at, cash
from test_daily_loss_invariants import empty_database

SEED = 20261214

orders_st = st.lists(st.sampled_from([Side.BUY, Side.SELL]), max_size=2)
round_st = st.tuples(st.just("round"), st.integers(1, 240), st.integers(-250, 60), orders_st)  # drifts down: stops happen often
other_st = st.sampled_from([("restart",), ("kill",), ("cut",), ("resume",), ("timeout",), ("error",), ("crash",),
                            ("disk_full",), ("disk_ok",)])
step_st = st.integers(0, 3).flatmap(lambda r: other_st if r == 0 else round_st)
sessions = st.lists(step_st, min_size=5, max_size=60)


@pytest.fixture(scope="module")
def session_db(pg_admin_url):
    url = fresh_database(pg_admin_url)
    yield url
    drop_database(pg_admin_url, url)


class Session:
    def __init__(self, url):
        self.url = url
        self.ex = FakeExchange()
        self.plan = Plan()
        self.check = db.connect(url)  # the test's own eyes on the database
        self.violations: list[str] = []
        self.ex.on_send = self._at_send
        self.trader = None
        self.new_trader()

    def _at_send(self, order, coid):
        rows = self.check.execute("SELECT status FROM orders WHERE client_order_id = %s", [coid]).fetchall()
        if rows != [("NEW",)]:
            self.violations.append(f"inv 1: {coid} reached the exchange while the database had {rows}")

    def new_trader(self):
        self.trader = Trader(self.ex, strategy=self.plan, database_url=self.url, out=lambda _l: None)
        assert self.trader.start(wait=False)

    def record(self):
        rows = self.check.execute("SELECT day, baseline, stopped FROM risk_state").fetchall()
        return rows[0] if rows else None

    def resume_waiting(self) -> bool:
        return bool(self.check.execute(
            "SELECT 1 FROM controls c WHERE kind = 'resume' "
            "AND NOT EXISTS (SELECT 1 FROM risk_events e WHERE e.control_id = c.id)").fetchall())

    def close(self):
        self.trader.close()
        self.check.close()


@seed(SEED)
@given(steps=sessions)
def test_inv_trader_memory_always_never(session_db, steps):
    with empty_database(session_db):
        assert resume_cmd.main([]) == 0
        s = Session(session_db)
        try:
            run(s, steps)
        finally:
            s.close()


def run(s: Session, steps):
    now, value = at(0, 6), 10_000
    resumed_since_restart = False
    before_restart = None  # (record, trading day) just before the last restart
    for step in steps:
        kind = step[0]
        note(f"{step}")
        if kind in ("restart", "kill"):
            before_restart = (s.record(), now.astimezone(timezone.utc).date())
            # a resume still waiting in the controls table survives the restart and is applied at the next
            # check (M6): the change then comes from the person, not from the restart
            resumed_since_restart = s.resume_waiting()
            (s.trader.close if kind == "restart" else s.trader.abandon)()
            s.new_trader()
            hevent(f"{kind}" + (" while stopped" if before_restart[0] and before_restart[0][2] else ""))
            continue
        if kind == "cut":
            s.check.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() "
                            "AND pid <> pg_backend_pid() AND application_name = ''")
            hevent("connection cut")
            continue
        if kind == "resume":
            resume_cmd.main([])
            resumed_since_restart = True
            continue
        if kind in ("timeout", "error", "crash"):
            s.ex.behaviour[s.ex.calls + 1] = kind
            continue
        if kind == "disk_full":
            s.check.execute("""CREATE OR REPLACE FUNCTION full_disk() RETURNS trigger LANGUAGE plpgsql AS $$
                               BEGIN RAISE EXCEPTION 'No space left on device'; END $$;
                               CREATE OR REPLACE TRIGGER full_disk BEFORE INSERT ON orders
                               FOR EACH ROW EXECUTE FUNCTION full_disk();""")
            continue
        if kind == "disk_ok":
            s.check.execute("DROP TRIGGER IF EXISTS full_disk ON orders")
            continue
        _, minutes, bp, sides = step
        now += timedelta(minutes=minutes)
        value = max(1, round(value * (10_000 + bp) / 10_000))
        s.plan.orders = [Order("BTCUSDT", side, 0.01) for side in sides]
        try:
            results = s.trader.run_once(cash(value, now))
        except Crash:
            hevent("killed mid-send")
            before_restart = (s.record(), now.astimezone(timezone.utc).date())
            resumed_since_restart = s.resume_waiting()
            s.trader.abandon()
            s.new_trader()
            continue
        if any(r.status == "UNKNOWN" for r in results):
            hevent("order became 待查")
        after = s.record()
        if before_restart is not None and not resumed_since_restart:
            old, old_day = before_restart
            if old and old[2] and not (after and after[2]):
                s.violations.append(f"inv 3: stop cleared after a restart: {old} -> {after}")
            if old and after and old[0] is not None and old_day == now.astimezone(timezone.utc).date() == old[0] \
                    and after[1] != old[1]:
                s.violations.append(f"inv 3: same-day baseline changed after a restart: {old} -> {after}")
            if old and old[2]:
                hevent("reached: round after restarting while stopped")
        coids = [c for c, _ in s.ex.received]
        if len(coids) != len(set(coids)):
            s.violations.append(f"inv 2: an order number reached the exchange twice: {coids}")
        assert not s.violations, s.violations
