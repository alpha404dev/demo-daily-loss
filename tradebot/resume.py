"""Resume trading after a daily-loss stop. Run: uv run python -m tradebot.resume

Since EP03 this adds a 'resume' instruction to the controls table; the trading program applies it at
its next check (rules/trader-memory.md M6). The next full account reading then becomes today's new
baseline (rules/daily-loss.md R22). It is also the first-use command, and the way out of a missing,
damaged or stuck record.
"""
from __future__ import annotations

import argparse
import sys

import psycopg

from . import db


def issue(conn: psycopg.Connection, kind: str, payload: str = "{}", issued_by: str = "") -> int:
    """Add one instruction for the trading program. Returns its number."""
    db.migrate(conn)
    return conn.execute("INSERT INTO controls (kind, payload, issued_by) VALUES (%s, %s::jsonb, %s) RETURNING id",
                        [kind, payload, issued_by]).fetchone()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tradebot.resume", description="解除每日虧損停止")
    parser.parse_args(argv)
    try:
        with db.connect() as conn:
            issue(conn, "resume", issued_by="resume command")
    except (db.DatabaseUnavailable, psycopg.Error) as e:
        print(f"恢復失敗：資料庫連不上或寫不進去（{e}）")
        return 1
    print("已送出恢復指令。交易程式下一次檢查時解除停止，並用那時讀到的帳戶總值當今天的新基準。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
