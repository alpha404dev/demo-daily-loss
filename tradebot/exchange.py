from .orders import Order


class ExchangeClient:
    """Talks to the exchange. Only the order manager may use this."""

    def send_order(self, order: Order) -> str:
        raise NotImplementedError("connect to Binance testnet later")
