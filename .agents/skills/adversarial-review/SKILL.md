---
name: adversarial-review
description: Have a different reviewer (another model, or a fresh agent with no memory of writing the code) try to break a change, and keep only findings proven by a command that reproduces the failure. Use before merging high-risk changes, when the same model wrote both code and tests, or when asked for adversarial review, red team, "try to break this", or a second opinion that is not just opinions.
license: MIT
---

# Adversarial review

The model that wrote the code and the tests shares their blind spots. A second reviewer tries to break the change. Opinions are cheap and often wrong, so a finding counts only when it comes with a command that shows the failure.

## Steps

1. **Pick the reviewer.** Best: a model from a different provider. Next: a different model from the same provider. Minimum: a fresh agent or session that did not write the change. Say which one you used.
2. **Give it the rule table, the diff and this brief**, and nothing about how the author reasoned:

   > Break this change. The rule table is the spec. For each problem you find, give: a title, the rule row or invariant it breaks, the exact command or test that shows it, the output it printed, and the output the rule requires. Leave out anything you could not show with a run.

3. **Rerun every finding yourself.** Keep it only if the output shows the failure and the failure breaks a rule row, an invariant or the stated intent. Drop the rest and count them.
4. **Merge findings with the same root cause.**
5. **For each kept finding**, decide what it is: a bug that breaks an approved row or invariant (fix it now), or a question the rules do not answer (record an open red card or a proposed row; see `verified-change`, "Questions that come up mid-loop"). For a fix, add a failing test named after the rule row first, then fix the code.
6. **Confirm the fix with the reviewer's evidence.** Rerun the reviewer's command; it must no longer show the failure. Sometimes the command cannot run unchanged after the fix (for example, it raced two writers and now waits on the new lock forever). Then rewrite it as an equivalent test that checks the same outcome against the new code, with a time limit, and keep that test in the suite. Say that you rewrote it.
7. **Do not let the reviewer change the code or the rule table.** It reports; the author fixes; the human decides on table changes.

## Output

- Reviewer used.
- Kept findings: title, row, command, output before fix, output after fix (or the equivalent test, if the command was rewritten).
- Findings that became open red cards or proposed rows.
- Dropped: how many, and the main reasons (could not reproduce, not a rule violation, duplicate).

## Cost control

Reviews cost tokens every time they run. Run them on tier A changes always, tier B when the change is large, and skip tier C (see `risk-tiers`). Running several reviewers in parallel multiplies the cost; start with one.

Adapted from the `interrogate` skill in pstack by poteto (MIT, github.com/cursor/plugins).
