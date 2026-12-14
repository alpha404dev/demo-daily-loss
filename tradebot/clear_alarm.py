"""Clear the ledger alarm (帳本異常) after you have checked the ledger. Run:
    uv run python -m tradebot.clear_alarm

Adds a 'clear_alarm' instruction to the controls table; the trading program applies it at its next
check, and only if nothing in the ledger is negative any more (rules/ledger.md B16, B17).
"""
from __future__ import annotations

import argparse
import sys

import psycopg

from . import db
from .resume import issue


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(prog="python -m tradebot.clear_alarm", description="解除帳本異常").parse_args(argv)
    try:
        with db.connect() as conn:
            issue(conn, "clear_alarm", issued_by="clear_alarm command")
    except (db.DatabaseUnavailable, psycopg.Error) as e:
        print(f"沒有送出：資料庫連不上或寫不進去（{e}）")
        return 1
    print("已送出解除指令。交易程式下一次檢查時，如果帳本已經沒有負數，就解除帳本異常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
