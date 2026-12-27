"""EP04 demo: real Binance testnet prices, simulated orders (never sent to Binance), one deliberate cut of the line.

    uv run python tools/demo_market.py [--cut-at 15] [--cut-for 60] [--after 35] [--log FILE]

Uses its own throwaway database container, never the real one. Needs docker and internet.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tradebot import db, feed as feed_module, resume  # noqa: E402
from tradebot.engine import Trader  # noqa: E402
from tradebot.market import MarketData  # noqa: E402
from tradebot.orders import Order, Side  # noqa: E402

TW = timezone(timedelta(hours=8))


class Line:
    """The internet connection, with a switch."""

    def __init__(self) -> None:
        self.cut, self.ws, self.real_ws, self.real_bars = False, None, feed_module.ws_connect, feed_module.download_bars

    def connect(self, *a, **k):
        if self.cut:
            raise OSError("line is cut")
        self.ws = self.real_ws(*a, **k)
        return self.ws

    def bars(self, *a):
        if self.cut:
            raise OSError("line is cut")
        return self.real_bars(*a)


class SimulatedExchange:
    def __init__(self) -> None:
        self.buys = self.sells = 0

    def balances(self):
        return {"USDT": Decimal(10_000), "BTC": Decimal("0.05")}

    def take_events(self):
        return []

    def send_order(self, order, _coid):
        if order.side is Side.BUY:
            self.buys += 1
        else:
            self.sells += 1
        return "simulated"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--cut-at", type=float, default=15)
    p.add_argument("--cut-for", type=float, default=60)
    p.add_argument("--after", type=float, default=35, help="seconds to keep running after the line is back")
    p.add_argument("--log")
    a = p.parse_args()
    log = open(a.log, "w", encoding="utf-8") if a.log else None

    def say(line: str) -> None:
        line = f"{datetime.now(TW):%H:%M:%S}  {line}"
        print(line, flush=True)
        if log:
            log.write(line + "\n")
            log.flush()

    name = f"tradebot-demo-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=demo", "-p", "127.0.0.1::5432", "postgres:17"],
                   check=True, capture_output=True)
    feed = trader = None
    try:
        port = subprocess.run(["docker", "port", name, "5432/tcp"], check=True, capture_output=True, text=True).stdout.split(":")[-1].strip()
        url = f"postgresql://postgres:demo@127.0.0.1:{port}/postgres"
        for _ in range(60):
            try:
                with db.connect(url) as conn:
                    resume.issue(conn, "resume", issued_by="demo")
                break
            except Exception:  # noqa: BLE001 - still starting
                time.sleep(0.5)
        line = Line()
        feed_module.ws_connect, feed_module.download_bars = line.connect, line.bars
        market, ex = MarketData("testnet"), SimulatedExchange()
        trader = Trader(ex, strategy=lambda _a: [Order("BTCUSDT", Side.BUY, 0.0001), Order("BTCUSDT", Side.SELL, 0.0001)],
                        database_url=url, out=say)
        if not trader.start(wait=False):
            return 1
        feed = feed_module.Feed(market, out=say)
        feed.start()
        t0 = time.monotonic()
        did_cut = did_restore = False
        while (t := time.monotonic() - t0) < a.cut_at + a.cut_for + a.after or not did_cut:
            # cut early in a minute, so the 30-second price limit is what blocks first, not the next missing bar
            if not did_cut and t >= a.cut_at and 2 <= datetime.now().second <= 12:
                a.cut_at = t
                line.cut = did_cut = True
                say("──── 切斷網路 ────")
                if line.ws:
                    line.ws.close()
            if did_cut and not did_restore and t >= a.cut_at + a.cut_for:
                line.cut, did_restore = False, True
                say("──── 接回網路 ────")
            snap = market.snapshot()
            buy, sell = trader.run_once(snap)
            made = snap.market.price_times.get("BTCUSDT")
            age = f"{max(0, (snap.now - made).total_seconds()):5.1f} 秒前" if made else "  未收到"
            price = f"{snap.prices['BTCUSDT']:,.2f}" if made else "—"
            say(f"BTC {price:>12}  {age}   買：{'放行' if buy.sent else '擋下（' + buy.reason + '）'}   賣：{'放行' if sell.sent else '擋下（' + sell.reason + '）'}")
            time.sleep(1)
        say(f"模擬成交：買 {ex.buys} 次、賣 {ex.sells} 次（沒有任何單送到 Binance）")
    finally:
        if feed:
            feed.stop()
        if trader:
            trader.close()
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)
        if log:
            log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
