---
name: red-cards
description: Before writing any code, restate the request in your own words and list every decision you would otherwise have to guess, as numbered questions for the user (red cards). Use at the start of a feature or rule change, when a requirement is one vague sentence ("stop trading after a 3% loss", "refund within 30 days", "retry if it fails"), or when the user says "ask me first", "don't assume", or "what do you need to know".
license: MIT
---

# Red cards

A sentence that feels clear to the person who wrote it usually hides several decisions. An agent that does not ask will pick an answer, write clean code for it, and write tests that agree with itself. These questions are called red cards, after the red question cards in Example Mapping (Matt Wynne, 2015).

Reply in the user's language.

## Steps

1. **Restate.** In two to four plain sentences, say what you think the user wants and why. Do not use code terms the user did not use.
2. **Find the guesses.** Go through the request and list every place where two reasonable people could build different behavior. Check these first:
   - **Reference point**: "3%" of what? "30 days" from what event? "Today" starting when, in which time zone?
   - **What counts**: does a pending, open, partial or cancelled item count?
   - **Scope of the action**: does "stop" block everything, or only new actions? Can existing work finish or be undone?
   - **Boundaries**: exactly at the limit, just above, just below. Empty input. Zero. The first and last item.
   - **Recovery**: once triggered, does it reset by itself, on a schedule, or only by a person?
   - **Conflicts**: what if two rules apply at once? Which wins?
   - **Failure**: what if the data is missing, late, duplicated or wrong?
3. **Write each guess as a question** with two or three concrete options and the consequence of each. Number them so the user can answer "1b, 2a".
4. **Mark your default** for each question, labelled as an assumption, so the user can accept it quickly.
5. **Stop and wait.** Do not write code, tests or the rule table until the user answers. Answers go into `rule-table`.

## Output

```
I understand it as: <restatement>

Questions (red cards):
1. <question>
   a) <option> → <consequence>
   b) <option> → <consequence>
   My default: a (assumption)
2. ...
```

## Signs the request is not ready

- More than about eight red cards for one small behavior: suggest splitting it.
- The user cannot answer a card: the rule itself is undecided. Say so; do not pick for them.
