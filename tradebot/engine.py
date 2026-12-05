from .account import Account
from .exchange import ExchangeClient
from .risk import RiskGate
from .strategy import moving_average_cross


def run_once(account: Account, gate: RiskGate, client: ExchangeClient) -> list[str]:
    """Strategy -> risk gate -> exchange. Orders never skip the gate."""
    ids = []
    for order in moving_average_cross(account):
        decision = gate.check(order, account)
        if decision.approved:
            ids.append(client.send_order(order))
    gate.update(account)  # a stop triggers even on a round with nothing to buy
    return ids
