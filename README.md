# demo-daily-loss

A tiny spot-trading skeleton used to try the `trust-ai-code` skills. It reads live prices; orders go to a simulated exchange only, no real money.

Flow: strategy → risk gate → order log → exchange. The strategy must never talk to the exchange or the database directly.

## Memory (EP03)

Rules: `rules/trader-memory.md`. Everything the trading program must remember lives in PostgreSQL 17:

- Start the database: `docker compose up -d` (data in the docker volume `tradebot-pgdata`, port 55432 on 127.0.0.1 only).
  Programs find it through `DATABASE_URL` (default `postgresql://tradebot:tradebot-local@127.0.0.1:55432/tradebot`).
- Only one trading program at a time: a second one waits and prints `另一個交易程式還在跑，等待中` every 5 seconds.
- Every order is written to the database before it is sent; after a restart, unfinished orders are marked `UNKNOWN` (待查).
  Checking them at the exchange comes in EP07 — **do this before connecting to the Binance testnet.**
- Moving an old record file in, once: `uv run python -m tradebot.import_json state/daily_loss.json`.

## Daily loss limit

Rules: `rules/daily-loss.md` (approved by the owner). Buys stop once today's total value is 3% or more below
the value at 08:00 Taiwan time (00:00 UTC); sells keep working; only a person can resume.

- First use and every resume: `uv run python -m tradebot.resume`. It adds a resume instruction to the database;
  the trading program applies it at its next check.

## Market data (EP04)

Rules: `rules/market-data.md`. Live BTC prices come from Binance's public streams (no key). Buys stop when the last
trade is older than 10 seconds (production) or 30 seconds (testnet), or while price history has a gap; sells keep working;
it recovers by itself. The host clock must be synchronised (NTP). **Orders still go to a simulated exchange only.**

- Watch it with a deliberate cut of the line: `uv run python tools/demo_market.py` (needs docker and internet).
- With and without the age check, side by side: `uv run python tools/compare_frozen.py`.
- What was tested, and what was not: `verification/ep04-report.md`.
- Known stopgap, to fix before real money: a loss that happens while the line is down across 08:00 counts for neither day.

## Checks

- Every check: `uv run pytest && uv run lint-imports && uv run python tools/break_it.py`
  (every break in parallel: `tools/run_breaks.sh OUTDIR`; needs docker running: the tests start their own throwaway `postgres:17` container and never touch the real database).
