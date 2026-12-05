"""The daily-loss record: today's baseline and whether trading is stopped.

It lives in a small JSON file so a restart cannot forget a stop (rules/daily-loss.md R14, R15).
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Protocol


class StateUnreadable(Exception):
    """The record is missing, empty or damaged (R19)."""


class StateWriteFailed(Exception):
    """The record could not be written."""


@dataclass(frozen=True)
class DailyState:
    day: date | None  # UTC trading day the baseline belongs to; None = not started yet
    baseline: Decimal | None  # total value at the start of `day`; None = take the next full reading
    stopped: bool


class StateStore(Protocol):
    def load(self) -> DailyState: ...
    def save(self, state: DailyState) -> None: ...


class JsonFileStateStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> DailyState:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            day = None if raw["day"] is None else date.fromisoformat(raw["day"])
            baseline = None if raw["baseline"] is None else Decimal(raw["baseline"])
            stopped = raw["stopped"]
            if type(stopped) is not bool:
                raise ValueError("stopped must be true or false")
            if baseline is not None and not baseline.is_finite():
                raise ValueError("baseline must be a finite number")
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as e:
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
