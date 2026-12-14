"""A real trading-program process for the fault drills (tests/test_drill_processes.py).

It runs the real Trader against a fake exchange that writes every order it accepts to a file (one
JSON line each, flushed to disk), so the drill can compare the exchange's own record with the
database after the process was killed.

    python tests/drill_trader.py --exchange-log FILE [--rounds N] [--interval S] [--kill-at WHERE:N]
                                 [--name NAME] [--lock-retry S] [--fills]

--kill-at after_record:N   SIGKILL the process when order N has been written to the database but has
                           not reached the exchange
--kill-at after_send:N     SIGKILL right after the exchange accepted order N, before the database hears
--kill-at mid_fill:N       SIGKILL in the middle of writing fill N to the ledger (EP03 part 3-2):
                           after its first leg, before the rest
--fills                    the exchange fills every order at once (price 50,000, no fee) and reports
                           the fill at the next round; each fill is also written to <exchange-log>.fills
                           (the exchange's own record). The program first allocates 10,000 USDT to
                           ma_cross so its buys are paid for (rules/ledger.md B18).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from decimal import Decimal  # noqa: E402

from tradebot import db, ledger  # noqa: E402
from tradebot.account import Account  # noqa: E402
from tradebot.resume import issue  # noqa: E402
from tradebot.engine import Trader  # noqa: E402
from tradebot.orders import Order, Side  # noqa: E402


def die():
    """SIGKILL this process. The calling thread may run on for a moment before the signal lands (seen on
    macOS when it is the send thread), so it must not return and do the next step."""
    os.kill(os.getpid(), signal.SIGKILL)
    while True:
        time.sleep(1)


class FileExchange:
    def __init__(self, path: Path, name: str, kill_at: tuple[str, int] | None, fills: bool = False) -> None:
        self.path, self.name, self.kill_at, self.calls = path, name, kill_at, 0
        self.fills, self.queue = fills, []

    def balances(self) -> dict:
        return {"USDT": Decimal(10_000)}

    def take_events(self) -> list:
        out, self.queue = self.queue, []
        return out

    def send_order(self, order: Order, client_order_id: str) -> str:
        self.calls += 1
        if self.kill_at == ("after_record", self.calls):
            die()
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"by": self.name, "coid": client_order_id, "side": order.side.value,
                                "qty": str(order.qty), "t": time.time()}) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if self.kill_at == ("after_send", self.calls):
            die()
        if self.fills:
            trade_id = f"{self.name}-{self.calls}-{time.time_ns()}"
            with open(f"{self.path}.fills", "a", encoding="utf-8") as f:
                f.write(json.dumps({"trade_id": trade_id, "coid": client_order_id, "side": order.side.value,
                                    "qty": str(order.qty)}) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self.queue.append(ledger.Fill("BTCUSDT", trade_id, order.side, Decimal(str(order.qty)), Decimal(50_000),
                                          "BTC", Decimal(0), client_order_id))
        return f"{self.name}-{self.calls}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--exchange-log", required=True)
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--interval", type=float, default=0.05)
    p.add_argument("--kill-at", default=None)
    p.add_argument("--name", default="trader")
    p.add_argument("--lock-retry", type=float, default=0.1)
    p.add_argument("--takeover-wait", type=float, default=10.0)
    p.add_argument("--fills", action="store_true")
    args = p.parse_args()
    kill_at = None
    if args.kill_at:
        where, n = args.kill_at.split(":")
        kill_at = (where, int(n))
    ex = FileExchange(Path(args.exchange_log), args.name, kill_at, args.fills)
    if kill_at and kill_at[0] == "mid_fill":
        written = {"n": 0}

        def between_legs():
            written["n"] += 1
            if written["n"] == kill_at[1]:
                die()

        ledger._between_legs = between_legs
    if args.fills:
        with db.connect(os.environ["DATABASE_URL"]) as conn:
            issue(conn, "allocate", json.dumps({"book": "ma_cross", "asset": "USDT", "qty": "10000"}), "drill")
    trader = Trader(ex, strategy=lambda _a: [Order("BTCUSDT", Side.BUY, 0.01)], database_url=os.environ["DATABASE_URL"],
                    lock_retry_seconds=args.lock_retry, takeover_wait_seconds=args.takeover_wait, out=lambda line: print(f"[{args.name}] {line}", flush=True))
    trader.start(wait=True)
    print(f"[{args.name}] ready {time.time()}", flush=True)
    t0 = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    for i in range(args.rounds):
        trader.run_once(Account(cash=10_000, prices={"BTCUSDT": 50_000}, now=t0 + timedelta(minutes=i)))
        time.sleep(args.interval)
    print(f"[{args.name}] done {time.time()}", flush=True)
    trader.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
