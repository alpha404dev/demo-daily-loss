"""The daily-loss record: today's baseline and whether trading is stopped.

Since EP03 it lives in PostgreSQL (table risk_state), so a restart cannot forget a stop
(rules/daily-loss.md R14, R15; rules/trader-memory.md M2). Every change adds a risk event.
The old JSON file is only read once, by the import command (M4).
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import psycopg

from . import db


class StateUnreadable(Exception):
    """The record is missing, damaged or cannot be locked (R19)."""


class StateWriteFailed(Exception):
    """The record could not be written."""


@dataclass(frozen=True)
class DailyState:
    day: date | None  # UTC trading day the baseline belongs to; None = take the next full reading
    baseline: Decimal | None  # total value at the start of `day`
    stopped: bool
    mark: int | None = None  # last ledger row already reflected in `baseline` (R30); None = not known yet


class StateStore(Protocol):
    def locked(self) -> AbstractContextManager[None]: ...
    def load(self) -> DailyState: ...
    def save(self, state: DailyState, applied_controls: tuple[int, ...] = ()) -> None: ...
    def pending_resumes(self) -> tuple[int, ...]: ...
    def ledger_mark(self) -> int: ...
    def transfers_since(self, mark: int) -> Decimal | None: ...


def check_state(day: object, baseline: object, stopped: object, mark: object = None) -> DailyState:
    """Anything odd about a record means it cannot be trusted (R19)."""
    if (day is None) != (baseline is None):
        raise ValueError("day and baseline must both be set or both be empty")
    if day is not None and not isinstance(day, date):
        raise ValueError("day must be a date")
    if baseline is not None:
        if not isinstance(baseline, Decimal) or not baseline.is_finite() or baseline < 0:
            raise ValueError("baseline must be a finite number, not negative")
    if type(stopped) is not bool:
        raise ValueError("stopped must be true or false")
    if mark is not None and (type(mark) is not int or mark < 0):
        raise ValueError("ledger mark must be a whole number, not negative")
    return DailyState(day=day, baseline=baseline, stopped=stopped, mark=mark)


class PgStateStore:
    """The record in PostgreSQL. `conn` is the trading program's own connection."""

    def __init__(self, conn: psycopg.Connection | None) -> None:
        self.conn = conn

    def _conn(self) -> psycopg.Connection:
        if self.conn is None or self.conn.closed:
            raise db.DatabaseUnavailable("no database connection")
        return self.conn

    @contextmanager
    def locked(self) -> Iterator[None]:
        """One read-then-write of the record at a time (also between programs on the same database)."""
        try:
            conn = self._conn()
            tx = conn.transaction()
            tx.__enter__()
            conn.execute("SELECT pg_advisory_xact_lock(%s)", [db.RISK_LOCK])
        except (psycopg.Error, db.DatabaseUnavailable) as e:
            raise StateUnreadable(f"cannot lock the record: {e!r}") from e
        try:
            yield
        except BaseException as e:
            try:
                tx.__exit__(type(e), e, e.__traceback__)
            except psycopg.Error:
                pass
            raise
        try:
            tx.__exit__(None, None, None)
        except psycopg.Error as e:
            raise StateWriteFailed(f"commit failed: {e!r}") from e

    def load(self) -> DailyState:
        try:
            rows = self._conn().execute(
                "SELECT day, baseline, stopped, ledger_mark FROM risk_state WHERE id = 1").fetchall()
            if not rows:
                raise ValueError("no record yet")
            return check_state(*rows[0])
        except Exception as e:
            raise StateUnreadable(f"risk_state: {e!r}") from e

    def pending_resumes(self) -> tuple[int, ...]:
        """Resume instructions a person issued that the program has not applied yet (M6)."""
        try:
            rows = self._conn().execute(
                "SELECT c.id FROM controls c WHERE c.kind = 'resume' "
                "AND NOT EXISTS (SELECT 1 FROM risk_events e WHERE e.control_id = c.id) ORDER BY c.id"
            ).fetchall()
        except Exception as e:
            raise StateUnreadable(f"controls: {e!r}") from e
        return tuple(r[0] for r in rows)

    def ledger_mark(self) -> int:
        """The newest ledger row now: everything up to here is in the value just read."""
        try:
            return int(self._conn().execute("SELECT coalesce(max(id), 0) FROM ledger").fetchone()[0])
        except Exception as e:
            raise StateUnreadable(f"ledger: {e!r}") from e

    def transfers_since(self, mark: int) -> Decimal | None:
        """Net USDT value of deposits (+) and withdrawals (-) written to the ledger after row `mark`, each at the
        price when it was recorded. None if one of them had no price."""
        try:
            [(total, unpriced)] = self._conn().execute(
                "SELECT coalesce(sum(value_usdt), 0), bool_or(value_usdt IS NULL) FROM ledger "
                "WHERE kind IN ('deposit', 'withdrawal') AND id > %s", [mark]).fetchall()
        except Exception as e:
            raise StateUnreadable(f"ledger: {e!r}") from e
        return None if unpriced else total

    def save(self, state: DailyState, applied_controls: tuple[int, ...] = ()) -> None:
        """Write the record and its risk events together: all of it or none of it."""
        try:
            conn = self._conn()
            with conn.transaction():
                old = conn.execute("SELECT day, baseline, stopped FROM risk_state WHERE id = 1").fetchall()
                for control_id in applied_controls:
                    conn.execute("INSERT INTO risk_events (kind, detail, control_id) VALUES ('恢復', '人手恢復', %s)",
                                 [control_id])
                conn.execute(
                    "INSERT INTO risk_state (id, day, baseline, stopped, ledger_mark) VALUES (1, %s, %s, %s, %s) "
                    "ON CONFLICT (id) DO UPDATE SET day = EXCLUDED.day, baseline = EXCLUDED.baseline, "
                    "stopped = EXCLUDED.stopped, ledger_mark = EXCLUDED.ledger_mark, updated_at = now()",
                    [state.day, state.baseline, state.stopped, state.mark],
                )
                was_stopped = bool(old and old[0][2] is True)
                kind = "停止" if state.stopped and not was_stopped else ("新基準" if state.day is not None else "重新起算")
                conn.execute("INSERT INTO risk_events (kind, day, baseline, stopped) VALUES (%s, %s, %s, %s)",
                             [kind, state.day, state.baseline, state.stopped])
        except (psycopg.Error, db.DatabaseUnavailable) as e:
            raise StateWriteFailed(f"risk_state: {e!r}") from e


class JsonFileStateStore:
    """The pre-EP03 record file. Read once by `python -m tradebot.import_json`; never written."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> DailyState:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            day_text, baseline_text, stopped = raw["day"], raw["baseline"], raw["stopped"]
            if day_text is not None and not (isinstance(day_text, str) and isinstance(baseline_text, str)):
                raise ValueError("day and baseline must be text")
            day = None if day_text is None else date.fromisoformat(day_text)
            baseline = None if baseline_text is None else Decimal(baseline_text)
            return check_state(day, baseline, stopped)
        except Exception as e:
            raise StateUnreadable(f"{self.path}: {e!r}") from e
