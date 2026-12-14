from .orders import Order


class ExchangeClient:
    """Talks to the exchange. Only the order flow (engine) may use this."""

    def send_order(self, order: Order, client_order_id: str) -> str:
        """Send one order carrying our own order number. Returns the exchange's order id."""
        raise NotImplementedError("connect to Binance testnet later")
