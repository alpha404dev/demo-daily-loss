"""Move the pre-EP03 daily-loss record file into the database, once.

Run: uv run python -m tradebot.import_json [record-file]   (default state/daily_loss.json)

Refuses when the database already has a record (never overwrites it) or while a trading program is
running. The JSON file is left exactly as it was (rules/trader-memory.md M4, M5).
"""
from __future__ import annotations

import argparse
import sys

import psycopg

from . import db
from .state import JsonFileStateStore, StateUnreadable

DEFAULT_RECORD = "state/daily_loss.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tradebot.import_json", description="把舊的 JSON 記錄搬進資料庫")
    parser.add_argument("record", nargs="?", default=DEFAULT_RECORD, help="JSON 記錄檔位置")
    args = parser.parse_args(argv)
    try:
        state = JsonFileStateStore(args.record).load()
    except StateUnreadable as e:
        print(f"沒有搬：JSON 記錄讀不到或內容壞掉（{e}）")
        return 1
    try:
        with db.connect() as conn:
            db.migrate(conn)
            if conn.execute("SELECT 1 FROM risk_state WHERE id = 1").fetchall():
                print("資料庫已有記錄，沒有搬")  # M5, whether or not a trading program is running
                return 1
            if not db.try_trader_lock(conn):
                print("沒有搬：交易程式正在跑，請先把它停掉再搬")
                return 1
            with conn.transaction():
                if conn.execute("SELECT 1 FROM risk_state WHERE id = 1 FOR UPDATE").fetchall():
                    print("資料庫已有記錄，沒有搬")
                    return 1
                conn.execute("INSERT INTO risk_state (id, day, baseline, stopped, ledger_mark) "
                             "VALUES (1, %s, %s, %s, (SELECT coalesce(max(id), 0) FROM ledger))",
                             [state.day, state.baseline, state.stopped])
                conn.execute("INSERT INTO risk_events (kind, detail, day, baseline, stopped) VALUES ('搬家', %s, %s, %s, %s)",
                             [f"從 {args.record} 搬進資料庫", state.day, state.baseline, state.stopped])
                # a resume issued before the move belongs to the empty database, not to the record moved in (M4)
                dropped = conn.execute(
                    "INSERT INTO risk_events (kind, detail, control_id) "
                    "SELECT '恢復指令作廢', '搬家之前下的恢復指令，搬家後不執行', c.id FROM controls c "
                    "WHERE c.kind = 'resume' AND NOT EXISTS (SELECT 1 FROM risk_events e WHERE e.control_id = c.id) "
                    "RETURNING control_id").fetchall()
    except (db.DatabaseUnavailable, psycopg.Error) as e:
        print(f"沒有搬：資料庫連不上或寫不進去（{e}）")
        return 1
    if dropped:
        print(f"搬家之前下的 {len(dropped)} 筆恢復指令不執行（記錄照搬進來的為準）；要恢復請搬完再下一次。")
    print(f"已搬進資料庫：日期 {state.day}、基準 {state.baseline}、{'已停止' if state.stopped else '沒有停止'}。"
          f"JSON 檔保留不動，交易程式之後只讀資料庫。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
