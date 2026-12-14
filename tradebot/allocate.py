"""Give money (or coins) from 'unallocated' to a strategy. Run:
    uv run python -m tradebot.allocate ma_cross USDT 1000

Adds an 'allocate' instruction to the controls table; the trading program applies it at its next
check: two ledger rows, out of 'unallocated' and into the strategy (rules/ledger.md B18). If
'unallocated' has less than that, nothing moves and you get a notice (B19).
"""
from __future__ import annotations

import argparse
import json
import sys

import psycopg

from . import db
from .ledger import parse_allocation
from .resume import issue


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tradebot.allocate", description="把未分配的錢分給一個策略")
    p.add_argument("strategy")
    p.add_argument("asset")
    p.add_argument("qty")
    a = p.parse_args(argv)
    try:
        book, asset, amount = parse_allocation(a.strategy, a.asset, a.qty)
    except ValueError as e:
        print(f"沒有送出：{e}")
        return 1
    try:
        with db.connect() as conn:
            issue(conn, "allocate", json.dumps({"book": book, "asset": asset, "qty": str(amount)}),
                  issued_by="allocate command")
    except (db.DatabaseUnavailable, psycopg.Error) as e:
        print(f"沒有送出：資料庫連不上或寫不進去（{e}）")
        return 1
    print(f"已送出分配指令：{asset} {amount} 給 {book}。交易程式下一次檢查時執行。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
