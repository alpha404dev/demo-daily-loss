---
name: invariant-fuzzing
description: Turn the "always" and "never" statements of a rule table into property-based tests that throw thousands of random inputs at the code, check that the inputs actually reach the states that matter, prove each property can fail, and shrink any failure to the smallest example. Use for rules about money, limits, balances, permissions or state that must hold for every input, when example tests feel too narrow, or when asked for property-based testing, fuzzing, invariants or "cases I didn't think of".
license: MIT
---

# Invariant fuzzing

Rule rows cover the cases someone thought of. An invariant is a statement that must hold for every input, and a property-based test checks it against thousands of random ones. The idea comes from QuickCheck (Koen Claessen and John Hughes, 2000). In one published project for Volvo Cars, John Hughes's team turned more than 3,000 pages of automotive software specification into QuickCheck models, and the generated tests exposed over 200 issues across vendor implementations (Arts, Hughes et al., "Testing AUTOSAR software with QuickCheck", 2015).

## Steps

1. **Collect invariants** from the table's "Always / never" section. If it is empty, propose some from the rows and confirm them with the user. Good invariants look like:
   - a limit is never exceeded ("position size never above the cap");
   - two records always agree ("sum of fills always equals the position");
   - something never happens after a state change ("no increasing order after the stop");
   - an operation is safe to repeat ("applying the same refund request twice pays once").
2. **Describe the input space**: which values, sequences and timings can vary, and their realistic ranges. Random sequences of actions find more bugs than random single values.
3. **Write one property test per invariant** with the language's library: Hypothesis (Python), fast-check (JavaScript and TypeScript), jqwik (Java), proptest (Rust), rapid or gopter (Go), FsCheck (.NET), QuickCheck (Haskell, Erlang).
4. **Check the inputs reach the states that matter.** A property about "after the stop" proves nothing if the stop almost never triggers. Count how often generated cases reach each key state (the stop triggered, the limit exactly reached, a day rollover) with the library's statistics (`hypothesis.event` or `--hypothesis-show-statistics`, fast-check `fc.statistics`, or a simple counter). If a key state shows up in only a few percent of cases, steer the generator toward it and say so.
5. **Prove each property can fail.** Run it against a deliberately broken version that violates the invariant in the crudest way (the stop never triggers). It must fail. If it passes, fix the generator before trusting any green result. `break-it` records this.
6. **Run with a meaningful budget**, at least several thousand cases locally. Use a fixed seed in CI so failures repeat, and print the seed.
7. **When it fails**, let the library shrink the input to the smallest failing case. Show that case to the user in plain words ("stop triggered at 23:59, buy accepted at 00:01").
8. **Turn every real failure into a decision**: a bug to fix now if it breaks an approved row or invariant, or an open red card if the rules do not say what should happen (see `verified-change`, "Questions that come up mid-loop"). Afterwards, add the shrunk case as a proposed rule row, so it is tested forever by name.

## Output

For the evidence report: each invariant, the number of cases run, the seed, how often the key states were reached, whether the broken version failed it, and either "held" or the shrunk failing case and what happened to it.

## Do not

- Do not weaken the invariant or narrow the input range to get green.
- Do not compute the expected result with the code under test. A property states what must be true, not what the code returns.
