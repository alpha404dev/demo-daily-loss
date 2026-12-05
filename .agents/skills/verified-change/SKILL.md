---
name: verified-change
description: Run one change end to end so a person who does not read code can still trust it - rule table first, tests before code, then layered checks, then an evidence report. Use when asked to build or change behavior "properly", "verified", "so I can trust it", when the user says they cannot read the code, or at the start of any feature, bug fix or refactor that touches money, data or safety. Routes to the other skills in this pack.
license: MIT
---

# Verified change

The human owns the rules and judges the evidence. The agent writes the code and must prove it follows the rules. The human never has to read code.

Reply to the user in the language they write in. Keep file names, test names and commands as they are.

## The loop

Run these steps in order. Steps marked **HUMAN** stop and wait for the user. Do not skip a stop because the answer seems obvious.

1. **Restate and ask.** Use `red-cards`: restate the request in your own words and list every decision you would otherwise guess. **HUMAN** answers.
2. **Rule table.** Use `rule-table` to write or update `rules/<feature>.md`: one row per behavior, each with a concrete example and an expected result. **HUMAN** approves the table. From here on, the table is the spec.
3. **Tier.** Use `risk-tiers` to place the change in tier A, B or C. The tier decides which of steps 6–9 run. If the project has no `rules/tiers.md`, propose one and include it in the step 2 approval.
4. **Tests first.** Use `tests-from-rules`: one test per row, named after the row, expected values copied from the table. Run them. They must fail, for the reason the row describes, before any implementation exists.
5. **Implement.** Write the smallest change that turns the tests green. Never edit a test to make it pass. If a row looks wrong, stop and raise it as a red card (back to step 1).
6. **Break it** (tiers A, B). Use `break-it`: deliberately break each behavior and confirm the matching test goes red.
7. **Invariants** (tier A; B when the table has "never" or "always" rows). Use `invariant-fuzzing`.
8. **Structure rules** (any tier, when a rule says one part must never reach another directly). Use `boundary-guard`.
9. **Adversarial review and fault drill** (tier A always; tier B review only). Use `adversarial-review`, then `fault-drill` when the change talks to something outside the program (a network API, an exchange, a payment provider, a queue, a file system).
10. **Evidence report.** Use `evidence-report`. **HUMAN** reads it and decides: merge, run in a sandbox or paper environment, or send back.

The human acts three times: answer the red cards, approve the table, judge the evidence. None of those needs reading code.

## Rules that hold throughout

- "Done", "fixed", "should work" and "tests pass" are claims, not evidence. Only results someone can rerun count (see `evidence-report`).
- Expected values come from the table, never from running the code under test.
- Tests change only when the table changes, and the table changes only with the human's approval.
- When a gate fails, fix the code or raise a red card. Do not weaken the gate.
- If the project has no test runner, set up the smallest one the language supports before step 4 and say so.

## When to use less

For a one-line change in a tier C component, steps 1, 2, 4, 5 and 10 are enough. Say which steps you skipped and why in the evidence report.
