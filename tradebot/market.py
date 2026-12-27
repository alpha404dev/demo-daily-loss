"""Market data state: how old is the price, is the price history complete (rules/market-data.md).

No network here (tradebot/feed.py does that) and no order decisions (tradebot/risk.py asks `problem`).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

PRICE_LIMITS = {"production": timedelta(seconds=10), "testnet": timedelta(seconds=30)}  # K2, K3, K14
CLOCK_TOLERANCE = timedelta(seconds=1)  # K15
BAR = timedelta(minutes=1)
BAR_GRACE = timedelta(seconds=10)  # how late a just-closed bar may arrive

NO_PRICE = "還沒收到價格"
CLOCK_WRONG = "主機時鐘不準"
HISTORY_GAP = "走勢有缺口"
UNKNOWN = "不知道價格有多舊"


@dataclass(frozen=True)
class MarketStatus:
    """What was known about the prices at one moment. Travels with the account snapshot to the risk gate."""

    price_times: dict = field(default_factory=dict)  # symbol -> the exchange's time of the last trade
    max_age: timedelta = PRICE_LIMITS["production"]
    history_until: datetime | None = None  # the price history has no gap up to this moment; None: it has one
    taken: float = field(default_factory=time.monotonic)  # so time spent after the snapshot counts too
    received: dict = field(default_factory=dict)  # symbol -> stopwatch when the price arrived (a wrong clock cannot hide it)

    def price_problem(self, symbol: str, now: datetime | None, monotonic: Callable[[], float] = time.monotonic) -> str | None:
        """Why this symbol's price cannot be used right now, or None."""
        made = self.price_times.get(symbol)
        if made is None:
            return NO_PRICE
        if now is None:
            return UNKNOWN
        if now - made < -CLOCK_TOLERANCE:
            return CLOCK_WRONG
        age = now - made + self._since_snapshot(monotonic)
        if symbol in self.received:
            age = max(age, timedelta(seconds=monotonic() - self.received[symbol]))
        if age > self.max_age:
            return f"價格太舊（超過 {self.max_age.total_seconds():g} 秒）"
        return None

    def problem(self, symbol: str, now: datetime | None, monotonic: Callable[[], float] = time.monotonic) -> str | None:
        """Why this symbol must not be bought right now, or None."""
        problem = self.price_problem(symbol, now, monotonic)
        if problem is not None:
            return problem
        if self.history_until is None or now + self._since_snapshot(monotonic) >= self.history_until:
            return HISTORY_GAP
        return None

    def _since_snapshot(self, monotonic: Callable[[], float]) -> timedelta:
        return timedelta(seconds=max(0.0, monotonic() - self.taken))


class MarketData:
    """Last trade and one-minute bars of one symbol. The feed writes, the trading program reads."""

    def __init__(self, network: str, symbol: str = "BTCUSDT", max_age: timedelta | None = None) -> None:
        if network not in PRICE_LIMITS:
            raise ValueError(f"unknown market {network!r}: choose one of {', '.join(PRICE_LIMITS)}")
        self.network, self.symbol = network, symbol
        self.max_age = PRICE_LIMITS[network] if max_age is None else max_age
        self._lock = threading.Lock()
        self._price: Decimal | None = None
        self._price_time: datetime | None = None
        self._received = 0.0
        self._bars: dict[datetime, tuple] = {}
        self._solid_until: datetime | None = None  # last bar before the first gap

    def on_trade(self, price, trade_time: datetime) -> bool:
        """trade_time is the exchange's own time (K6). An older trade never replaces a newer one (K7), unless the
        newer one claims to come from the future and this one does not. True when the price was taken."""
        sane = datetime.now(timezone.utc) + CLOCK_TOLERANCE
        try:
            value = Decimal(str(price))
        except InvalidOperation:
            return False
        if not value.is_finite() or value <= 0:
            return False
        with self._lock:
            if self._price_time is None or trade_time >= self._price_time or trade_time <= sane < self._price_time:
                newer = trade_time != self._price_time
                self._price, self._price_time = value, trade_time
                if newer:  # the same trade sent again is not fresh news
                    self._received = time.monotonic()
                return newer
        return False

    def add_bars(self, bars: Iterable[tuple], start: datetime | None = None) -> None:
        """Downloaded closed one-minute bars: (open time, open, high, low, close). start: the first one asked for.
        Only a download can begin the history; bars from the stream alone never count as complete."""
        with self._lock:
            for bar in bars:
                self._bars.setdefault(bar[0], tuple(bar))
            if self._solid_until is None and self._bars:
                self._solid_until = min(self._bars) if start is None else start - BAR
            self._extend()

    def on_bar(self, bar: tuple) -> None:
        """A bar the stream says is final: it replaces a downloaded one."""
        with self._lock:
            self._bars[bar[0]] = tuple(bar)
            self._extend()

    def _extend(self) -> None:
        while self._solid_until is not None and self._solid_until + BAR in self._bars:
            self._solid_until += BAR

    def missing_from(self, now: datetime) -> datetime | None:
        """Open time of the first missing closed bar, or None. With no bars at all: 60 minutes back."""
        latest_closed = now.replace(second=0, microsecond=0) - BAR
        with self._lock:
            if self._solid_until is None:
                return latest_closed - 59 * BAR
            following = self._solid_until + BAR
            return following if following <= latest_closed else None

    def snapshot(self, now: datetime | None = None):
        """Prices plus how fresh they are, for one round of the trading program."""
        from .account import Account

        now = now or datetime.now(timezone.utc)
        taken = time.monotonic()
        with self._lock:
            price, made, received = self._price, self._price_time, self._received
            # K10: the next bar closes 2 minutes after the last one opened, and may take 10 seconds to arrive
            until = None if self._solid_until is None else self._solid_until + 2 * BAR + BAR_GRACE
        known = price is not None
        return Account(cash=0, prices={self.symbol: price} if known else {}, now=now,
                       market=MarketStatus(price_times={self.symbol: made} if known else {}, max_age=self.max_age,
                                           history_until=until, taken=taken, received={self.symbol: received} if known else {}))
