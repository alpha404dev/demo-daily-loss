<!-- Translate every heading, label and column name into the owner's language. Keep row IDs (R1, R2, ...) as they are. Delete these comments. -->

# <Feature name>

**What it does:** <one or two sentences in plain words>

**Owner:** <who approves changes to this table>
**Status:** draft | approved on <date>
**Tier:** A | B | C - <one line: what goes wrong if this is wrong>

## Definitions

Every row relies on these. Change them only with the owner's approval.

- <term>: <exact meaning, including units, reference point and time zone>
- <term>: <...>

## Rules

| ID | Rule | Example | Expected |
| --- | --- | --- | --- |
| R1 | | | |
| R2 | | | |
| R3 | | | |

## Always / never

Statements that must hold for every possible input. `invariant-fuzzing` turns each one into a randomized test.

- <e.g. "after the stop triggers, no order that increases the position is ever sent">

## Known limitations

Behavior the owner knowingly accepts. Each one is also a row marked "(known limitation)" with its own test.

- <row ID>: <what happens, and why it is accepted for now, or "none">

## Open red cards

Questions still waiting for the owner. Until answered, the code takes the option that does less and can be undone.

- <card>: <question> - options <a / b> - interim choice <a> - related test <name, marked expected failure>, or "none"

## Proposed rows

Rows suggested during tests, review or drills. Not part of the spec until approved.

| ID | Rule | Example | Expected | Found by |
| --- | --- | --- | --- | --- |

## Later

Real cases left out of this version on purpose.

- <one line each>

## Change log

| Date | Rows | Change | Approved by |
| --- | --- | --- | --- |
