from dataclasses import dataclass
from enum import Enum


class Side(Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class Order:
    symbol: str
    side: Side
    qty: float  # base asset quantity, e.g. BTC


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str = ""
