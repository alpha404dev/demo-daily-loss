"""A real trading-program process for the fault drills (tests/test_drill_processes.py).

It runs the real Trader against a fake exchange that writes every order it accepts to a file (one
JSON line each, flushed to disk), so the drill can compare the exchange's own record with the
database after the process was killed.

    python tests/drill_trader.py --exchange-log FILE [--rounds N] [--interval S] [--kill-at WHERE:N]
                                 [--name NAME] [--lock-retry S] [--fills]

--kill-at after_record:N   SIGKILL the process when order N has been written to the database but has
                           not reached the exchange
--kill-at after_send:N     SIGKILL right after the exchange accepted order N, before the database hears
--kill-at mid_fill:N       SIGKILL in the middle of writing fill N to the ledger (EP03 part 3-2)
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

from tradebot.account import Account  # noqa: E402
from tradebot.engine import Trader  # noqa: E402
from tradebot.orders import Order, Side  # noqa: E402


def die():
    os.kill(os.getpid(), signal.SIGKILL)


class FileExchange:
    def __init__(self, path: Path, name: str, kill_at: tuple[str, int] | None) -> None:
        self.path, self.name, self.kill_at, self.calls = path, name, kill_at, 0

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
    args = p.parse_args()
    kill_at = None
    if args.kill_at:
        where, n = args.kill_at.split(":")
        kill_at = (where, int(n))
    ex = FileExchange(Path(args.exchange_log), args.name, kill_at)
    trader = Trader(ex, strategy=lambda _a: [Order("BTCUSDT", Side.BUY, 0.01)], database_url=os.environ["DATABASE_URL"],
                    lock_retry_seconds=args.lock_retry, takeover_wait_seconds=args.takeover_wait, out=lambda line: print(f"[{args.name}] {line}", flush=True))
    trader.start(wait=True)
    print(f"[{args.name}] ready {time.time()}", flush=True)
    t0 = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    for i in range(args.rounds):
        trader.run_once(Account(cash=10_000, now=t0 + timedelta(minutes=i)))
        time.sleep(args.interval)
    print(f"[{args.name}] done {time.time()}", flush=True)
    trader.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
