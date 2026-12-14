---
name: tests-from-rules
description: Turn an approved rule table into one test per row, named after the row, with expected values copied from the table, and prove each new behavior's test fails before the code exists. Use after rule-table is approved and before implementing, when asked for test-first or TDD from a spec, or when tests must be traceable to requirements a non-programmer wrote.
license: MIT
---

# Tests from rules

The rule table is the answer key the human wrote. Tests are how the agent shows it answered every question. A test whose expected value came from running the code is the code grading itself, so it proves nothing.

## Steps

1. **Read the approved table** in `rules/<feature>.md`. If it is not approved, stop and use `rule-table`.
2. **One test per row.** Name each test with the row ID and a short description in the language of the code base (usually English, even when the table is not), e.g. `test_R3_closing_allowed_after_stop`. A reader must be able to match tests to rows by ID without reading test bodies.
3. **Copy expected values from the table.** Literal numbers and outcomes, not values computed by calling the code under test or a helper that shares its logic. When the row shows arithmetic, the test may repeat that arithmetic on the table's numbers.
4. **Drive the code through its public interface** with the row's example input, and assert what the row says a user or another system would observe. Do not assert on private helpers or call order.
5. **Make failures meaningful.** If the public interface does not exist yet, you may add it as an empty shell (a function or class that returns a neutral value, such as "allow" or an empty list) so tests fail on a wrong result rather than an import error or crash. A shell with no behavior is not implementation.
6. **Run before implementing** and sort every test into one of these:
   - **Failed for the row's reason** (wrong result, behavior missing): correct. This is required for every row that describes new behavior. It also counts when the test fails because a behavior the row depends on is still missing ("sells are still allowed after the stop" fails because nothing stops yet).
   - **Failed for another reason** (typo, import error, missing fixture, crash): fix the test setup and run again.
   - **Passed already**: allowed only in two cases. Rows that say what must keep working, when the old code already does it ("closing is still allowed after the stop" while the old code allows everything). And rows whose expected result happens to be the neutral value the shell returns (an "allowed" row on a shell that allows everything). Mark it "passed before code" and prove it with `break-it` instead. Any other test that passes before the behavior exists is testing nothing: rewrite it.
7. **Implement** the smallest change that turns the tests green.
8. **Write the coverage map** into the evidence (see `evidence-report`):

| Row | Test | Before code | After code |
| --- | --- | --- | --- |
| R1 | test_R1_... | failed: expected stop, got none | passed |
| R4 | test_R4_... | passed before code (keeps working) → proven by break-it | passed |

Every row needs a test. If a row cannot be tested automatically, say why and how it will be checked instead.

## Undecided behavior

When an open red card affects what a test should expect:

- **The interim choice** (the safe option the code does for now) gets an ordinary test with the card in its name, e.g. `test_R7_card3_interim_buy_blocked_when_record_unwritable`. It passes, and it stops the interim behavior from changing by accident.
- **The other option**, when the card should stay visible in every test run, gets a test marked as a **strict expected failure** that names the card: `@pytest.mark.xfail(strict=True, reason="card 3, option b")` in pytest, `test.failing` in Jest, `test.fails` in Vitest, or the closest equivalent. It fails today because the code does the interim choice. If someone changes the behavior without an answer, it unexpectedly passes and the run turns red.
- **When the human answers**, keep the test for the chosen option as an ordinary test and delete the other.

List every test tied to a card in the evidence report.

Known-limitation rows (see `rule-table`) get ordinary tests that lock the accepted behavior.

## Hard rules

- **Never edit a test to make it pass.** Tests change only when the table changes, and the table changes only with the human's approval. If the code cannot satisfy a row, or a row looks wrong, stop and raise a red card.
- **Never delete or skip a failing test** to get green. Never special-case the test input in the code (returning the expected value when the input matches the example). That is the exact failure AI coding models have been documented doing under pressure; see Anthropic's Claude 3.7 Sonnet system card, section 6, "Excessive Focus on Passing Tests".
- Keep the full test run fast enough to run on every change. Mark slow tests and say so.

## Tooling

Use the project's existing test runner. If there is none, add the standard one for the language (pytest, Vitest or Jest, `go test`, JUnit, cargo test) with the least configuration, and tell the user.
