"""Hand-made breaks (break-it skill): one realistic bug per rule row, run on a throwaway copy.

Run: uv run python tools/break_it.py [ROW-PREFIX ...]      e.g. `... break_it.py M` for the M rows only
Each break is applied to a copy in .breakit/ (never to the real code); the listed tests must turn red.
All breaks share one throwaway postgres:17 container (never the real database).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".breakit"

R = "tradebot/risk.py"
E = "tradebot/engine.py"
ST = "tradebot/state.py"
RS = "tradebot/resume.py"
IJ = "tradebot/import_json.py"

DL = ["tests/test_daily_loss_rules.py", "tests/test_review_findings.py"]
TM = ["tests/test_trader_memory_rules.py"]
DRILL = ["tests/test_fault_drill.py"]
INV = ["tests/test_daily_loss_invariants.py"]
TMI = ["tests/test_trader_memory_invariants.py"]
REV = ["tests/test_review_findings_ep03.py"]
OL = "tradebot/order_log.py"

# (row, break in plain words, [(file, exact old text, new text)], test-name prefixes that must go red, test files)
BREAKS = [
    # ---- daily loss R1-R25 (EP02 breaks, now on the database: rules/trader-memory.md M1)
    ("R1", "上限設成 2%（太早停）", [(R, 'Decimal("0.03")', 'Decimal("0.019")')], ["R1"], DL),
    ("R2", "上限設成 2.99%（差一點就停）", [(R, 'Decimal("0.03")', 'Decimal("0.0299")')], ["R2"], DL),
    ("R3", "剛好 3% 不算（>= 改成 >）", [(R, "baseline - value >= DAILY_LOSS_LIMIT", "baseline - value > DAILY_LOSS_LIMIT")], ["R3"], DL),
    ("R4", "完全不觸發停止", [(R, "if data_ok and not new.stopped and reached:", "if False and data_ok and not new.stopped and reached:")], ["R4"], DL),
    ("R5", "帳面虧損不算（只算現金）", [(R, "                total += q * p\n", "")], ["R5"], DL),
    ("R6", "停止後連賣出也擋", [(R, "if order.side is Side.SELL or blocked_because is None:", "if blocked_because is None:")], ["R6"], DL),
    ("R7", "停止後不再擋買", [(R, "        if was_stopped:\n            return STOPPED\n", "")], ["R7"], DL),
    ("R8", "價格回到 3% 以內就自動恢復", [(R, "        newly_stopped = False\n",
     "        if data_ok and new.stopped and new.baseline - value < DAILY_LOSS_LIMIT * new.baseline:\n"
     "            new = replace(new, stopped=False); was_stopped = False\n        newly_stopped = False\n")], ["R8"], DL),
    ("R9", "換日自動恢復", [(R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=value, stopped=False); was_stopped = False")], ["R9"], DL),
    ("R10", "恢復指令被忽略（交易程式不讀指令表）", [(R, "            resumes = self._store.pending_resumes()\n", "            resumes = ()\n")], ["R10"], DL),
    ("R11", "換日不重算基準（沿用昨天）", [(R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value)")], ["R11", "R24"], DL),
    ("R12", "停損金額只算一次就一直沿用（換日後仍用 10,000 × 3% = 300）", [(R, "reached = _loss_reaches_limit(new.baseline, value) if data_ok else None",
     "reached = (new.baseline - value >= self.__dict__.setdefault('_amount', DAILY_LOSS_LIMIT * new.baseline)) if data_ok else None")], ["R12"], DL),
    ("R13", "用台灣時間 00:00 換日，不是 08:00", [(R, "return now.astimezone(timezone.utc).date()", "return now.date()")], ["R13"], DL),
    ("R14", "重開機後把重開那一刻當新基準", [(R, "        self._unsaved_stop = False  # a stop", "        self._fresh = True\n        self._unsaved_stop = False  # a stop"),
     (R, "        was_stopped = state.stopped or self._unsaved_stop\n",
      "        if getattr(self, '_fresh', False):\n            self._fresh = False\n            state = replace(state, day=None)\n"
      "        was_stopped = state.stopped or self._unsaved_stop\n")], ["R14"], DL),
    ("R15", "重開機後忘記停止狀態", [(R, "        was_stopped = state.stopped or self._unsaved_stop\n",
     "        if getattr(self, '_seen', False) is False:\n            self._seen = True\n            state = replace(state, stopped=False)\n"
     "        was_stopped = state.stopped or self._unsaved_stop\n")], ["R15"], DL),
    ("R16", "抓不到價格當成 0 元", [(R, "                if q < 0 or price is None:\n                    return None\n", "                if price is None:\n                    continue\n")], ["R16"], DL),
    ("R17", "資料不足時連賣出也擋", [(R, "if order.side is Side.SELL or blocked_because is None:", "if (order.side is Side.SELL and blocked_because != NO_DATA) or blocked_because is None:")], ["R17"], DL),
    ("R18", "資料不足就直接進入停止狀態", [(R, "        newly_stopped = False\n",
     "        if not data_ok and not new.stopped:\n            new = replace(new, stopped=True)\n        newly_stopped = False\n")], ["R18"], DL),
    ("R19", "記錄讀不到就當成全新開始", [(R, "            except StateUnreadable:\n                return NO_RECORD\n",
     "            except StateUnreadable:\n                state = DailyState(day=None, baseline=None, stopped=False)\n")], ["R19"], DL),
    ("R20", "只要不是賺錢就擋", [(R, 'Decimal("0.03")', 'Decimal("0")')], ["R20"], DL),
    ("R21", "剛好 3% 不算（>= 改成 >），提款例子也不再停", [(R, "baseline - value >= DAILY_LOSS_LIMIT", "baseline - value > DAILY_LOSS_LIMIT")], ["R21"], DL),
    ("R22", "恢復後沿用原本的基準", [(R, "            state = DailyState(day=None, baseline=None, stopped=False)\n            self._unsaved_stop = False\n",
     "            state = replace(self._store.load(), stopped=False)\n            self._unsaved_stop = False\n")], ["R22"], DL),
    ("R23", "恢復後的新基準沒存下來（每次都拿現值當基準，永遠不會再停）", [(R, "                self._store.save(new, applied_controls=resumes)\n",
     "                self._store.save(replace(new, day=None, baseline=None) if resumes else new, applied_controls=resumes)\n")], ["R23"], DL),
    ("R24", "08:00 沒在跑時沿用昨天基準", [(R, "new = replace(new, day=day, baseline=value)", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value)")], ["R24"], DL),
    ("R15", "兩個程式同時讀寫記錄時不上鎖（後寫的蓋掉停止狀態）", [(ST, '            conn.execute("SELECT pg_advisory_xact_lock(%s)", [db.RISK_LOCK])\n', "")], ["R15", "drill_two_gates"], DL + DRILL),
    ("R19", "記錄內容不檢查（負數、NaN 也接受）", [(ST, "        if not isinstance(baseline, Decimal) or not baseline.is_finite() or baseline < 0:\n", "        if not isinstance(baseline, Decimal):\n")], ["R19"], DL),
    ("R9", "記錄寫不進去時蓋過「已停止」", [(R, "        if was_stopped:\n            return STOPPED\n        if write_failed:\n            return WRITE_FAILED\n", "        if write_failed:\n            return WRITE_FAILED\n        if was_stopped:\n            return STOPPED\n")], ["R9"], DL),
    ("R2", "用 28 位精度計算（會四捨五入）", [(R, "    ctx.traps[Inexact] = True\n    return localcontext(ctx)", "    ctx.prec = 28\n    return localcontext(ctx)")], ["R2"], DL),
    ("引擎", "引擎不再於每輪結束看帳戶（沒買單時不會觸發停止）", [(E, "            self.gate.update(account)  # a stop", "            pass  # a stop")], ["engine", "drill_exchange_timeout"], INV + DRILL),
    ("引擎", "引擎不經風控直接送單", [(E, "        if not decision.approved:\n            return Result(order, sent=False, reason=decision.reason)\n", "")], ["engine", "drill"], INV + DRILL),
    # ---- trader memory M2-M15 (rules/trader-memory.md)
    ("M2", "啟動時把停止狀態清掉", [(E, "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n",
     "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n            conn.execute(\"UPDATE risk_state SET stopped = false\")\n")], ["M2"], TM),
    ("M3", "重開後不換日（一直用第一天的基準）", [(R, "if data_ok and (new.day is None or day > new.day):", "if data_ok and new.day is None:")], ["M3"], TM),
    ("M4", "搬家時把「已停止」弄丟", [(IJ, "VALUES (1, %s, %s, %s)\",\n                             [state.day, state.baseline, state.stopped])",
     "VALUES (1, %s, %s, %s)\",\n                             [state.day, state.baseline, False])")], ["M4"], TM),
    ("M5", "搬家時蓋掉資料庫已有的記錄", [(IJ, "                if conn.execute(\"SELECT 1 FROM risk_state WHERE id = 1 FOR UPDATE\").fetchall():\n", "                if False:\n"),
     (IJ, "VALUES (1, %s, %s, %s)\",\n", "VALUES (1, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET day = EXCLUDED.day, baseline = EXCLUDED.baseline, stopped = EXCLUDED.stopped\",\n")], ["M5"], TM),
    ("M6", "恢復指令直接改記錄，不經指令表", [(RS, "            issue(conn, \"resume\", issued_by=\"resume command\")\n",
     "            db.migrate(conn)\n            conn.execute(\"UPDATE risk_state SET day = NULL, baseline = NULL, stopped = false\")\n")], ["M6"], TM),
    ("M7", "斷線重連後沒有重新拿交易程式鎖", [(E, "            if not db.try_trader_lock(conn):\n", "            if not self._ever_started and not db.try_trader_lock(conn):\n")], ["M7"], TM),
    ("M7", "資料庫斷線時照樣送單（不檢查連線）", [(E, "        if self.conn is None or self.conn.closed or self.conn.broken:\n            raise _ConnectionLost()\n        try:\n            self.conn.execute(\"SELECT 1\")\n        except psycopg.Error as e:\n            raise _ConnectionLost() from e\n", "        return\n"),
     (E, "        except psycopg.Error:\n            self._alive()\n            return Result(order, sent=False, reason=NOT_RECORDED)\n", "        except psycopg.Error:\n            pass\n")], ["M7"], TM),
    ("M8", "拿不到鎖也照樣開始交易", [(E, "            if not db.try_trader_lock(conn):\n", "            if not db.try_trader_lock(conn) and False:\n")], ["M8"], TM),
    ("M9", "等待中的程式只試一次就放棄", [(E, "            if not wait:\n                return False\n", "            if True:\n                return False\n")], ["M9"], TM),
    ("M10", "沒有「啟動中」：還沒啟動就自己開始下單", [(E, "            if not self._ever_started:\n", "            if False:\n")], ["M10"], TM),
    ("M11", "先送出，再記下來", [(E, "        try:\n            order_log.record_new(self.conn, coid, self.strategy_name, order)\n        except psycopg.Error:\n            self._alive()\n            return Result(order, sent=False, reason=NOT_RECORDED)\n        try:\n            exchange_id = self.exchange.send_order(order, coid)\n",
     "        try:\n            exchange_id = self.exchange.send_order(order, coid)\n            order_log.record_new(self.conn, coid, self.strategy_name, order)\n")], ["M11"], TM),
    ("M12", "記不下來也照送", [(E, "            self._alive()\n            return Result(order, sent=False, reason=NOT_RECORDED)\n", "            self._alive()\n")], ["M12"], TM),
    ("M13", "重開時不把沒走完的單標成待查", [(E, "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n", "            pending = []\n")], ["M13", "M15"], TM),
    ("M14", "沒回應就自動重送一次", [(E, "        except Exception as e:  # no answer or an error: it may or may not have arrived\n",
     "        except Exception as e:  # no answer or an error: it may or may not have arrived\n            try:\n                self.exchange.send_order(order, coid)\n            except Exception:\n                pass\n")], ["M14"], TM),
    ("M14", "沒回應當成已送出", [(E, "            self._mark_quietly(coid, \"UNKNOWN\", f\"{NO_ANSWER}：{e!r}\")\n            return Result(order, sent=False, reason=NO_ANSWER, client_order_id=coid, status=\"UNKNOWN\")\n",
     "            self._mark_quietly(coid, \"SENT\", f\"{NO_ANSWER}：{e!r}\")\n            return Result(order, sent=True, client_order_id=coid, status=\"SENT\")\n")], ["M14"], TM),
    ("M15", "待查的單擋住所有新買單（限制被悄悄改掉）", [(E, "        decision = self.gate.check(order, account)\n",
     "        decision = self.gate.check(order, account)\n        if self.conn.execute(\"SELECT 1 FROM orders WHERE status = 'UNKNOWN'\").fetchall():\n            return Result(order, sent=False, reason=\"待查\")\n")], ["M15"], TM),
    # ---- fixes from the 3-1 adversarial review (tests/test_review_findings_ep03.py) and open card 17
    ("R8", "停止寫進去但還沒 commit 就當成已存（斷線時忘記停止，F1）", [(R, "                self._unsaved_stop = new.stopped  # until the transaction commits\n",
     "                self._unsaved_stop = False\n")], ["R8_F1"], REV),
    ("M4", "搬家前下的恢復指令仍會執行（F3）", [(IJ, "WHERE c.kind = 'resume' AND", "WHERE c.kind = 'none' AND")], ["M4_F3"], REV),
    ("M5", "交易程式在跑時，已有記錄卻印別的訊息（F5）", [(IJ, '            if conn.execute("SELECT 1 FROM risk_state WHERE id = 1").fetchall():\n', "            if False:\n")], ["M5_F5"], REV),
    ("M11", "交易所訂單編號是數字時，已送出記不上去（F6）", [(OL, "None if exchange_order_id is None else str(exchange_order_id)", "exchange_order_id")], ["M11_F6"], REV),
    ("M14", "送單沒有 10 秒期限（F4）", [(E, "        worker.join(self.send_timeout_seconds)\n", "        worker.join()\n")], ["M14_F4"], REV),
    ("紅牌17", "接手時不等在路上的單（F2）", [(E, "        if time.monotonic() < self._hold_until:", "        if False:")], ["card17", "M9_F2"], TM + REV),
    # ---- always / never (rules/trader-memory.md)
    ("永遠：先記再送", "先送出，再記下來（同 M11，看隨機情境抓不抓得到）", [(E, "        try:\n            order_log.record_new(self.conn, coid, self.strategy_name, order)\n        except psycopg.Error:\n            self._alive()\n            return Result(order, sent=False, reason=NOT_RECORDED)\n        try:\n            exchange_id = self.exchange.send_order(order, coid)\n",
     "        try:\n            exchange_id = self.exchange.send_order(order, coid)\n            order_log.record_new(self.conn, coid, self.strategy_name, order)\n")], ["inv_"], TMI),
    ("絕不：重開解除停止", "啟動時把停止狀態清掉（同 M2）", [(E, "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n",
     "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n            conn.execute(\"UPDATE risk_state SET stopped = false\")\n")], ["inv_"], TMI),
    ("絕不：待查自動重送", "重開時把待查的單再送一次", [(E, "        if pending:\n",
     "        for coid in pending:\n            row = conn.execute(\"SELECT symbol, side, qty FROM orders WHERE client_order_id = %s\", [coid]).fetchone()\n"
     "            from .orders import Side\n            self.exchange.send_order(Order(row[0], Side(row[1]), float(row[2])), coid)\n        if pending:\n")], ["inv_"], TMI),
]


def failed_tests(output: str) -> tuple[set[str], set[str]]:
    """Tests that failed an assertion, and tests that crashed with an error (a weaker catch)."""
    pat = r"^{} \S+::(\S+?)(?:\[\S*\])?(?: - |$)"
    return set(re.findall(pat.format("FAILED"), output, re.M)), set(re.findall(pat.format("ERROR"), output, re.M))


def start_database() -> tuple[str, str]:
    name = f"tradebot-breakit-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=test", "-p", "127.0.0.1::5432",
                    "postgres:17", "-c", "fsync=off", "-c", "max_connections=300", "-c", "max_wal_size=256MB"], check=True, capture_output=True)
    port = subprocess.run(["docker", "port", name, "5432/tcp"], check=True, capture_output=True, text=True).stdout.split(":")[-1].strip()
    time.sleep(1)
    return name, f"postgres://postgres:test@127.0.0.1:{port}/postgres"


def matches(test: str, prefixes: list[str]) -> bool:
    return any(test.startswith(f"test_{p}") or (p == "engine" and "engine" in test) or
               (p == "drill" and test.startswith("test_drill")) for p in prefixes)


def main(argv: list[str]) -> int:
    chosen = [b for b in BREAKS if not argv or any(b[0].startswith(a) for a in argv)]
    name, url = start_database()
    env = dict(os.environ, TEST_DATABASE_ADMIN_URL=url)
    missed = 0
    print("| Row | Break | Tests that went red | Result |\n| --- | --- | --- | --- |", flush=True)
    try:
        for row, words, edits, must, files in chosen:
            if WORK.exists():
                shutil.rmtree(WORK)
            shutil.copytree(ROOT, WORK, ignore=shutil.ignore_patterns(".git", ".venv", ".breakit", "__pycache__", ".hypothesis",
                                                                      ".pytest_cache", "verification", ".review"))
            for f, o, n in edits:
                path = WORK / f
                text = path.read_text(encoding="utf-8")
                assert text.count(o) == 1, f"{row} ({words}): break target not found exactly once in {f}: {o[:60]!r}"
                path.write_text(text.replace(o, n), encoding="utf-8")
            out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "--tb=no", "-x" if False else "-q", *files],
                                 cwd=WORK, capture_output=True, text=True, env=env).stdout
            red, crashed = failed_tests(out)
            ok = any(matches(t, must) for t in red)
            missed += not ok
            shown = ", ".join(sorted({t.split("_")[1] if not t.startswith(("test_engine", "test_drill", "test_inv", "test_always")) else t[5:25] for t in red})) or "none"
            if crashed:
                shown += f" (crashed: {len(crashed)})"
            print(f"| {row} | {words} | {shown} | {'caught' if ok else 'MISSED'} |", flush=True)
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)  # -v: also its data volume
    print(f"\n{len(chosen)} breaks, {len(chosen) - missed} caught, {missed} missed")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
