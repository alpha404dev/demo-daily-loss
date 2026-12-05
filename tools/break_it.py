"""Hand-made breaks (break-it skill): one realistic bug per rule row, run on a throwaway copy.

Run: uv run python tools/break_it.py
Each break is applied to a copy in .breakit/ (never to the real code); the listed tests must turn red.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".breakit"

R = "tradebot/risk.py"
S = "tradebot/resume.py"
E = "tradebot/engine.py"

# (rows it protects, break in plain words, file, exact old text, new text, tests that must go red)
BREAKS = [
    ("R1", "上限設成 2%（太早停）", R, 'Decimal("0.03")', 'Decimal("0.019")', ["R1"]),
    ("R2", "上限設成 2.99%（差一點就停）", R, 'Decimal("0.03")', 'Decimal("0.0299")', ["R2"]),
    ("R3", "剛好 3% 不算（>= 改成 >）", R, "baseline - value >= DAILY_LOSS_LIMIT", "baseline - value > DAILY_LOSS_LIMIT", ["R3"]),
    ("R4", "完全不觸發停止", R, "if data_ok and not new.stopped and reached:", "if False and data_ok and not new.stopped and reached:", ["R4"]),
    ("R5", "帳面虧損不算（只算現金）", R, "                total += q * p\n", "", ["R5"]),
    ("R6", "停止後連賣出也擋", R, "if order.side is Side.SELL or blocked_because is None:", "if blocked_because is None:", ["R6"]),
    ("R7", "停止後不再擋買", R, "        if was_stopped:\n            return STOPPED\n", "", ["R7"]),
    ("R8", "價格回到 3% 以內就自動恢復", R, "        newly_stopped = False\n",
     "        if data_ok and new.stopped and new.baseline - value < DAILY_LOSS_LIMIT * new.baseline:\n"
     "            new = replace(new, stopped=False); was_stopped = False\n        newly_stopped = False\n", ["R8"]),
    ("R9", "換日自動恢復", R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=value, stopped=False); was_stopped = False", ["R9"]),
    ("R10", "恢復指令沒有解除停止", S, "store.save(DailyState(day=None, baseline=None, stopped=False))", "store.save(DailyState(day=None, baseline=None, stopped=current is not None and current.stopped))", ["R10"]),
    ("R11", "換日不重算基準（沿用昨天）", R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value)", ["R11"]),
    ("R11/R12", "換日不重算基準（沿用昨天）；R12 的例子跟昨天比也超過 3%，分不出來，由 R11、R24 抓", R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value)", ["R11", "R24"]),
    ("R12", "停損金額只算一次就一直沿用（換日後仍用 10,000 × 3% = 300）", R, "reached = _loss_reaches_limit(new.baseline, value) if data_ok else None",
     "reached = (new.baseline - value >= self.__dict__.setdefault('_amount', DAILY_LOSS_LIMIT * new.baseline)) if data_ok else None", ["R12"]),
    ("R13", "用台灣時間 00:00 換日，不是 08:00", R, "return now.astimezone(timezone.utc).date()", "return now.date()", ["R13"]),
    ("R14", "重開機後把重開那一刻當新基準", R, "        self._unsaved_stop = False  # a stop",
     "        self._fresh = True\n        self._unsaved_stop = False  # a stop", ["R14"]),
    ("R15", "重開機後忘記停止狀態", R, "        was_stopped = state.stopped or self._unsaved_stop\n",
     "        if getattr(self, '_seen', False) is False:\n            self._seen = True\n            state = replace(state, stopped=False)\n"
     "        was_stopped = state.stopped or self._unsaved_stop\n", ["R15"]),
    ("R16", "抓不到價格當成 0 元", R, "                if q < 0 or price is None:\n                    return None\n", "                if price is None:\n                    continue\n", ["R16"]),
    ("R17", "資料不足時連賣出也擋", R, "if order.side is Side.SELL or blocked_because is None:", "if (order.side is Side.SELL and blocked_because != NO_DATA) or blocked_because is None:", ["R17"]),
    ("R18", "資料不足就直接進入停止狀態", R, "        newly_stopped = False\n",
     "        if not data_ok and not new.stopped:\n            new = replace(new, stopped=True)\n        newly_stopped = False\n", ["R18"]),
    ("R19", "記錄讀不到就當成全新開始", R, "        except StateUnreadable:\n            return NO_RECORD\n",
     "        except StateUnreadable:\n            state = DailyState(day=None, baseline=None, stopped=False)\n", ["R19"]),
    ("R20", "只要不是賺錢就擋", R, 'Decimal("0.03")', 'Decimal("0")', ["R20"]),
    ("R21", "剛好 3% 不算（>= 改成 >），提款例子也不再停", R, "baseline - value >= DAILY_LOSS_LIMIT", "baseline - value > DAILY_LOSS_LIMIT", ["R21"]),
    ("R22", "恢復後沿用原本的基準", S, "store.save(DailyState(day=None, baseline=None, stopped=False))", "store.save(DailyState(day=current.day if current else None, baseline=current.baseline if current else None, stopped=False))", ["R22"]),
    ("R23", "恢復後的新基準沒存下來（每次都拿現值當基準，永遠不會再停）", R, "            new = replace(new, day=day, baseline=value)\n",
     "            state = replace(state, day=day, baseline=value) if state.day is None else state\n            new = replace(new, day=day, baseline=value)\n", ["R23"]),
    ("R24", "08:00 沒在跑時沿用昨天基準", R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value)", ["R24"]),
    ("R15", "兩個程式同時讀寫記錄時不上鎖（後寫的蓋掉停止狀態）", "tradebot/state.py", "            fcntl.flock(fd, fcntl.LOCK_EX)\n", "", ["R15"]),
    ("R19", "記錄內容型別不檢查（baseline: true 也接受）", "tradebot/state.py", "            if day_text is not None and not (isinstance(day_text, str) and isinstance(baseline_text, str)):\n                raise ValueError(\"day and baseline must be text\")\n", "", ["R19"]),
    ("R9", "記錄寫不進去時蓋過「已停止」", R, "        if was_stopped:\n            return STOPPED\n        if write_failed:\n            return WRITE_FAILED\n", "        if write_failed:\n            return WRITE_FAILED\n        if was_stopped:\n            return STOPPED\n", ["R9"]),
    ("R2", "用 28 位精度計算（會四捨五入）", R, "    ctx.traps[Inexact] = True\n    return localcontext(ctx)", "    ctx.prec = 28\n    return localcontext(ctx)", ["R2"]),
    ("引擎", "引擎不再於每輪結束看帳戶（沒買單時不會觸發停止）", E, "    gate.update(account)  # a stop", "    pass  # a stop", ["engine"]),
    ("引擎", "引擎不經風控直接送單", E, "        if decision.approved:\n", "        if True:\n", ["engine"]),
]

# R14 needs a second edit so the fresh flag actually rebaselines on the first evaluation
EXTRA = {
    "R14": (R, "        was_stopped = state.stopped or self._unsaved_stop\n",
            "        if getattr(self, '_fresh', False):\n            self._fresh = False\n            state = replace(state, day=None)\n"
            "        was_stopped = state.stopped or self._unsaved_stop\n"),
}


def failed_tests(output: str) -> tuple[set[str], set[str]]:
    """Tests that failed an assertion, and tests that crashed with an error (a weaker catch)."""
    pat = r"^{} \S+::(\S+?)(?:\[\S*\])?(?: - |$)"
    return set(re.findall(pat.format("FAILED"), output, re.M)), set(re.findall(pat.format("ERROR"), output, re.M))


def main() -> int:
    missed = 0
    print("| Row | Break | Tests that went red | Result |\n| --- | --- | --- | --- |")
    for row, words, file, old, new, must in BREAKS:
        if WORK.exists():
            shutil.rmtree(WORK)
        shutil.copytree(ROOT, WORK, ignore=shutil.ignore_patterns(".git", ".venv", ".breakit", "__pycache__", ".hypothesis", ".pytest_cache"))
        edits = [(file, old, new)] + ([EXTRA[row]] if row in EXTRA else [])
        for f, o, n in edits:
            path = WORK / f
            text = path.read_text(encoding="utf-8")
            assert text.count(o) == 1, f"{row}: break target not found exactly once in {f}"
            path.write_text(text.replace(o, n), encoding="utf-8")
        out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rf", "-p", "no:cacheprovider", "--tb=no"],
                             cwd=WORK, capture_output=True, text=True).stdout
        red, crashed = failed_tests(out)
        def mine(tests):
            return [t for t in tests if any(t.startswith(f"test_{m}_") or (m == "engine" and "engine" in t) for m in must)]
        ok = bool(mine(red))
        missed += not ok
        shown = ", ".join(sorted(t.split("_")[1] for t in red)) or "none"
        if crashed:
            shown += f" (crashed: {len(crashed)})"
        print(f"| {row} | {words} | {shown} | {'caught' if ok else 'MISSED'} |")
    shutil.rmtree(WORK, ignore_errors=True)
    print(f"\n{len(BREAKS)} breaks, {len(BREAKS) - missed} caught, {missed} missed")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
