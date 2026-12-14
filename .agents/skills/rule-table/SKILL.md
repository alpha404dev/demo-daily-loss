---
name: rule-table
description: Write or update a plain-language rule table (rule | example | expected) that serves as the spec a non-programmer can read and the agent must satisfy, kept small enough to check in one sitting. Use after red-cards are answered, when the user wants a spec they can check without reading code, when turning business or trading rules into requirements, or when someone asks for acceptance criteria, specification by example, or Gherkin-style scenarios.
license: MIT
---

# Rule table

One table per feature, in `rules/<feature>.md`. Each row is one behavior: a rule in plain words, one concrete example, and the expected result. The person who owns the behavior can read every row and say "yes, that is what I mean". Every row later becomes one test with the same ID (`tests-from-rules`).

This is specification by example: Ward Cunningham's FIT tables (2002), Dan North and Chris Matts's Given/When/Then, Gojko Adzic's *Specification by Example* (2011), and Matt Wynne's Example Mapping (2015). Abstract rules hide disagreement; concrete examples expose it.

Reply in the user's language. Write the table in the user's language too, including the template's headings and column names. Keep the row IDs (R1, R2, …) as they are.

## Format

Use `assets/rule-table-template.md`. Columns:

| ID | Rule | Example | Expected |
| --- | --- | --- | --- |
| R1 | one behavior, plain words | concrete input with real numbers, times, states | the observable result |

Above the table: what the feature is, the definitions every row relies on (reference points, time zone, units). Below it: always/never statements, known limitations, open red cards, proposed rows, and a "Later" list.

## Writing good rows

- **One behavior per row.** If the expected column needs "and", consider two rows.
- **Concrete numbers.** "Account was 10,000 at 08:00, now 9,690" beats "loss above the limit". Show the arithmetic when the expected value is computed.
- **Boundaries get their own rows.** Exactly at the limit, and one step either side, whenever the rule has a threshold.
- **Pair every "never" with the case where it would happen.** "Never open a new position after the stop" needs a row where the strategy tries to.
- **Say what still works.** If a rule blocks something, add a row for what it must not block (closing a position, refunding an order, reading data).
- **People's actions must be doable.** If a row says a person resumes, approves or overrides something, the row's example says how (the command, button or file), and that way must exist or be part of this change.
- **Observable results only.** Expected results describe what a user, another system or the database sees, not internal steps.
- **Units and time zones are definitions**, stated once in the header, not guessed per row.
- **Stable IDs.** Never renumber; retire a row by marking it removed so test history stays readable.

## Keep it small

For one behavior, aim for about 5–12 rows. Past about 15, propose splitting into a first version and follow-ups. Cases that are real but not needed now go to "Later" with one line each.

## Known limitations

Sometimes the owner knowingly accepts a behavior that is not ideal, for example "if the record cannot be saved and the program restarts, the stop is forgotten". Do not hide it and do not leave it unwritten. Write it as a row marked **(known limitation)**, with the example and the behavior that actually happens, and list it under "Known limitations". It gets a test like any row, so a later change that alters it is noticed, and the evidence report lists it as unproven safety.

## Ownership

- The human approves the table. Show it to them and wait.
- After approval, the agent may not change a row on its own. A row that looks wrong becomes a red card.
- Before the first approval the whole table is a proposal. Rows you derived yourself (a failure case the answers imply but did not state) go in the table marked "(added by agent, please confirm)".
- After approval, new rows the agent finds useful go under "Proposed rows" until the human approves them.
- When the table changes, list which rows changed so the matching tests can change too.

## Examples

- `references/example-daily-loss.md`: a trading risk rule (stop opening new positions after a daily loss).
- `references/example-refund-policy.md`: an online shop refund rule, to show the same method outside trading.
