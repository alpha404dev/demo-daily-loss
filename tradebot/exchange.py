from .orders import Order


class ExchangeClient:
    """Talks to the exchange. Only the order flow (engine) may use this."""

    def send_order(self, order: Order, client_order_id: str) -> str:
        """Send one order carrying our own order number. Returns the exchange's order id."""
        raise NotImplementedError("connect to Binance testnet later")

    def balances(self) -> dict:
        """Asset -> quantity held at the exchange (read once, for the opening balance)."""
        raise NotImplementedError("connect to Binance testnet later")

    def take_events(self) -> list:
        """Fills (tradebot.ledger.Fill) and deposits/withdrawals (tradebot.ledger.Transfer) reported since
        the last call."""
        raise NotImplementedError("connect to Binance testnet later")
