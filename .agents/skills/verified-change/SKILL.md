---
name: verified-change
description: Run one change end to end so a person who does not read code can still trust it - red cards and a small rule table first, tests before code, then layered checks, then a one-screen evidence report. Use when asked to build or change behavior "properly", "verified", "so I can trust it", when the user says they cannot read the code, or at the start of any feature, bug fix or refactor that touches money, data or safety. Routes to the other skills in this pack.
license: MIT
---

# Verified change

The human owns the rules and judges the evidence. The agent writes the code and must prove it follows the rules. The human never has to read code.

Reply to the user in the language they write in. Keep file names, test names and commands as they are.

## The loop

Run these steps in order. Steps marked **HUMAN** stop and wait for the user. Do not skip a stop because the answer seems obvious.

1. **Restate and ask.** Use `red-cards`: restate the request in your own words and list every decision you would otherwise guess. Mark the answers that would widen the scope, and default to the smallest version unless it is less safe. The budget never shortens this step. **HUMAN** answers.
2. **Rule table, tier and check plan.** Use `rule-table` to write or update `rules/<feature>.md`, `risk-tiers` to propose the tier (A, B or C) with one line of reasoning, and `verification-budget` to propose which of steps 5–8 run and how deep, within the user's budget. If the project has no `rules/tiers.md`, propose one. Check that the evidence the tier needs can be reached: tier A needs a sandbox, paper or staging environment, and if none exists yet the plan says so and lists setting it up as its own step. Show the table, the tier and the plan together. **HUMAN** approves all three. From here on, the table is the spec and the plan decides which checks run.
3. **Tests first.** Use `tests-from-rules`: one test per row, named after the row, expected values copied from the table. Run them before implementing. Rows that describe new behavior must fail for the reason the row describes.
4. **Implement.** Write the smallest change that turns the tests green. Never edit a test to make it pass. If an approved row looks wrong or two rows contradict each other, stop and ask now (back to step 1).
5. **Break it** (at least the rows that protect against loss). Use `break-it`: deliberately break each behavior and confirm the matching test goes red.
6. **Invariants** (when the plan includes them). Use `invariant-fuzzing`.
7. **Structure rules** (any tier, when a rule says one part must never reach another directly). Use `boundary-guard`.
8. **Adversarial review and fault drill** (when the plan includes them). Use `adversarial-review`, and `fault-drill` when the change depends on anything outside its own logic: a network service, files, a database, the clock, restarts, or another copy of the program running at the same time. For changes that are mostly about saved state, files or the clock, run the drill first: it finds the same problems more cheaply, and the review then looks for what is left.
9. **Evidence report.** Use `evidence-report`. It opens with a summary of ten lines or fewer, then the open red cards and proposed rows. **HUMAN** reads it, answers the open cards, and decides: merge, run in a sandbox or paper environment, or send back.

The human acts three times: answer the red cards, approve the table, tier and check plan, judge the evidence. None of those needs reading code.

## Scope budget

A one-sentence request can grow into dozens of rows, thousands of lines and an hour of agent time. Every row also costs tests, breaks and review. Keep the first version small and let the human choose to grow it.

- **Default to the narrow option.** In step 1, when an answer would add a whole area of work (saving state across restarts, several accounts, a new screen, a manual override), say so on the card and make the narrower option your default, unless the narrower option is less safe.
- **Row budget.** For one behavior, aim for about 5–12 rows. Past about 15, stop and propose splitting it into a first version and follow-ups, each with its own loop. Rows added mid-loop (proposed rows, interim choices) count too: if they push past about 15, the evidence report recommends moving them into a follow-up change.
- **Later list.** Ideas that come up but are not needed for the approved rows go under "Later" in the rule file, not into the code.
- **Report the cost.** The evidence report states lines changed, wall-clock time and, when the tool shows it, tokens used, planned against actual, so the human can judge whether the checks were worth it.
- **Spend tokens on purpose.** `verification-budget` decides which checks are worth their cost and lists ways to spend less without checking less (load each skill when its step starts; run heavy steps in a fresh agent).

## Questions that come up mid-loop

Writing tests, breaking the code, reviews and drills will raise new questions after step 1. Handle them the same way every time:

1. **Contradiction or wrong approved row:** stop and ask now. The loop cannot continue honestly.
2. **Bug that breaks an approved row or invariant in a case nobody listed:** fix it now, with a failing test first. Write the case as a proposed row so the human can confirm the wording. If the human rejects the row, remove that code and its test.
3. **New decision the table does not cover:** do not decide it yourself, and do not stop the loop for it. Write it under "Open red cards" in the rule file with options and your default. Until the human answers, the code takes the safe direction: the option that does less and can be undone (block rather than allow, keep rather than delete, ask a person rather than act). Say which interim choice you made. If a test encodes the undecided behavior, mark it as a strict expected failure (`tests-from-rules`).
4. **New behavior worth adding:** write it under "Proposed rows". It is not part of the spec until the human approves it.

Open cards and proposed rows are answered together at the next human stop: step 2 if they come up while writing the table, otherwise step 9. An interim choice should need little new code; if it needs a whole new mechanism, ask at once instead.

## Rules that hold throughout

- "Done", "fixed", "should work" and "tests pass" are claims, not evidence. Only results someone can rerun count (see `evidence-report`).
- Expected values come from the table, never from running the code under test.
- Tests change only when the table changes, and the table changes only with the human's approval.
- When a gate fails, fix the code or raise a red card. Do not weaken the gate.
- If the project has no test runner, set up the smallest one the language supports before step 3 and say so.

## When to use less

For a one-line change in a tier C component, steps 1, 2, 3, 4 and 9 are enough. Say which steps you skipped and why in the evidence report.
