---
name: tests-from-rules
description: Turn an approved rule table into one test per row, named after the row, with expected values copied from the table, and prove each test fails before the code exists. Use after rule-table is approved and before implementing, when asked for test-first or TDD from a spec, or when tests must be traceable to requirements a non-programmer wrote.
license: MIT
---

# Tests from rules

The rule table is the answer key the human wrote. Tests are how the agent shows it answered every question. A test whose expected value came from running the code is the code grading itself, so it proves nothing.

## Steps

1. **Read the approved table** in `rules/<feature>.md`. If it is not approved, stop and use `rule-table`.
2. **One test per row.** Name each test with the row ID and the rule in words, e.g. `test_R3_after_stop_orders_that_add_are_rejected`. A reader must be able to match tests to rows without reading test bodies.
3. **Copy expected values from the table.** Literal numbers and outcomes, not values computed by calling the code under test or a helper that shares its logic. When the row shows arithmetic, the test may repeat that arithmetic on the table's numbers.
4. **Drive the code through its public interface** with the row's example input, and assert what the row says a user or another system would observe. Do not assert on private helpers or call order.
5. **Run before implementing.** Every new test must fail, and fail for the reason the row describes (wrong result or missing behavior), not because of a typo, import error or missing fixture. Fix the test setup until the failure is the right one. A test that passes before the behavior exists is testing nothing: rewrite it.
6. **Implement** the smallest change that turns the tests green.
7. **Write the coverage map** into the evidence (see `evidence-report`):

| Row | Test | Before code | After code |
| --- | --- | --- | --- |
| R1 | test_R1_... | failed: expected stop, got none | passed |

Every row needs a test. If a row cannot be tested automatically, say why and how it will be checked instead.

## Hard rules

- **Never edit a test to make it pass.** Tests change only when the table changes, and the table changes only with the human's approval. If the code cannot satisfy a row, or a row looks wrong, stop and raise a red card.
- **Never delete or skip a failing test** to get green. Never special-case the test input in the code (returning the expected value when the input matches the example). That is the exact failure AI coding models have been documented doing under pressure; see Anthropic's Claude 3.7 Sonnet system card, section 6, "Excessive Focus on Passing Tests".
- Keep the full test run fast enough to run on every change. Mark slow tests and say so.

## Tooling

Use the project's existing test runner. If there is none, add the standard one for the language (pytest, Vitest or Jest, `go test`, JUnit, cargo test) with the least configuration, and tell the user.
