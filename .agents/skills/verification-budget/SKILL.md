---
name: verification-budget
description: Decide which verification steps a change gets, and how deep each goes, when tokens, time or money are limited - always the cheap high-value base kit, then spend the rest where a bug would cost most. Covers this pack's skills and, when installed, pstack's (in-your-own-words, tdd, blast-radius, interrogate, create-formal-verification-skill, arena, swarm). Use at step 2 of verified-change, when the user names a budget ("keep it cheap", "under 1M tokens", "go all out"), when a run is getting expensive, or when asked which checks are worth it.
license: MIT
---

# Verification budget

Every check is paid for in tokens and time. Spend them where a bug would cost the most, not wherever a skill happens to exist. A small budget changes how much gets proven, never what gets claimed: anything not checked is reported as unproven.

Reply in the user's language.

## 1. Get the budget

If the user has not given one, offer three sizes and recommend one from the tier (see `risk-tiers`):

| Size | What runs | Rough cost, as a share of running every step |
| --- | --- | --- |
| Lean | the base kit (section 4) and a short evidence report | about a fifth to a third |
| Standard | Lean, plus the extra checks the tier needs, each kept narrow | about half to two thirds |
| Thorough | every step that applies, several reviewers, formal checks for the riskiest protocol | all of it, or more |

What each size means for each tier:

| | Tier A | Tier B | Tier C |
| --- | --- | --- | --- |
| Lean | base kit; every other gate `risk-tiers` lists is reported as left out, and the verdict says "reduced" | base kit | red cards, rule table, tests |
| Standard | every gate `risk-tiers` lists, each run once and narrow: one to three invariants, one reviewer in a fresh agent, drills only for failures that can happen in this deployment | base kit, plus invariant fuzzing for money or limit rows and one review for large changes | same as Lean |
| Thorough | Standard, plus several reviewers, formal verification of the riskiest protocol, wider drills | same as Standard for tier A | same as Lean |

The budget never shortens red cards or the rule table. They are the cheapest steps and catch the most common failure.

Recommend Lean for tier C, Lean or Standard for tier B, Standard for tier A, and Thorough only for the one or two components where a bug is most expensive. A cap the user sets always wins. If the cap is below what the tier requires, say so, run what fits, and let the verdict show the gap; do not skip quietly.

Measure in tokens when the tool shows them, otherwise in agent turns or minutes. Say which unit you use. As a guide for agents that cannot see tokens, one tier A rule took about 86 turns with every step, about 61 on Standard and about 23 on Lean.

## 2. Cost guide

Measured on one tier A rule with every step run in a single agent (one run, 86 agent turns; treat the shares as a starting estimate and replace them with your own measurements):

| Step | Share of the full run | Why it cost that much |
| --- | --- | --- |
| Red cards | 6% | mostly reading the skills and the project at the start |
| Rule table and tier | 11% | writing and revising rows after answers |
| Tests first, then code | 5% | |
| Break it | 6% | |
| Invariant fuzzing | 20% | 22 rounds of tuning generators |
| Boundary guard | 3% | one-time setup |
| Adversarial review and fixes | 26% | reading the review, reproducing and fixing 7 findings |
| Fault drill | 11% | |
| Evidence report | 12% | |

The same rule, run once at each size (tier A, one Opus agent, a Sonnet reviewer where the plan had one):

| Run | Cost (input-token equivalent) | Agent turns | Time | What it found that the smaller run missed |
| --- | --- | --- | --- | --- |
| Every step | about 3.4 million | 86 + 14 reviewer | about 56 min | |
| Standard | about 2.0 million | 61 + 11 reviewer | about 24 min | a full disk blocked even sells; a damaged record crashed the program; a clock jumping back reset the day's start value; an exact-3% case missed by rounding |
| Lean | about 0.7 million | 23 | about 10 min | |

Red cards and the rule table cost about the same at every size (about 0.33 million). The difference is all in the later checks. Lean caught every misread rule and every weak test; what it missed were failures of the world around the code.

Two things drive cost more than any single step:

- **Context length.** Every turn rereads the whole conversation. By the last step the conversation was three times longer than at the first, so the same work cost about three times more. Late, heavy steps are the most expensive place to be in a long conversation.
- **Multipliers.** A panel of N reviewers, N parallel attempts (pstack `arena`) or N workers (pstack `swarm`) costs about N times one.

## 3. What each step buys

| Step | Catches | Worth it when | Keep it cheap by |
| --- | --- | --- | --- |
| `red-cards` (pstack `in-your-own-words` is a lighter restate-only version) | the agent misreading the request: the most common failure when the owner cannot read code | always | about eight cards; split bigger requests |
| `rule-table` | disagreement hidden in vague rules | always | about 5–12 rows; extra cases go to "Later" |
| `tests-from-rules` (pstack `tdd` for a bug outside any rule table) | code not doing what a row says | always | testing through the public interface only |
| `break-it` | tests that test nothing, dead code | always for rows that protect against loss | one break per row; run only nearby tests |
| `boundary-guard` | one part reaching another directly | once per structural rule, then nearly free | reusing the existing check |
| `invariant-fuzzing` | inputs nobody listed: rounding, sequences, edge arithmetic | money, limits, quantities, permissions | one to three invariants; a few thousand cases; prove the generator with one crude break instead of long tuning |
| `adversarial-review` (pstack `interrogate`) | blind spots shared by the author model: concurrency, corrupted saved state, broken recovery | once per tier A component, or after a large change | one reviewer in a fresh agent, given only the rule file, the diff and commands |
| pstack `blast-radius` | a small edit breaking something elsewhere | a small change to shared or tier A code that does not justify a full review | |
| `fault-drill` | dependencies failing: network, files, clock, restarts | anything that talks to an outside service or keeps state | only the failures that can happen in this deployment (one process: skip two copies running at once) |
| pstack `create-formal-verification-skill` | race, retry and state-machine bugs that tests and random inputs cannot reach | the one or two protocols where one bad ordering is a disaster ("an order is sent exactly once") | one property; rechecks are cheap after the first build |
| pstack `arena`, `swarm` | weak designs, uneven coverage across many parts | Thorough only, when the design is uncertain or the work is wide | |
| Sandbox, paper or staging run | real-world behavior no local test reaches: limits, formats, rate limits, reconnects | tier A before any real use, whatever the budget | costs calendar time, few tokens |
| Limits outside the program (small funds, no withdrawal permission, account caps, backups) | caps the worst case even if all the code is wrong | always recommend | zero tokens |

## 4. Allocate

1. **Check the evidence can be reached.** Tier A ends in a sandbox, paper or staging run. If that environment does not exist yet, say so in the plan and list setting it up as its own step; do not plan around it silently.
2. **Base kit, at every budget:** red cards, rule table, tests red before green, and break-it on the rows that protect against loss. If the budget cannot fit the base kit, cut scope (fewer rows, split the request), not these checks.
3. **List the remaining steps that apply**, each with an estimated cost from section 2 and the failure it would catch from section 3.
4. **Rank them** by (cost if that failure happens × chance it happens in this deployment) ÷ cost of the check. Tier A components first.
5. **Fill the budget in rank order**, keeping about 15% in reserve for fixing what the checks find and writing the report.
6. **Show the plan** as a small table (step, depth, estimated cost, what it covers, what is left out) together with the rule table and tier, for the human to approve in one go.

## 5. While running

- Note the spend after each step.
- If a step is heading past 1.5 times its estimate, stop that step, say what it has found so far, and ask whether to continue or move the budget elsewhere.
- Rerun an expensive step only when the code or rules it covers have changed since its last evidence. Otherwise rerun the tests and reuse the earlier result, citing it.

## 6. Spend less without checking less

- Load each skill file when its step starts, not all at the beginning.
- Run the heavy steps (fuzzing, review, drill) in a fresh agent that gets only the rule file, the diff and the commands to run, and returns a short summary.
- During break-it, run only the tests for the area being broken; run the full suite once at the end.
- Use a cheaper model for mechanical work (writing fakes, applying breaks, running drills) and the strongest available model, ideally from a different provider, for review.
- Stop tuning a generator or a drill as soon as break-it shows it catches a crude break.
- For changes that are mostly about saved state, files or the clock, run the fault drill before the review. The two find many of the same problems, and the drill is cheaper.

## 7. Report

The evidence report states the budget, the planned and actual spend per step, and every step that was not run, listed under "Not proven yet" with what it would have covered. A budget never turns an unrun check into a passed one.

## When pstack's defaults differ

- pstack's `never-block-on-the-human` principle says to proceed and let the human correct afterwards. In this pack the three human stops (red cards, rule table and tier, evidence) still stop and wait.
- pstack's `tdd` skips a test when the test path is expensive. Rows in an approved rule table always get tests; `tdd`'s judgment applies to bug fixes outside a rule table.
- pstack routes heavy work to its own model settings (`setup-pstack`). Those settings decide which model runs a step; this skill decides whether the step runs at all.
