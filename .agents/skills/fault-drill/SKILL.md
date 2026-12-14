---
name: fault-drill
description: Make the things a program depends on misbehave on purpose - a fake outside service (exchange, payment provider, API, queue) that times out, disconnects or sends duplicates; files and databases that fail to write, get cut off halfway, corrupted or deleted; clocks that jump; restarts and two copies running at once - run the whole flow, and check the final state still adds up. Use when code depends on a network service, saves state, or must survive restarts, before going live with anything that moves money or data, or when asked for chaos testing, failure injection, or "what happens if it goes down".
license: MIT
---

# Fault drill

The world around a program fails in messy ways that unit tests rarely reach. A fault drill swaps each dependency for a version that fails on purpose, runs a realistic session end to end, and checks that the program's records match reality at the end.

## Steps

1. **List what the change depends on** and, for each, the failures that actually happen. Start with these:
   - **Network services** (exchange, payment provider, third-party API, queue):
     - no response, or a response after the caller gave up (did the request go through or not?);
     - connection drops mid-session, then comes back;
     - the same message delivered twice, or out of order;
     - partial results (an order partly filled, a page of results missing);
     - errors worth retrying vs errors that are not;
     - stale data that looks fresh.
   - **Files and databases**:
     - a write fails (no permission, disk full);
     - the program dies halfway through a write, leaving a half-written file or record;
     - the saved data is corrupted, edited by hand, or deleted;
     - two copies of the program write at the same time;
     - a lock is left behind by a copy that died.
   - **Time**:
     - the clock jumps backwards or forwards;
     - a day, month or daylight-saving boundary passes mid-session;
     - the program sleeps or pauses for a long time.
   - **The program itself**:
     - it is killed and restarted at the worst moment (after sending, before recording);
     - it starts with no saved state, or with state from an older version.
2. **Write the fakes** with the same interface as the real thing: a fake service that keeps its own record of what it received and did, a file system or database wrapper that can fail a chosen write, a clock the test controls. Each can inject a failure at a chosen moment or at random with a fixed seed.
3. **Write drill scenarios**: a realistic session (a trading day replay, a day of orders, a batch of webhooks) with failures injected. Each scenario states what must be true at the end, taken from the rule table and its invariants, for example "the program's position equals the fake exchange's position", "every paid order has exactly one refund or none", "after a restart, the stop is still on".
4. **Run the drills.** For each failure, check the program did the safe thing the rules require (stopped, retried safely, asked a person) and that the final records reconcile.
5. **Turn every surprise into a decision**: fix it now if it breaks an approved row or invariant; otherwise record an open red card or a proposed row (see `verified-change`, "Questions that come up mid-loop"). A failure the owner decides to accept becomes a known-limitation row.
6. **Keep the drills in the test suite** so they run on every change to code that touches those dependencies.

## Output

| Scenario | Failures injected | Seed | End check | Result |
| --- | --- | --- | --- | --- |
| order timeout then late fill | timeout at order 3, fill arrives 5 s later | 42 | positions match; one order only | passed |
| crash during save, then restart | process killed after stop, before save completes | 7 | stop still on after restart | failed → red card 4 |

## Do not

- Do not run drills against a real production service, real money or real user data. Use the fakes, a temporary folder, or the provider's own test environment.
- Do not make a fake kinder than the real thing to get green.
