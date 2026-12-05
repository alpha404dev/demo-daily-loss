from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Account:
    """Spot account snapshot, values in USDT."""

    cash: float
    positions: dict[str, float] = field(default_factory=dict)  # symbol -> quantity held
    prices: dict[str, float] = field(default_factory=dict)  # symbol -> last price
    now: datetime | None = None

    def total_value(self) -> float:
        return self.cash + sum(q * self.prices[s] for s, q in self.positions.items())
