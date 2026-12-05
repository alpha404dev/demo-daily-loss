"""The daily-loss record: today's baseline and whether trading is stopped.

It lives in a small JSON file so a restart cannot forget a stop (rules/daily-loss.md R14, R15).
A lock file next to it lets only one program read-then-write it at a time.
"""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Protocol


class StateUnreadable(Exception):
    """The record is missing, empty, damaged or cannot be locked (R19)."""


class StateWriteFailed(Exception):
    """The record could not be written."""


@dataclass(frozen=True)
class DailyState:
    day: date | None  # UTC trading day the baseline belongs to; None = take the next full reading
    baseline: Decimal | None  # total value at the start of `day`
    stopped: bool


class StateStore(Protocol):
    def locked(self) -> AbstractContextManager[None]: ...
    def load(self) -> DailyState: ...
    def save(self, state: DailyState) -> None: ...


class JsonFileStateStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Only one reader-then-writer at a time, across processes (the bot and the resume command)."""
        try:
            fd = os.open(f"{self.path}.lock", os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as e:
            raise StateUnreadable(f"{self.path}.lock: {e!r}") from e
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # closing releases the lock

    def load(self) -> DailyState:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            day_text, baseline_text, stopped = raw["day"], raw["baseline"], raw["stopped"]
            if (day_text is None) != (baseline_text is None):
                raise ValueError("day and baseline must both be set or both be empty")
            if day_text is not None and not (isinstance(day_text, str) and isinstance(baseline_text, str)):
                raise ValueError("day and baseline must be text")
            day = None if day_text is None else date.fromisoformat(day_text)
            baseline = None if baseline_text is None else Decimal(baseline_text)
            if type(stopped) is not bool:
                raise ValueError("stopped must be true or false")
            if baseline is not None and (not baseline.is_finite() or baseline < 0):
                raise ValueError("baseline must be a finite number, not negative")
        except Exception as e:  # anything odd about the record means it cannot be trusted (R19)
            raise StateUnreadable(f"{self.path}: {e!r}") from e
        return DailyState(day=day, baseline=baseline, stopped=stopped)

    def save(self, state: DailyState) -> None:
        payload = json.dumps(
            {
                "day": None if state.day is None else state.day.isoformat(),
                "baseline": None if state.baseline is None else str(state.baseline),
                "stopped": state.stopped,
            }
        )
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)  # all or nothing: a crash never leaves half a record
        except OSError as e:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise StateWriteFailed(f"{self.path}: {e!r}") from e
