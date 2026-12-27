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
WORK = ROOT / f".breakit-{os.getpid()}"  # own copy per run, so several rows can run at the same time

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
L = "tradebot/ledger.py"
D = "tradebot/db.py"
LG = ["tests/test_ledger_rules.py"]
LGI = ["tests/test_ledger_invariants.py"]
PDRILL = ["tests/test_drill_processes.py::test_drill_killed_in_the_middle_of_writing_a_fill"]
TR = ["tests/test_daily_loss_transfers.py"]
TRI = ["tests/test_daily_loss_transfers.py"]
RV2 = ["tests/test_review_findings_ep03_32_33.py"]
MK = "tradebot/market.py"
FD = "tradebot/feed.py"
KR = ["tests/test_market_rules.py"]
KI = ["tests/test_market_invariants.py"]
KD = ["tests/test_market_drill.py"]
KF = ["tests/test_review_findings_ep04.py"]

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
    ("R9", "換日自動恢復", [(R, "new = replace(new, day=day, baseline=value, mark=self._store.ledger_mark())", "new = replace(new, day=day, baseline=value, mark=self._store.ledger_mark(), stopped=False); was_stopped = False")], ["R9"], DL),
    ("R10", "恢復指令被忽略（交易程式不讀指令表）", [(R, "            resumes = self._store.pending_resumes()\n", "            resumes = ()\n")], ["R10"], DL),
    ("R11", "換日不重算基準（沿用昨天）", [(R, "new = replace(new, day=day, baseline=value, mark=self._store.ledger_mark())", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value, mark=self._store.ledger_mark())")], ["R11", "R24"], DL),
    ("R12", "停損金額只算一次就一直沿用（換日後仍用 10,000 × 3% = 300）", [(R, "reached = _loss_reaches_limit(adjusted, value) if data_ok else None",
     "reached = (adjusted - value >= self.__dict__.setdefault('_amount', DAILY_LOSS_LIMIT * adjusted)) if data_ok else None")], ["R12"], DL),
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
    ("R22", "恢復後沿用原本的基準", [(R, "            state = DailyState(day=None, baseline=None, stopped=False)\n            self._unsaved_stop = False\n",
     "            state = replace(self._store.load(), stopped=False)\n            self._unsaved_stop = False\n")], ["R22"], DL),
    ("R23", "恢復後的新基準沒存下來（每次都拿現值當基準，永遠不會再停）", [(R, "                self._store.save(new, applied_controls=resumes)\n",
     "                self._store.save(replace(new, day=None, baseline=None) if resumes else new, applied_controls=resumes)\n")], ["R23"], DL),
    ("R24", "08:00 沒在跑時沿用昨天基準", [(R, "new = replace(new, day=day, baseline=value, mark=self._store.ledger_mark())", "new = replace(new, day=day, baseline=new.baseline if new.baseline is not None else value, mark=self._store.ledger_mark())")], ["R24"], DL),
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
    ("M4", "搬家時把「已停止」弄丟", [(IJ, "(SELECT coalesce(max(id), 0) FROM ledger))\",\n                             [state.day, state.baseline, state.stopped])",
     "(SELECT coalesce(max(id), 0) FROM ledger))\",\n                             [state.day, state.baseline, False])")], ["M4"], TM),
    ("M5", "搬家時蓋掉資料庫已有的記錄（兩道檢查都拿掉）", [(IJ, "                if conn.execute(\"SELECT 1 FROM risk_state WHERE id = 1 FOR UPDATE\").fetchall():\n", "                if False:\n"),
     (IJ, '            if conn.execute("SELECT 1 FROM risk_state WHERE id = 1").fetchall():\n', "            if False:\n"),
     (IJ, "(SELECT coalesce(max(id), 0) FROM ledger))\",\n", "(SELECT coalesce(max(id), 0) FROM ledger)) ON CONFLICT (id) DO UPDATE SET day = EXCLUDED.day, baseline = EXCLUDED.baseline, stopped = EXCLUDED.stopped\",\n")], ["M5"], TM),
    ("M6", "恢復指令直接改記錄，不經指令表", [(RS, "            issue(conn, \"resume\", issued_by=\"resume command\")\n",
     "            db.migrate(conn)\n            conn.execute(\"UPDATE risk_state SET day = NULL, baseline = NULL, stopped = false\")\n")], ["M6"], TM),
    ("M7", "斷線重連後沒有重新拿交易程式鎖", [(E, "            if not db.try_trader_lock(conn):\n", "            if not self._ever_started and not db.try_trader_lock(conn):\n")], ["M7"], TM),
    ("M7", "資料庫斷線時照樣送單（不檢查連線）", [(E, "        if self.conn is None or self.conn.closed or self.conn.broken:\n            raise _ConnectionLost()\n        try:\n            self.conn.execute(\"SELECT 1\")\n        except psycopg.Error as e:\n            raise _ConnectionLost() from e\n", "        return\n"),
     (E, "        except psycopg.Error:\n            self._alive()\n            return Result(order, sent=False, reason=NOT_RECORDED)\n", "        except psycopg.Error:\n            pass\n")], ["M7"], TM),
    ("M8", "拿不到鎖也照樣開始交易", [(E, "            if not db.try_trader_lock(conn):\n", "            if not db.try_trader_lock(conn) and False:\n")], ["M8"], TM),
    ("M9", "等待中的程式只試一次就放棄", [(E, "            if not wait:\n                return False\n", "            if True:\n                return False\n")], ["M9"], TM),
    ("M10", "沒有「啟動中」：還沒啟動就自己開始下單", [(E, "            if not self._ever_started:\n", "            if False:\n")], ["M10"], TM),
    ("M11", "先送出，再記下來", [(E, "            order_log.record_new(self.conn, coid, self.strategy_name, order)\n", "            pass\n"),
     (E, "            exchange_id = self._send(order, coid)\n", "            exchange_id = self._send(order, coid)\n            order_log.record_new(self.conn, coid, self.strategy_name, order)\n")], ["M11"], TM),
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
    ("永遠：先記再送", "先送出，再記下來（同 M11，看隨機情境抓不抓得到）", [(E, "            order_log.record_new(self.conn, coid, self.strategy_name, order)\n", "            pass\n"),
     (E, "            exchange_id = self._send(order, coid)\n", "            exchange_id = self._send(order, coid)\n            order_log.record_new(self.conn, coid, self.strategy_name, order)\n")], ["inv_"], TMI),
    ("絕不：重開解除停止", "啟動時把停止狀態清掉（同 M2）", [(E, "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n",
     "            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)\n            conn.execute(\"UPDATE risk_state SET stopped = false\")\n")], ["inv_"], TMI),
    ("絕不：待查自動重送", "重開時把待查的單再送一次", [(E, "        if pending:\n",
     "        for coid in pending:\n            row = conn.execute(\"SELECT symbol, side, qty FROM orders WHERE client_order_id = %s\", [coid]).fetchone()\n"
     "            from .orders import Side\n            self.exchange.send_order(Order(row[0], Side(row[1]), float(row[2])), coid)\n        if pending:\n")], ["inv_"], TMI),
    # ---- ledger B1-B19 (rules/ledger.md, EP03 part 3-2)
    ("B1", "資料庫不再擋直接改部位", [(D, "    IF NEW.qty IS DISTINCT FROM s THEN\n        RAISE EXCEPTION '部位只能由帳本加出來，不能直接改';\n    END IF;\n    RETURN NEW;", "    RETURN NEW;")], ["B1"], LG),
    ("B2", "手續費記到未分配，不記在下單的策略", [(L, '_add(conn, book, f.fee_asset, fee_leg, "fee", source)', '_add(conn, UNALLOCATED, f.fee_asset, fee_leg, "fee", source)')], ["B2"], LG),
    ("B3", "成交的第一條腿用另一條連線先寫（不在同一個交易裡）", [(L, '        _add(conn, book, base, base_leg, "fill", source)\n        _between_legs()',
     '        with psycopg.connect(db.database_url(), autocommit=True) as other:\n            _add(other, book, base, base_leg, "fill", source)\n        _between_legs()')], ["B3"], LG),
    ("B4", "不檢查成交編號（重複的成交再記一次）", [(L, "        if seen:\n", "        if False:\n"), (D, "    at              timestamptz NOT NULL DEFAULT now(),\n    PRIMARY KEY (symbol, trade_id)\n", "    at              timestamptz NOT NULL DEFAULT now()\n")], ["B4"], LG),
    ("B5", "同編號內容不同時不通知", [(L, "            if seen[0] != (f.client_order_id, f.side.value, qty, price, f.fee_asset, fee):\n", "            if False:\n")], ["B5"], LG),
    ("B6", "帳本可以被改、被刪", [(D, 'APPEND_ONLY_TABLES = ["risk_events", "controls", "order_events", "ledger", "fills"]', 'APPEND_ONLY_TABLES = ["risk_events", "controls", "order_events"]')], ["B6"], LG),
    ("B7", "分配只加給策略，沒從未分配扣", [(L, '    _add(conn, UNALLOCATED, asset, -amount, "allocation", source)\n', "")], ["B7", "B18"], LG),
    ("B8", "每次啟動都記一次起始餘額", [(L, "        if conn.execute(\"SELECT 1 FROM risk_events WHERE kind = '起始餘額' LIMIT 1\").fetchall():\n            return []\n", "")], ["B8"], LG),
    ("B9", "帳本異常時照樣放行買單", [(E, "        if order.side is Side.BUY and self._alarm():", "        if False and self._alarm():")], ["B9", "B10", "B11"], LG),
    ("B9", "帳本異常時連賣單也擋", [(E, "        if order.side is Side.BUY and self._alarm():", "        if self._alarm():")], ["B9"], LG),
    ("B10", "負數消失就自動解除帳本異常", [(L, "        if not found or alarm_raised(conn):\n            return []\n",
     "        if not found:\n            conn.execute(\"UPDATE ledger_alarm SET raised = false WHERE id = 1\")\n            return []\n        if alarm_raised(conn):\n            return []\n")], ["B10"], LG),
    ("B11", "只看整個帳戶有沒有負數，不看各策略", [(L, '"SELECT book, asset, qty FROM strategy_positions WHERE qty < 0 "\n        "UNION ALL SELECT %s', '"SELECT %s')], ["B11", "B9"], LG),
    ("B12", "找不到訂單的成交直接丟掉", [(L, "        book = order[0] if order else UNALLOCATED\n", "        if not order:\n            return lines\n        book = order[0]\n")], ["B12"], LG),
    ("B13", "重開時把已全部成交的單也標成待查", [(OL, 'UNFINISHED = ("NEW", "SENT", "PARTIAL")', 'UNFINISHED = ("NEW", "SENT", "PARTIAL", "FILLED")')], ["B13"], LG),
    ("B14", "啟動時不檢查部位跟帳本對不對得上", [(E, "            lines += ledger.rebuild_positions(conn)  # B14\n", "")], ["B14"], LG),
    ("B15", "每日虧損照舊用外面傳進來的帳戶快照", [(E, "            account = self._ledger_account(account)  # B15", "            account = account  # B15")], ["B15"], LG),
    ("B16", "解除帳本異常的指令被忽略", [(L, "WHERE c.kind IN ('allocate', 'clear_alarm')", "WHERE c.kind IN ('allocate')")], ["B16"], LG),
    ("B17", "還有負數也解除", [(L, "    found = negatives(conn)\n    if found:\n        return [_event(conn, \"仍有負數", "    found = negatives(conn)\n    if False:\n        return [_event(conn, \"仍有負數")], ["B17"], LG),
    ("B18", "同一筆分配指令每次檢查都再分一次", [(L, "    conn.execute(\"INSERT INTO risk_events (kind, detail, control_id) VALUES ('分配', %s, %s)\",\n                 [f\"{asset} {show(amount)} 從 {UNALLOCATED} 分給 {book}\", control_id])\n", "")], ["B18"], LG),
    ("B19", "未分配不夠也照分", [(L, "    if have < amount:\n", "    if False:\n")], ["B19"], LG),
    ("永遠：部位＝帳本", "部位只在新增那一筆時加上數量（同一筆成交多條腿時會算錯）", [(D, "        SELECT NEW.book, NEW.asset, sum(qty) FROM ledger WHERE book = NEW.book AND asset = NEW.asset\n        ON CONFLICT (book, asset) DO UPDATE SET qty = EXCLUDED.qty;",
     "        SELECT NEW.book, NEW.asset, NEW.qty\n        ON CONFLICT (book, asset) DO UPDATE SET qty = strategy_positions.qty + EXCLUDED.qty * 2;"),
     (D, "    IF NEW.qty IS DISTINCT FROM s THEN\n        RAISE EXCEPTION '部位只能由帳本加出來，不能直接改';\n    END IF;\n    RETURN NEW;", "    RETURN NEW;")], ["inv_"], LGI),
    ("絕不：負數時放行買單", "帳本異常時照樣放行買單（同 B9）", [(E, "        if order.side is Side.BUY and self._alarm():", "        if False and self._alarm():")], ["inv_"], LGI),
    ("絕不：異常自己解除", "負數消失就自動解除（同 B10）", [(L, "        if not found or alarm_raised(conn):\n            return []\n",
     "        if not found:\n            conn.execute(\"UPDATE ledger_alarm SET raised = false WHERE id = 1\")\n            return []\n        if alarm_raised(conn):\n            return []\n")], ["inv_"], LGI),
    ("絕不：一筆成交只寫一部分", "成交的第一條腿用另一條連線先寫（同 B3）", [(L, '        _add(conn, book, base, base_leg, "fill", source)\n        _between_legs()',
     '        with psycopg.connect(db.database_url(), autocommit=True) as other:\n            _add(other, book, base, base_leg, "fill", source)\n        _between_legs()')], ["inv_"], LGI),
    ("故障演練：寫到一半被 kill -9", "成交的第一條腿用另一條連線先寫（同 B3，用真程序看）", [(L, '        _add(conn, book, base, base_leg, "fill", source)\n        _between_legs()',
     '        with psycopg.connect(db.database_url(), autocommit=True) as other:\n            _add(other, book, base, base_leg, "fill", source)\n        _between_legs()')], ["drill_killed_in_the_middle"], PDRILL),
    # ---- deposits and withdrawals R26-R32 (rules/daily-loss.md, EP03 part 3-3)
    ("R26", "不管入出金（調整後基準＝當日基準）", [(R, "            adjusted = _adjusted_baseline(new.baseline, self._store.transfers_since(new.mark))\n", "            adjusted = new.baseline\n")], ["R26", "R27", "R29", "inv_"], TR),
    ("R27", "門檻用當日基準算、虧損用調整後基準算（兩個基準混用）", [(R, "reached = _loss_reaches_limit(adjusted, value) if data_ok else None", "reached = (adjusted - value >= DAILY_LOSS_LIMIT * new.baseline) if data_ok else None")], ["R27"], TR),
    ("R28", "只算入金，出金漏算（提款又被當成虧損）", [(ST, "WHERE kind IN ('deposit', 'withdrawal') AND id > %s\", [mark]", "WHERE kind IN ('deposit') AND id > %s\", [mark]")], ["R28", "R26"], TR),
    ("R29", "只算出金，入金漏算（入金蓋掉虧損）", [(ST, "WHERE kind IN ('deposit', 'withdrawal') AND id > %s\", [mark]", "WHERE kind IN ('withdrawal') AND id > %s\", [mark]")], ["R29"], TR),
    ("R30", "記下新基準時沒有記帳本位置（之前的入出金再算一次）", [(R, "new = replace(new, day=day, baseline=value, mark=self._store.ledger_mark())", "new = replace(new, day=day, baseline=value, mark=0)")], ["R30"], TR),
    ("R31", "調整後基準是 0 也照算", [(R, "        if adjusted is None or adjusted <= 0:\n", "        if adjusted is None:\n")], ["R31"], TR),
    ("R32", "分配的策略那一腿記成入金", [(L, '    _add(conn, book, asset, amount, "allocation", source)\n', '    _add(conn, book, asset, amount, "deposit", source)\n')], ["R32"], TR),
    ("R26", "入出金方向弄反（提款當成入金）", [(R, "            return _exact(baseline) + _exact(transfers)\n", "            return _exact(baseline) - _exact(transfers)\n")], ["R26", "R29"], TR),
    # ---- adversarial review of 3-2 / 3-3 (tests/test_review_findings_ep03_32_33.py)
    ("R26", "入出金用今天的價格換算，不是入帳當時的價格（F1、F2）", [(ST, "SELECT coalesce(sum(value_usdt), 0), bool_or(value_usdt IS NULL) FROM ledger \"\n                \"WHERE kind IN ('deposit', 'withdrawal') AND id > %s\", [mark]",
     "SELECT coalesce(sum(qty * CASE WHEN asset = 'USDT' THEN 1 ELSE 45000 END), 0), false FROM ledger \"\n                \"WHERE kind IN ('deposit', 'withdrawal') AND id > %s\", [mark]")], ["R26_F1", "R29_F2"], RV2),
    ("R29", "記錄沒有帳本位置時，從現在開始算（猜）（F3）", [(R, "            data_ok = False\n\n        adjusted = None", "            new = replace(new, mark=self._store.ledger_mark())\n\n        adjusted = None")], ["R29_F3"], RV2),
    ("B19", "看不懂的指令讓整輪當掉（F4）", [(L, "        except Exception as e:  # noqa: BLE001 - bad instruction", "        except ZeroDivisionError as e:  # noqa: BLE001 - bad instruction")], ["B19_F4"], RV2),
    ("B9", "資料庫暫時出錯時，成交回報就丟掉（F5）", [(E, "                self._print([self._quiet_notice(\"回報這一輪記不下來，下一輪再試\", f\"{event!r}：{e!r}\")])\n                break\n",
     "                self._print([self._quiet_notice(\"回報這一輪記不下來，下一輪再試\", f\"{event!r}：{e!r}\")])\n                lines = []\n")], ["B9_F5"], RV2),
    ("B9", "永遠記不進去的成交只通知、不擋買（F5）", [(E, "                lines = ledger.raise_alarm(self.conn, f\"交易所的回報記不進帳本：{event!r}：{e!r}\")\n",
     "                lines = [self._quiet_notice(\"回報記不下來\", repr(e))]\n")], ["B9_F5"], RV2),
    ("B2", "金額用 28 位精度（會四捨五入）（F6）", [(L, "            ctx.prec = 400  # exact", "            ctx.prec = 28  # exact")], ["B2_F6"], RV2),
    # ---- EP04 market data (rules/market-data.md)
    ("K1", "行情好好的也擋買", [(MK, "        if problem is not None:\n            return problem\n", "        return HISTORY_GAP\n")], ["K1_"], KR),
    ("K2", "剛好到門檻就擋（> 改成 >=）", [(MK, "if age > self.max_age:", "if age >= self.max_age:")], ["K2"], KR),
    ("K3", "完全不看價格多舊", [(MK, "if age > self.max_age:", "if False:")], ["K3", "K8"], KR),
    ("K4", "只在有持幣時才檢查價格", [(R, "            if order.side is Side.BUY and self.market_problem(order.symbol, account) is not None:", "            if order.side is Side.BUY and account.positions and self.market_problem(order.symbol, account) is not None:"),
     (E, "        if order.side is Side.BUY and self.gate.market_problem(order.symbol, account) is not None:\n", "        if False:\n")], ["K4"], KR),
    ("K5", "資料不足時連賣出也擋", [(R, "            if order.side is Side.BUY and self.market_problem(", "            if self.market_problem(")], ["K5"], KR),
    ("K6", "用收到的時間，不用交易所的時間", [(FD, 'self.market.on_trade(data["p"], _time(data["T"]))', 'self.market.on_trade(data["p"], datetime.now(timezone.utc))')], ["drill"], KD),
    ("K7", "遲來的舊價格蓋掉新價格", [(MK, "if self._price_time is None or trade_time >= self._price_time or trade_time <= sane < self._price_time:", "if True:")], ["K7"], KR),
    ("K9", "重連間隔不拉長", [(FD, "return min(MAX_DELAY, 2.0 ** min(failures - 1, 10))", "return 1.0")], ["K9"], KR),
    ("K9", "重連間隔沒有上限", [(FD, "return min(MAX_DELAY, 2.0 ** min(failures - 1, 10))", "return 2.0 ** min(failures - 1, 10)")], ["K9"], KR),
    ("K9", "斷線後不重連", [(FD, "                self._stop.wait(wait)\n", "                return\n")], ["drill"], KD),
    ("K10", "不檢查走勢缺口", [(MK, "            return HISTORY_GAP\n        return None\n", "            return None\n        return None\n")], ["K10"], KR),
    ("K10", "只看最後一根 K 棒，中間缺了也當補齊", [(MK, "            self._extend()\n\n    def on_bar", "            self._solid_until = max(self._bars)\n\n    def on_bar")], ["K10"], KR),
    ("K11", "斷線後不補 K 棒", [(FD, "                self.market.add_bars(download_bars(self.rest_host, self.market.symbol, start, now), start=start)\n", "                pass\n")], ["drill"], KD),
    ("K12", "行情恢復時順便解除停止", [(R, "        was_stopped = state.stopped or self._unsaved_stop\n", "        if self.__dict__.pop('_gap', False) and self._held_prices_usable(account):\n            state = replace(state, stopped=False)\n        self._gap = not self._held_prices_usable(account)\n        was_stopped = state.stopped or self._unsaved_stop\n")], ["K12"], KR),
    ("K13", "沒有價格也當作可以", [(MK, "            return NO_PRICE\n", "            return None\n")], ["inv_"], KI),
    ("K14", "正式市場也用 30 秒", [(MK, '"production": timedelta(seconds=10)', '"production": timedelta(seconds=30)')], ["K14", "K3"], KR),
    ("K14", "測試網也用 10 秒", [(MK, '"testnet": timedelta(seconds=30)', '"testnet": timedelta(seconds=10)')], ["K14"], KR),
    ("K15", "時鐘慢了也照用", [(MK, "        if now - made < -CLOCK_TOLERANCE:\n            return CLOCK_WRONG\n", "")], ["K15"], KR),
    ("K15", "差一點點也當時鐘壞了", [(MK, "CLOCK_TOLERANCE = timedelta(seconds=1)", "CLOCK_TOLERANCE = timedelta(seconds=0)")], ["K15"], KR),
    ("08:00", "用過期價格當今天的基準", [(R, "value = _total_value(account) if self._held_prices_usable(account) else None", "value = _total_value(account)")], ["stale_price"], KR),
    ("K3", "送前一張單花掉的時間不算", [(MK, "timedelta(seconds=max(0.0, monotonic() - self.taken))", "timedelta(0)"),
     (MK, "        if symbol in self.received:\n", "        if False:\n")], ["price_that_ages"], KR),
    ("未知", "不知道多舊就放行", [(R, "        if account.market is None:\n            return UNKNOWN\n", "        if account.market is None:\n            return None\n"),
     (R, "return account.market is not None and account.market.price_problem", "return account.market is None or account.market.price_problem")], ["unknown_freshness"], KR),
    ("通知", "每一輪都通知一次", [(E, "if problems and not self._market_bad:", "if problems:")], ["notice_once"], KR),
    ("只看連線", "線還通著就當價格是新的", [(MK, "if age > self.max_age:", "if False:")], ["drill"], KD),
    # ---- adversarial review of EP04 (tests/test_review_findings_ep04.py)
    ("K10", "只靠串流收到一根 K 棒就當齊全（F1）", [(MK, "            self._bars[bar[0]] = tuple(bar)\n", "            self._bars[bar[0]] = tuple(bar)\n            self._solid_until = self._solid_until or bar[0]\n")], ["F1_"], KF),
    ("K15", "時鐘慢了，斷線的舊價格慢慢變「新」（F2）", [(MK, "        if symbol in self.received:\n", "        if False:\n")], ["F2_"], KF),
    ("K3", "記下訂單後不再看一次價格（F3）", [(E, "        if order.side is Side.BUY and self.gate.market_problem(order.symbol, account) is not None:\n", "        if False:\n")], ["F3_"], KF),
    ("K10", "這一輪中途出現的缺口看不到（F4）", [(MK, "now + self._since_snapshot(monotonic) >= self.history_until", "now >= self.history_until")], ["F4_"], KF),
    ("K3", "用過期價格替入金估值（F5）", [(E, "self._book_keeping(self.gate.usable_prices(account))", "self._book_keeping(account.prices)")], ["F5_"], KF),
    ("K15", "啟動時的通知蓋過時鐘警告（F6）", [(E, "        elif CLOCK_WRONG in problems and not self._clock_told:", "        elif False:")], ["F6_"], KF),
    ("K7", "一個離譜的未來時間擋住之後所有價格（F7）", [(MK, " or trade_time <= sane < self._price_time:", ":")], ["F7_"], KF),
    ("K11", "下載慢慢滴也一直等（F9）", [(FD, "            if time.monotonic() > deadline:\n", "            if False:\n")], ["F9_"], KF),
    ("永遠：入出金不改虧損金額", "不管入出金（同 R26，看隨機情境抓不抓得到）", [(R, "            adjusted = _adjusted_baseline(new.baseline, self._store.transfers_since(new.mark))\n", "            adjusted = new.baseline\n")], ["inv_"], TRI),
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
            shutil.copytree(ROOT, WORK, ignore=shutil.ignore_patterns(".git", ".venv", ".breakit*", "__pycache__", ".hypothesis",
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
