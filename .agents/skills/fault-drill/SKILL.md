---
name: fault-drill
description: Build a fake version of an outside service (exchange, payment provider, third-party API, queue) that misbehaves on purpose - timeouts, disconnects, duplicate or out-of-order messages, partial results - run the whole flow against it, and check the final state still adds up. Use when code depends on a network service, before going live with anything that moves money or data, or when asked for chaos testing, failure injection, or "what happens if the API goes down".
license: MIT
---

# Fault drill

Real services fail in messy ways that unit tests rarely reach. A fault drill swaps the real service for a fake that fails on purpose, runs a realistic session end to end, and checks that the program's records match the fake service's records at the end.

## Steps

1. **List the outside services** the change talks to, and for each, the failures that actually happen. Start with these:
   - no response, or a response after the caller gave up (did the request go through or not?);
   - connection drops mid-session, then comes back;
   - the same message delivered twice;
   - messages arriving out of order;
   - partial results (an order partly filled, a page of results missing);
   - errors that are worth retrying vs errors that are not;
   - stale data that looks fresh.
2. **Write the fake** with the same interface as the real client. It keeps its own record of what it received and did, and can be told to inject each failure at a chosen moment or at random with a fixed seed.
3. **Write drill scenarios**: a realistic session (a trading day replay, a day of orders, a batch of webhooks) with failures injected. Each scenario states what must be true at the end, taken from the rule table and its invariants, for example "the program's position equals the fake exchange's position", "every paid order has exactly one refund or none".
4. **Run the drills.** For each failure, check the program did the safe thing the rules require (stopped, retried safely, asked a person) and that the final records reconcile.
5. **Turn every surprise into a red card** or a new rule row, then fix.
6. **Keep the drills in the test suite** so they run on every change to code that talks to the service.

## Output

| Scenario | Failures injected | Seed | End check | Result |
| --- | --- | --- | --- | --- |
| order timeout then late fill | timeout at order 3, fill arrives 5 s later | 42 | positions match; one order only | passed |

## Do not

- Do not run drills against a real production service or real money. Use the fake, or the provider's own test environment.
- Do not make the fake kinder than the real service to get green.
