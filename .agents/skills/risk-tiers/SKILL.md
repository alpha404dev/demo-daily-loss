---
name: risk-tiers
description: Sort the parts of a project into tiers by one question - if this is wrong, does someone directly lose money, data or safety? - and decide which verification gates each tier must pass before merging. Use when starting a project, when deciding how much testing a change needs, or when verification costs (time, tokens, CI minutes) need to be spent where they matter.
license: MIT
---

# Risk tiers

Not every part deserves every check. Checks cost time and, for AI review, money on every run: one tier A rule with every gate can take an hour of agent time and hundreds of thousands of tokens. Spend them where a bug costs the most.

## The question

For each part of the system: **if this is wrong, does someone directly lose money, data or safety, or does something irreversible happen?**

| Tier | Meaning | Typical parts |
| --- | --- | --- |
| A | Wrong means direct loss or something irreversible | moving money, placing orders, risk limits, writing the ledger or the main database, deleting data, permissions, emergency stop |
| B | Wrong means bad decisions, but a person or a later check can still catch it | market data, strategy or pricing logic, schedulers, reconciliation, imports |
| C | Wrong means something looks wrong | reports, dashboards, formatting, logs |

A single control can sit in a higher tier than its component. A stop button on a tier C dashboard is tier A.

## Gates per tier

This table is what each tier needs for its best verdict. `verification-budget` decides how deep each gate goes. If the user's budget leaves out a gate this table lists, the budget wins, but the verdict says so: "ready for sandbox (reduced: no review, no fault drill)" (see `evidence-report`).

| Gate (skill) | A | B | C |
| --- | --- | --- | --- |
| Red cards and an approved rule table (`red-cards`, `rule-table`) | yes | yes | yes |
| Tests from rules, red before green (`tests-from-rules`) | yes | yes | yes |
| Break it (`break-it`) | yes | rows that protect against loss | optional |
| Invariant fuzzing (`invariant-fuzzing`) | yes, for money, limit and quantity rules | when the budget allows | no |
| Boundary guard (`boundary-guard`) | when a structural rule exists | when a structural rule exists | when a structural rule exists |
| Adversarial review (`adversarial-review`) | once per component, and after large changes | when the budget allows | no |
| Fault drill (`fault-drill`) | when it depends on an outside service, saved state, the clock or restarts | when it depends on an outside service | no |
| Evidence report (`evidence-report`) | yes | yes | short form |
| Sandbox or paper run before real use | yes, for a period agreed in advance | recommended | no |
| Best verdict on local evidence alone (`evidence-report`) | ready for sandbox | ready | ready |

Tier A stops at "ready for sandbox" on purpose: local tests reach evidence level 4 at most, and anything that can directly lose money or data needs level 5 from a sandbox or paper run before it is called ready.

## Steps

1. List the parts of the project (folders, modules or services).
2. Ask the question for each and propose a tier, with one line of reasoning.
3. Show the list to the user and get approval. The user may raise a tier; lowering one needs a reason.
4. Save it as `rules/tiers.md`. Every later change looks up its tier there.
5. A change that touches several parts takes the highest tier among them.
