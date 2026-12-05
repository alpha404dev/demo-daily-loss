---
name: invariant-fuzzing
description: Turn the "always" and "never" statements of a rule table into property-based tests that throw thousands of random inputs at the code, then shrink any failure to the smallest example. Use for rules about money, limits, balances, permissions or state that must hold for every input, when example tests feel too narrow, or when asked for property-based testing, fuzzing, invariants or "cases I didn't think of".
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
4. **Run with a meaningful budget**, at least several thousand cases locally. Use a fixed seed in CI so failures repeat, and print the seed.
5. **When it fails**, let the library shrink the input to the smallest failing case. Show that case to the user in plain words ("stop triggered at 23:59, buy accepted at 00:01").
6. **Turn every real failure into a red card**: it is either a bug to fix or a missing rule row. After the decision, add the shrunk case as a new rule row with an example, so it is tested forever by name.

## Output

For the evidence report: each invariant, the number of cases run, the seed, and either "held" or the shrunk failing case and what happened to it.

## Do not

- Do not weaken the invariant or narrow the input range to get green.
- Do not compute the expected result with the code under test. A property states what must be true, not what the code returns.
