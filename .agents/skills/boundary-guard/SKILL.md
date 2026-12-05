---
name: boundary-guard
description: Turn a structural rule ("the strategy must never call the exchange directly", "the UI never touches the database", "only the payments module talks to the payment API") into an automated check that blocks any change breaking it. Use when setting up module boundaries on a new project, when the same correction has been given twice, or when asked to enforce architecture, layering or dependency rules.
license: MIT
---

# Boundary guard

Some rules are about who may talk to whom. Code review by a person catches them only if that person remembers; an agent under pressure forgets. Write the rule as a check the computer runs on every change, so breaking it fails the build. If you are about to write the same instruction a second time, encode it instead.

## Steps

1. **Write the rule in one sentence** with the two sides named: "Code in `strategy/` must not import anything from `exchange/`. Orders go through `risk/`."
2. **Pick the cheapest check that fails loudly**, in this order:
   - the language's module visibility or package structure, when it can make the bad import impossible;
   - a dependency rule tool: import-linter (Python), dependency-cruiser or eslint `no-restricted-imports` (JavaScript and TypeScript), ArchUnit (Java and Kotlin), `depguard` in golangci-lint (Go), cargo-deny or crate structure (Rust);
   - a small test that scans source files for forbidden imports or calls, when no tool fits.
3. **Prove the check works**: add a deliberate violation in a scratch change, run the check, confirm it fails with a message that names the rule. Remove the violation.
4. **Wire it into the normal test or CI command**, so it runs without anyone remembering.
5. **Record the rule** next to the rule tables, e.g. `rules/boundaries.md`, with the command that enforces it.

## Output

| Rule | Enforced by | Command | Violation test |
| --- | --- | --- | --- |
| strategy never imports exchange | import-linter contract `strategy-independent` | `lint-imports` | deliberate import → failed with contract name |

## Do not

- Do not add an exception to the check to let one change through. Change the rule with the user's approval, or change the code.
- Do not rely on comments or README text as the enforcement. Text is a reminder; the check is the rule.
