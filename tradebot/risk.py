from .account import Account
from .orders import Decision, Order


class RiskGate:
    """Every order must pass through here before it reaches the exchange."""

    def check(self, order: Order, account: Account) -> Decision:
        return Decision(approved=True)
