---
name: break-it
description: Prove the tests can catch a real failure by deliberately breaking each behavior and checking that the matching test turns red with a failed check, not a crash (a hand-run mutation test). Use after tests pass, before trusting a green test suite, when tests were written by an AI, or when asked "do these tests actually test anything" or "would the tests notice if this broke".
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
   - block too much (closing is rejected too), for rows that say what must keep working;
   - double or skip a side effect (send twice, never send);
   - use the wrong reference point (account value now instead of at day start).
3. **Break the always/never statements too.** For each invariant, make the crudest version that violates it (the stop never triggers, the limit is ignored). The invariant tests must fail. If they pass, the random inputs never reach the case that matters (see `invariant-fuzzing`).
4. **Run only the tests that should care**: the row's test and the tests for that module. This keeps each break fast. Run the full suite once at the end, not after every break.
5. **Read how the test turned red.**
   - **Caught**: a check failed (an assertion, an expected value did not match).
   - **Not caught**: the tests crashed, errored, hit an import error or timed out. That shows the break was too crude, not that the test watches the behavior. Make a subtler break that keeps the code running, and try again.
   - **Exception: when crashing is the bug.** Some rows protect "decides instead of crashing" (a damaged file, a failed write, a bad price). There the test must assert that a decision comes back and no exception escapes, so a crash shows up as a failed check and counts as caught.
   - **Missed**: everything stayed green.
6. **For every missed break**, ask why:
   - **The test is too weak.** Strengthen it so it catches the break, without changing what the row means. Rerun the break to confirm it is caught. If catching it needs a new example, propose a new row.
   - **Nothing observable changed, even in the full suite.** The code you broke may never run, or may repeat what another line already does. Find out: if it can never run, remove it (the suite must stay green); if some input reaches it, that input is a missing row.
7. **Record each result** and undo the break before the next one.
8. **Clean up.** Confirm the user's code is back to the passing version and the full suite is green.
9. **Rerun after later fixes.** When review or drill fixes change the code, rerun every break. Update breaks whose target code moved, and say how many needed updating.

## Output

| Row | Break made | Test that should catch it | Result |
| --- | --- | --- | --- |
| R5 | `>=` changed to `>` at 3% | test_R5_exactly_3_percent_triggers | caught (assertion failed) |
| R2 | unrealized loss ignored | test_R2_unrealized_loss_counts | missed → test strengthened → caught |
| R4 | closing also rejected | test_R4_closing_allowed_after_stop | caught |
| never-1 | stop never triggers | invariant: no buy after stop | caught |

Add the table to the evidence report, with totals: breaks made, caught, missed and fixed, dead code found. A row with a missed break and no fix is unverified.

## Tooling

When the language has a mutation testing tool (mutmut or cosmic-ray for Python, Stryker for JavaScript and TypeScript, PIT for Java, cargo-mutants for Rust, go-mutesting for Go), it may run after the hand-made breaks for wider coverage, limited to the changed files and their tests. Hand-made breaks still come first because they map to rule rows a person can read.
