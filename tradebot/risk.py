from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal, Inexact, getcontext, localcontext

from .account import Account
from .market import UNKNOWN
from .orders import Decision, Order, Side
from .state import DailyState, StateStore, StateUnreadable, StateWriteFailed

DAILY_LOSS_LIMIT = Decimal("0.03")  # rules/daily-loss.md: stop at a 3.00% loss, inclusive

# Reasons shown to the user, worded as in rules/daily-loss.md
LIMIT_HIT = "當日虧損達 3%"
STOPPED = "已停止，等待人工恢復"
NO_DATA = "資料不足"
NO_RECORD = "記錄讀不到"
WRITE_FAILED = "記錄寫不進去"
INTERNAL_ERROR = "風控內部錯誤"


class RiskGate:
    """Every order must pass through here before it reaches the exchange.

    Daily loss limit (rules/daily-loss.md): once today's total value is 3% or more below the
    value at the start of the UTC day, buys are blocked until a person runs the resume command.
    Sells are never blocked by this rule.
    """

    def __init__(self, store: StateStore, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._store = store
        self._monotonic = monotonic
        self._unsaved_stop = False  # a stop this process could not write to the record yet

    def check(self, order: Order, account: Account) -> Decision:
        blocked_because = self._evaluate(account)
        if order.side is Side.SELL or blocked_because is None:
            if order.side is Side.BUY and self.market_problem(order.symbol, account) is not None:
                return Decision(approved=False, reason=NO_DATA)  # rules/market-data.md: also with nothing held (K4)
            return Decision(approved=True)
        return Decision(approved=False, reason=blocked_because)

    def market_problem(self, symbol: str, account: Account) -> str | None:
        """Why the market data is not good enough to buy this symbol, in words, or None."""
        if account.market is None:
            return UNKNOWN
        try:
            return account.market.problem(symbol, account.now, self._monotonic)
        except Exception:  # e.g. a time without a zone: not knowing is a reason not to buy, never a crash
            return UNKNOWN

    def usable_prices(self, account: Account) -> dict:
        """Only the prices that are fresh enough to value something with."""
        return {s: p for s, p in account.prices.items() if self._price_usable(s, account)}

    def _price_usable(self, symbol: str, account: Account) -> bool:
        try:
            return account.market is not None and account.market.price_problem(symbol, account.now, self._monotonic) is None
        except Exception:
            return False

    def _held_prices_usable(self, account: Account) -> bool:
        """An old price must not decide the daily loss or the day's baseline."""
        return all(self._price_usable(symbol, account) for symbol, qty in account.positions.items() if qty != 0)

    def update(self, account: Account) -> None:
        """Look at the account without an order, so a stop triggers even when nothing is bought."""
        self._evaluate(account)

    def _evaluate(self, account: Account) -> str | None:
        try:
            with self._store.locked():
                self._saved = False
                result = self._evaluate_unguarded(account)
            if self._saved:
                self._unsaved_stop = False  # committed: the record itself now carries any stop
            return result
        except StateWriteFailed:  # the commit itself failed (e.g. the connection dropped): keep the stop in memory
            return STOPPED if self._unsaved_stop else WRITE_FAILED
        except StateUnreadable:  # cannot even lock the record: look without changing anything
            try:
                return STOPPED if self._store.load().stopped or self._unsaved_stop else NO_RECORD
            except Exception:
                return NO_RECORD
        except Exception:  # a bug here must never turn into an approved buy
            return INTERNAL_ERROR

    def _evaluate_unguarded(self, account: Account) -> str | None:
        """Bring the record up to date. Return why buys are blocked right now, or None."""
        try:
            resumes = self._store.pending_resumes()
        except StateUnreadable:
            resumes = ()
        if resumes:
            # a person's resume (rules/trader-memory.md M6): restart the count from the next full reading,
            # also out of a missing, damaged or stuck record (R10, R19, R22)
            state = DailyState(day=None, baseline=None, stopped=False)
            self._unsaved_stop = False
        else:
            try:
                state = self._store.load()
            except StateUnreadable:
                return NO_RECORD

        was_stopped = state.stopped or self._unsaved_stop
        day = _trading_day(account.now)
        value = _total_value(account) if self._held_prices_usable(account) else None
        new = replace(state, stopped=was_stopped)
        data_ok = day is not None and value is not None

        if data_ok and (new.day is None or day > new.day):
            # first full reading of a new day (R11, R24) or after a resume/first use (R22); every deposit and
            # withdrawal up to now is already in this value (R30)
            new = replace(new, day=day, baseline=value, mark=self._store.ledger_mark())
        elif data_ok and day < new.day:
            data_ok = False  # the clock went backwards: treat as bad data
        if data_ok and new.mark is None:
            # a baseline without its ledger position (a record from before EP03 part 3-3): which deposits and
            # withdrawals it already contains is unknown, so do not guess; data is missing until the next
            # baseline (a new day or a resume) - review finding F3
            data_ok = False

        adjusted = None
        if data_ok:
            adjusted = _adjusted_baseline(new.baseline, self._store.transfers_since(new.mark))
        if adjusted is None or adjusted <= 0:
            data_ok = False  # a loss percentage of nothing cannot be computed (R31)

        newly_stopped = False
        reached = _loss_reaches_limit(adjusted, value) if data_ok else None
        if reached is None:
            data_ok = False  # loss could not be computed exactly (absurd figures)
        if data_ok and not new.stopped and reached:
            new = replace(new, stopped=True)
            newly_stopped = True

        write_failed = False
        if new != state or resumes:
            try:
                self._unsaved_stop = new.stopped  # until the transaction commits
                self._store.save(new, applied_controls=resumes)
                self._saved = True
            except StateWriteFailed:
                self._unsaved_stop = new.stopped
                write_failed = True

        if was_stopped:
            return STOPPED
        if write_failed:
            return WRITE_FAILED
        if newly_stopped:
            return LIMIT_HIT
        if not data_ok:
            return NO_DATA
        return None


def _trading_day(now: datetime | None) -> date | None:
    """The UTC calendar day (Binance's day: 08:00 Taiwan to 08:00 Taiwan). None if unknown."""
    try:
        if not isinstance(now, datetime) or now.utcoffset() is None:
            return None
        return now.astimezone(timezone.utc).date()
    except (OverflowError, ValueError):  # a clock at the very edge of the calendar is bad data
        return None


def _exact_context():
    """Decimal arithmetic that refuses to round: anything it cannot do exactly raises instead."""
    ctx = getcontext().copy()
    ctx.prec = 10_000
    ctx.traps[Inexact] = True
    return localcontext(ctx)


def _loss_reaches_limit(baseline: Decimal, value: Decimal) -> bool | None:
    try:
        with _exact_context():
            return baseline - value >= DAILY_LOSS_LIMIT * baseline
    except ArithmeticError:
        return None


def _adjusted_baseline(baseline: Decimal, transfers: Decimal | None) -> Decimal | None:
    """Today's baseline plus deposits minus withdrawals written after it (R26-R32), each valued when it was
    recorded. None if one of them had no price then."""
    if transfers is None:
        return None
    try:
        with _exact_context():
            return _exact(baseline) + _exact(transfers)
    except (TypeError, ValueError, ArithmeticError):
        return None


def _total_value(account: Account) -> Decimal | None:
    """Cash plus every holding at its current price, exactly. None if any needed figure is missing or wrong."""
    try:
        with _exact_context():
            total = _exact(account.cash)
            if total < 0:
                return None
            for symbol, qty in account.positions.items():
                q = _exact(qty)
                if q == 0:
                    continue
                price = account.prices.get(symbol)
                if q < 0 or price is None:
                    return None
                p = _exact(price)
                if p <= 0:
                    return None
                total += q * p
            return total
    except (TypeError, ValueError, ArithmeticError):
        return None


def _exact(x: object) -> Decimal:
    """The number as written (0.1 stays 0.1), so 3.00% is exactly 3.00%."""
    if isinstance(x, bool) or not isinstance(x, (int, float, Decimal)):
        raise TypeError(f"not a number: {x!r}")
    d = Decimal(repr(x)) if isinstance(x, float) else Decimal(x)
    if not d.is_finite():
        raise ValueError(f"not a finite number: {x!r}")
    return d
