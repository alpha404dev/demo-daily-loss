"""Binance market data connection (rules/market-data.md). Public data only: no key, no orders.

Two threads: one keeps the WebSocket open and reconnects (K9); one downloads whatever bars are missing (K10, K11).
Neither ever declares the data good: that is computed from the data itself (tradebot/market.py).
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from websockets.sync.client import connect as ws_connect

from .market import BAR, MarketData

HOSTS = {  # network -> (WebSocket, REST)
    "production": ("wss://data-stream.binance.vision", "https://data-api.binance.vision"),
    "testnet": ("wss://stream.testnet.binance.vision", "https://testnet.binance.vision"),
}
MAX_DELAY = 60.0
DOWNLOAD_SECONDS = 15.0  # for one whole download, however slowly it drips
SILENCE = 60.0  # this long without a new trade: treat the line as dead and reconnect


def retry_delay(failures: int) -> float:
    """Seconds to wait after this many failures in a row (K9)."""
    return min(MAX_DELAY, 2.0 ** min(failures - 1, 10))


def _time(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def download_bars(rest: str, symbol: str, start: datetime, now: datetime) -> list[tuple]:
    query = urllib.parse.urlencode({"symbol": symbol, "interval": "1m", "limit": 1000, "startTime": int(start.timestamp() * 1000)})
    with urllib.request.urlopen(f"{rest}/api/v3/klines?{query}", timeout=5) as answer:
        body, deadline = b"", time.monotonic() + DOWNLOAD_SECONDS
        while part := answer.read1(65536):
            body += part
            if time.monotonic() > deadline:
                raise TimeoutError("download too slow")
        rows = json.loads(body)
    bars = [(_time(r[0]), *r[1:5]) for r in rows]
    return [b for b in bars if b[0] + BAR + timedelta(seconds=1) <= now]  # never a bar that is still forming


class Feed:
    def __init__(self, market: MarketData, ws_host: str | None = None, rest_host: str | None = None,
                 out: Callable[[str], object] = print, delay: Callable[[int], float] = retry_delay,
                 silence_seconds: float = SILENCE) -> None:
        ws, rest = HOSTS[market.network]
        self.market, self._out, self.delay, self.silence_seconds = market, out, delay, silence_seconds
        self.ws_host, self.rest_host = ws_host or ws, rest_host or rest
        self.failures = 0
        self._stop = threading.Event()
        self._fill_failures = 0
        self._fill_now = threading.Event()  # set when the line comes back: do not sit out a long wait
        self._threads = [threading.Thread(target=t, daemon=True) for t in (self._listen, self._fill)]

    def out(self, line: str) -> None:
        try:
            self._out(line)
        except Exception:  # noqa: BLE001 - a broken screen or log must not stop the connection
            pass

    def start(self) -> None:
        self.out(f"行情：{self.market.network}，價格超過 {self.market.max_age.total_seconds():g} 秒就不准買")  # K14
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        self._fill_now.set()
        for t in self._threads:
            t.join(10)

    # ---- the line

    def _listen(self) -> None:
        name = self.market.symbol.lower()
        while not self._stop.is_set():
            try:
                with ws_connect(f"{self.ws_host}/stream?streams={name}@trade/{name}@kline_1m", open_timeout=10, close_timeout=1) as ws:
                    self.out("行情：已連線")
                    self._fill_failures = 0
                    self._fill_now.set()
                    self._read(ws)
            except Exception as e:  # noqa: BLE001 - whatever went wrong, the answer is the same: try again
                if self._stop.is_set():
                    return
                self.failures += 1
                wait = self.delay(self.failures)
                self.out(f"行情：斷線（{type(e).__name__}），{wait:g} 秒後重連")
                self._stop.wait(wait)

    def _read(self, ws) -> None:
        last_trade = time.monotonic()
        while not self._stop.is_set():
            if time.monotonic() - last_trade > self.silence_seconds:
                raise TimeoutError("no trades")
            try:
                message = ws.recv(timeout=0.5)
            except TimeoutError:
                continue
            if self._handle(message):
                last_trade = time.monotonic()
                self.failures = 0

    def _handle(self, message) -> bool:
        """True when it brought a newer trade. A message that makes no sense is skipped, never trusted."""
        try:
            data = json.loads(message)["data"]
            if data["e"] == "trade":
                return self.market.on_trade(data["p"], _time(data["T"]))
            if data["e"] == "kline" and data["k"]["x"]:
                k = data["k"]
                self.market.on_bar((_time(k["t"]), k["o"], k["h"], k["l"], k["c"]))
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            pass
        return False

    # ---- missing bars

    def _fill(self) -> None:
        while not self._stop.is_set():
            self._fill_now.wait(1 if not self._fill_failures else self.delay(self._fill_failures))
            self._fill_now.clear()
            now = datetime.now(timezone.utc)
            start = self.market.missing_from(now)
            if self._stop.is_set() or start is None:
                self._fill_failures = 0
                continue
            try:
                self.market.add_bars(download_bars(self.rest_host, self.market.symbol, start, now), start=start)
                filled = self.market.missing_from(now) != start
            except Exception:  # noqa: BLE001 - still missing, still blocked; try again, less and less often
                filled = False
            self._fill_failures = 0 if filled else self._fill_failures + 1
            if self._fill_failures == 5:
                self.out(f"行情：{start:%m-%d %H:%M}（UTC）的 K 棒一直補不到，先不准買")
