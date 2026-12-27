"""EP04, the Venus situation: the line stays open but the price freezes while the real market falls.
Same feed, two programs: one only knows the line is connected, one also checks how old the price is.

    uv run python tools/compare_frozen.py [--log FILE]      about 35 seconds; no internet, no docker, no real orders
"""
from __future__ import annotations

import argparse
import sys
import time
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from hostile_feed import HostileFeed  # noqa: E402
from tradebot.feed import Feed  # noqa: E402
from tradebot.market import MarketData  # noqa: E402
from tradebot.orders import Order, Side  # noqa: E402
from tradebot.risk import RiskGate  # noqa: E402
from tradebot.state import DailyState  # noqa: E402


class Record:
    """Daily-loss record kept in memory: this comparison is only about the price."""
    state = DailyState(day=None, baseline=None, stopped=False)
    def locked(self): return nullcontext()
    def load(self): return self.state
    def save(self, s, applied_controls=()): self.state = s
    def pending_resumes(self): return ()
    def ledger_mark(self): return 0
    def transfers_since(self, _m): return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--log")
    a = p.parse_args()
    server, lines = HostileFeed(50_000), []
    markets = {"只看連線": MarketData("production", max_age=timedelta(days=1)), "也看價格時間": MarketData("production")}
    gates = {n: RiskGate(Record()) for n in markets}
    feeds = [Feed(m, server.ws_url, server.rest_url, out=lambda _l: None) for m in markets.values()]
    bought_while_wrong = dict.fromkeys(markets, 0)
    for f in feeds:
        f.start()
    time.sleep(3)
    t0, real = time.time(), 50_000.0
    before = server.connections
    for second in range(30):
        if second == 5:
            server.mode = "frozen"
            lines.append("──── 價格停住，連線仍然正常 ────")
        if second >= 5:
            real -= 200  # the real market keeps falling
        row = []
        for n, m in markets.items():
            snap = m.snapshot()
            snap.cash = 10_000
            ok = gates[n].check(Order("BTCUSDT", Side.BUY, 0.01), snap).approved
            if ok and real < 50_000:
                bought_while_wrong[n] += 1
            row.append(f"{n}：{'買進' if ok else '擋下'}")
        shown = float(markets["只看連線"].snapshot().prices["BTCUSDT"])
        lines.append(f"第 {second:2} 秒  系統看到 {shown:,.0f}  真正市價 {real:,.0f}   " + "   ".join(row))
        print(lines[-1], flush=True)
        time.sleep(max(0, t0 + second + 1 - time.time()))
    lines.append(f"連線中斷次數：{server.connections - before}；價格停住之後買進：" + "、".join(f"{n} {c} 次" for n, c in bought_while_wrong.items()))
    print(lines[-1])
    for f in feeds:
        f.stop()
    server.close()
    if a.log:
        Path(a.log).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
