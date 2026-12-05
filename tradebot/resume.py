"""Resume trading after a daily-loss stop. Run: uv run python -m tradebot.resume [record-file]

The next full account reading becomes the new baseline for today (rules/daily-loss.md R22).
On first use it creates the record; with a damaged or stuck record it writes a fresh one.
"""
from __future__ import annotations

import argparse
import sys

from .state import DailyState, JsonFileStateStore, StateStore, StateUnreadable, StateWriteFailed

DEFAULT_RECORD = "state/daily_loss.json"

RESUMED = "resumed"
RESTARTED = "restarted"
CREATED = "created"


def resume(store: StateStore) -> str:
    """Clear the stop and restart today's count from the next full reading. Always a way out:
    it also repairs a missing, damaged or stuck record (rules/daily-loss.md R10, R19, R22)."""
    with store.locked():
        try:
            current = store.load()
        except StateUnreadable:
            current = None
        store.save(DailyState(day=None, baseline=None, stopped=False))
    if current is None:
        return CREATED
    return RESUMED if current.stopped else RESTARTED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tradebot.resume", description="解除每日虧損停止")
    parser.add_argument("record", nargs="?", default=DEFAULT_RECORD, help="記錄檔位置")
    args = parser.parse_args(argv)
    try:
        outcome = resume(JsonFileStateStore(args.record))
    except (StateWriteFailed, StateUnreadable) as e:
        print(f"恢復失敗：記錄寫不進去（{e}）")
        return 1
    print(
        {
            RESUMED: "已恢復。下一次讀到的帳戶總值會成為今天的新基準。",
            RESTARTED: "目前本來就沒有停止；已照你的指令重新起算，下一次讀到的帳戶總值會成為今天的新基準。",
            CREATED: "已建立新的記錄（原本沒有記錄或記錄壞掉）。下一次讀到的帳戶總值會成為今天的基準。",
        }[outcome]
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
