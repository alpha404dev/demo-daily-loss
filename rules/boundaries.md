# 結構規則

| 規則 | 由誰把關 | 指令 | 故意違規的測試 |
| --- | --- | --- | --- |
| 策略絕不直接碰交易所（也不能碰下單流程），每張單都要先過風控 | import-linter 規則 "strategy never reaches the exchange (orders go through the risk gate)" | `uv run lint-imports` | `tests/test_boundaries.py::test_boundary_check_catches_a_deliberate_violation`（策略加一行碰交易所 → 檢查失敗並點名這條規則） |
| 只有下單流程（engine）可以用交易所連線 | import-linter 規則 "only the engine may use the exchange client" | `uv run lint-imports` | 同上（風控、恢復指令各加一行碰交易所 → 失敗並點名） |
| 策略絕不碰資料庫（記錄、訂單、帳本），只交出想下的單（EP03） | import-linter 規則 "strategy never touches the database (records, orders, ledger)"（連 psycopg 也禁止） | `uv run lint-imports` | 同上（策略加一行 `from . import db`、`import psycopg`、`from .order_log import record_new` → 失敗並點名） |
| 新增的程式檔一定要納入上面那條規則 | `tests/test_boundaries.py::test_every_module_is_covered_by_the_exchange_contract` | `uv run pytest` | — |

「每張單先記進資料庫才送出」也是行為：由 `tests/test_trader_memory_rules.py::test_M11_*`、`tests/test_trader_memory_invariants.py` 和故意弄壞「先送出，再記下來」來證明。

「下單一定先問過風控」這件事本身是行為，不是結構：由 `tests/test_daily_loss_invariants.py::test_engine_never_sends_a_buy_the_rule_forbids` 和故意弄壞「引擎不經風控直接送單」來證明。

以上全部都在 `uv run pytest` 裡自動執行。
