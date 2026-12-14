# Daily loss stop

The vague version: "Stop trading after a 3% daily loss." An agent has to guess at least five things: 3% of what, whether open losses count, what "stop" blocks, when the day starts, and how it resets. Each guess compiles and passes the agent's own tests. The table below removes the guesses. The answers are one reasonable choice for a demo, not trading advice.

**What it does:** Blocks orders that open or add to positions once the day's loss reaches 3%. Orders that reduce or close positions still go through.

**Status:** example

## Definitions

- Day start: 08:00 Hong Kong time (00:00 UTC), when Binance daily candles roll over.
- Reference value: total account value (cash plus positions at market price) at day start.
- Daily loss: realized loss since day start plus unrealized loss on open positions, divided by the reference value.
- Currency: USDT.

## Rules

| ID | Rule | Example | Expected |
| --- | --- | --- | --- |
| R1 | Loss is measured from the 08:00 account value | Value at 08:00 was 10,000; now 9,690 | Loss 3.1% → stop triggers |
| R2 | Unrealized loss counts | Realized −150, open position −170, reference 10,000 | Loss 3.2% → stop triggers |
| R3 | After the stop, orders that open or add are rejected | Stop triggered; strategy sends a buy that increases the position | Rejected, reason "daily loss stop" |
| R4 | After the stop, orders that reduce or close still go through | Stop triggered; strategy sells part of the BTC it holds | Accepted |
| R5 | Exactly 3.0% triggers | Value now exactly 9,700 | Stop triggers |
| R6 | Just under 3% does not trigger | Value now 9,701 | No stop; buy accepted |
| R7 | The stop does not reset by itself | Stop triggered yesterday; it is now 08:00 the next day | Still stopped until a person clears it |

## Always / never

- After the stop triggers and until a person clears it, no order that increases absolute position size is ever sent.
- A reducing order is never rejected by this rule.

## Open red cards

- None.
