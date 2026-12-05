from .account import Account
from .orders import Order, Side


def moving_average_cross(account: Account) -> list[Order]:
    """Demo strategy only. Not a profitable strategy."""
    return [Order("BTCUSDT", Side.BUY, 0.01)]
