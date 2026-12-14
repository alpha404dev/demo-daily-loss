# demo-daily-loss

A tiny spot-trading skeleton (Binance testnet later, no real money) used to try the `trust-ai-code` skills.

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

## Checks

- Every check: `uv run pytest && uv run lint-imports && uv run python tools/break_it.py`
  (needs docker running: the tests start their own throwaway `postgres:17` container and never touch the real database).
