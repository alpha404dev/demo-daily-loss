from dataclasses import dataclass, field
from datetime import datetime

from .market import MarketStatus


@dataclass
class Account:
    """Spot account snapshot, values in USDT."""

    cash: float
    positions: dict[str, float] = field(default_factory=dict)  # symbol -> quantity held
    prices: dict[str, float] = field(default_factory=dict)  # symbol -> last price
    now: datetime | None = None
    market: MarketStatus | None = None  # how fresh the prices are; unknown means buys are blocked

    def total_value(self) -> float:
        return self.cash + sum(q * self.prices[s] for s, q in self.positions.items())
