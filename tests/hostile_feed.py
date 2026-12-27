"""A local stand-in for Binance's market data that misbehaves on command (real sockets, real protocol).
It keeps its own record of what it sent, so a drill can judge the trading program from the outside."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve


class HostileFeed:
    def __init__(self, price: float = 50_000) -> None:
        self.price = price
        self.mode = "normal"  # normal | frozen (line open, no trades) | down (refuses everyone)
        self.replay_old = 0.0  # on the next connection, first send trades this many seconds old
        self.bars_available = True
        self.newest_sent = 0.0  # exchange time of the newest trade ever sent
        self.connections = 0
        self._stop = threading.Event()
        self._ws = serve(self._client, "127.0.0.1", 0)
        feed = self

        class Bars(BaseHTTPRequestHandler):
            def do_GET(self):
                if not feed.bars_available or feed.mode == "down":
                    self.send_error(503)
                    return
                start = int(parse_qs(urlparse(self.path).query)["startTime"][0])
                now, rows = int(time.time() * 1000), []
                while start <= now:
                    rows.append([start, "50000", "50000", "50000", "50000"])
                    start += 60_000
                body = json.dumps(rows).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_a):
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Bars)
        for s in (self._ws, self._http):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.ws_url = f"ws://127.0.0.1:{self._ws.socket.getsockname()[1]}"
        self.rest_url = f"http://127.0.0.1:{self._http.server_port}"

    def _trade(self, ws, made: float, price: float) -> None:
        ws.send(json.dumps({"stream": "btcusdt@trade", "data": {"e": "trade", "E": int(time.time() * 1000), "p": str(price), "T": int(made * 1000)}}))
        self.newest_sent = max(self.newest_sent, made)

    def _client(self, ws) -> None:
        if self.mode == "down":
            return
        self.connections += 1
        try:
            if self.replay_old:
                old, self.replay_old = self.replay_old, 0.0
                self.mode = "frozen"  # only the old ones, until the drill says otherwise
                for i in range(20):
                    self._trade(ws, time.time() - old + i * 0.01, self.price)
            while not self._stop.is_set() and self.mode != "down":
                if self.mode == "normal":
                    self._trade(ws, time.time(), self.price)
                time.sleep(0.05)
        except ConnectionClosed:
            pass

    def close(self) -> None:
        self._stop.set()
        self.mode = "down"
        self._ws.shutdown()
        self._http.shutdown()
