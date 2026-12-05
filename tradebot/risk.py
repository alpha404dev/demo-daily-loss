from .account import Account
from .orders import Decision, Order


class RiskGate:
    """Every order must pass through here before it reaches the exchange."""

    def __init__(self, store=None) -> None:  # stub: daily-loss rule not written yet
        self._store = store

    def update(self, account: Account) -> None:
        pass

    def check(self, order: Order, account: Account) -> Decision:
        return Decision(approved=True)
