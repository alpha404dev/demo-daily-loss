---
name: evidence-report
description: Before saying a change is done, write a report a non-programmer can judge - a summary of ten lines or fewer first, then the decisions waiting for them (open red cards, proposed rows), then every rule row with its test result, every gate that ran, what was found and fixed, and what is still unproven - rating each claim on a five-level evidence ladder and accepting only rerunnable results. Use at the end of any change, when asked "is it done", "can I trust this", "what did you verify", or before merging or going live.
license: MIT
---

# Evidence report

"Done", "fixed", "should work" and "all tests pass" are claims. The person reading this report cannot read the code, so every claim has to come with evidence they could ask someone to rerun. The report is also the place where they make decisions, so those come first and the details come last.

Reply in the user's language. Keep test names and commands as they are.

## The evidence ladder

Rate every claim the change depends on:

| Level | Evidence | Counts as proof? |
| --- | --- | --- |
| 1 | Someone said so ("I fixed it") | no |
| 2 | Pointed at the line of code that does it | no |
| 3 | Reasoned step by step why the bad case cannot happen | no |
| 4 | Ran it: a test or script against the real code, output shown | yes |
| 5 | Reproduced it in the running system or a realistic environment (sandbox, paper account, staging) | yes |

Only levels 4 and 5 count. A claim stuck at 1–3 is listed under "unproven", never under "done". Check the real thing: run the feature, read the actual value. A cached result, a file timestamp or "it compiles" is not a check.

Adapted from the evidence levels in the `blast-radius` skill and the `prove-it-works` principle of pstack by poteto (MIT, github.com/cursor/plugins).

## Verdicts

| Verdict | Means |
| --- | --- |
| ready | Every row and gate the tier requires is proven at level 4, and for tier A also at level 5 |
| ready for sandbox | Proven at level 4; next step is a sandbox, paper or staging run for the period agreed in advance |
| not ready | A required row or gate failed, was skipped without approval, or is stuck below level 4 |

Add to the verdict when it applies:

- **(reduced: <gates>)** when the budget left out a gate that `risk-tiers` lists for this tier.
- **(sandbox not set up yet)** when the tier needs a sandbox run that cannot start yet. List setting it up under "Not proven yet".

Open red cards allow "ready for sandbox" only when each one has a tested, safe interim choice. They never allow "ready".

**Tier A can never be "ready" on local evidence alone.** This is deliberate. Tests on a laptop reach level 4 at most; for anything that can directly lose money or data, the best local verdict is "ready for sandbox". It becomes "ready" only after the sandbox or paper run produces level 5 evidence, which is added to this report.

## Report format

The first block must fit on one screen: ten lines or fewer, plain words, no code terms.

```
# Evidence: <feature> (<date>)

Verdict: ready | ready for sandbox | not ready
What changed: <one sentence in the rule table's words>
Tier: A | B | C
Rules: <n>/<n> rows pass; <n> known limitations
Checks: <gates run, e.g. break it 31/31 caught · random tests 6 rules held · review 7 found, 7 handled>
Needs your decision: <n> open red cards, <n> proposed rows (below)
Not proven yet: <n> items (below)
Cost: <lines changed>, <time>, <tokens if known> (planned <budget>)

## Needs your decision
### Open red cards
1. <question> - options <a / b> - interim choice now: <a> - test: <name, strict expected failure>
### Proposed rows
| ID | Rule | Example | Expected | Found by |

## Not proven yet
- <claim> - level <n> - <what would prove it>
- <known limitation row> - accepted by owner on <date>

## Details

### Rule rows
| Row | Test | Before code | After code | Break caught | Level |

### Gates
- Break it: <n> breaks, <n> caught, <n> missed → <what was done>; dead code found: <n>
- Invariants: <invariant> - <cases>, seed <s>, key state reached <n>% - broken version failed: yes/no - held | failed: <shrunk case>
- Boundary checks: <rule> - violation test failed as expected
- Adversarial review: <reviewer> - <kept> kept, <dropped> dropped
- Fault drill: <scenarios> - all reconciled | <which failed>
- Skipped: <gate> - <reason, e.g. left out of the budget plan>

### Budget
| Step | Planned | Actual |

### Found and fixed
- <finding> → <test added> → <fix>

### Commands to rerun everything
<one or two commands>
```

## Rules

- Save the report as `evidence/<feature>.md` (or wherever the project keeps such records), commit it with the change, and show it to the user.
- Lead with the verdict, and keep the summary to ten lines or fewer. Everything else goes below it.
- If anything under "Not proven yet" touches a tier A behavior, or any open red card is unanswered, the verdict cannot be "ready".
- Use the rule row wording, not code terms, so the owner can match each line to what they approved.
- Never hide a skipped gate. Say it was skipped and why.
- Include the command that reruns all tests and gates, so a second person or agent can confirm the report.
