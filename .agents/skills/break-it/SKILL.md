---
name: break-it
description: Prove the tests can catch a real failure by deliberately breaking each behavior and checking that the matching test turns red (a hand-run mutation test). Use after tests pass, before trusting a green test suite, when tests were written by an AI, or when asked "do these tests actually test anything" or "would the tests notice if this broke".
license: MIT
---

# Break it

A green test only means something if it would turn red when the behavior breaks. This skill checks that, one rule row at a time. It is a manual form of mutation testing.

## Steps

1. **Work on a throwaway copy.** A scratch branch, a git worktree or a stash you will drop. Never leave a break in the user's code.
2. **For each rule row, make one small break** of the behavior that row protects. Pick the break a real bug would make:
   - flip a comparison (`>=` to `>`) at a threshold;
   - drop a condition (unrealized loss no longer counted);
   - remove a guard (rejection no longer happens);
   - double or skip a side effect (send twice, never send);
   - use the wrong reference point (account value now instead of at day start).
3. **Run the tests.** The test for that row, and only tests that should care, must turn red.
4. **Record the result** and undo the break before the next one.
5. **For every break that stayed green** (a surviving mutant): the test is too weak. Strengthen the test so it catches the break, without changing what the row means. Then rerun the break to confirm red. If catching it would need a new example, propose a new row as a red card.
6. **Clean up.** Confirm the user's code is back to the passing version and the full suite is green.

## Output

| Row | Break made | Test that should catch it | Result |
| --- | --- | --- | --- |
| R5 | `>=` changed to `>` at 3% | test_R5_exactly_3_percent_triggers | red (caught) |
| R2 | unrealized loss ignored | test_R2_unrealized_loss_counts | green (missed) → test strengthened → red |

Add the table to the evidence report. A row with a missed break and no fix is unverified.

## Tooling

When the language has a mutation testing tool (mutmut or cosmic-ray for Python, Stryker for JavaScript and TypeScript, PIT for Java, cargo-mutants for Rust, go-mutesting for Go), it may run after the hand-made breaks for wider coverage. Hand-made breaks still come first because they map to rule rows a person can read.
