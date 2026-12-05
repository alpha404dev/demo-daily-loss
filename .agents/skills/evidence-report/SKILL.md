---
name: evidence-report
description: Before saying a change is done, write a short report a non-programmer can judge - every rule row with its test result, every gate that ran, what was found and fixed, and what is still unproven - rating each claim on a five-level evidence ladder and accepting only rerunnable results. Use at the end of any change, when asked "is it done", "can I trust this", "what did you verify", or before merging or going live.
license: MIT
---

# Evidence report

"Done", "fixed", "should work" and "all tests pass" are claims. The person reading this report cannot read the code, so every claim has to come with evidence they could ask someone to rerun.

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

## Report format

```
# Evidence: <feature> (<date>)

Tier: A | B | C
Verdict: ready | ready for sandbox only | not ready

## Rule rows
| Row | Test | Red before code | Green after | Break caught | Level |

## Gates
- Break it: <n> breaks, <n> caught, <n> missed → <what was done>
- Invariants: <invariant> - <cases>, seed <s> - held | failed: <shrunk case>
- Boundary checks: <rule> - violation test failed as expected
- Adversarial review: <reviewer> - <kept> kept, <dropped> dropped
- Fault drill: <scenarios> - all reconciled | <which failed>
- Skipped: <gate> - <reason>

## Found and fixed
- <finding> → <test added> → <fix>

## Still unproven
- <claim> - level <n> - <what would prove it>

## Commands to rerun everything
<one or two commands>
```

## Rules

- Lead with the verdict. If anything in "still unproven" touches a tier A behavior, the verdict cannot be "ready".
- Use the rule row wording, not code terms, so the owner can match each line to what they approved.
- Never hide a skipped gate. Say it was skipped and why.
- Include the command that reruns all tests and gates, so a second person or agent can confirm the report.
