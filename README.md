# demo-daily-loss

A tiny spot-trading skeleton (Binance testnet later, no real money) used to try the `trust-ai-code` skills.

Flow: strategy → risk gate → exchange. The strategy must never talk to the exchange directly.

## Daily loss limit

Rules: `rules/daily-loss.md` (approved by the owner). Buys stop once today's total value is 3% or more below
the value at 08:00 Taiwan time (00:00 UTC); sells keep working; only a person can resume.

- First use and every resume: `uv run python -m tradebot.resume [record-file]` (default `state/daily_loss.json`).
  The bot must use the same record file: `RiskGate(JsonFileStateStore("state/daily_loss.json"))`.
- Run every check: `uv run pytest && uv run lint-imports && uv run python tools/break_it.py`
