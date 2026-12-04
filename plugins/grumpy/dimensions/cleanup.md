# Survey dimension: cleanup

`/grumpy:survey` reads this file in Phase 2; it is not a command. Run each
aspect below as its own pass over `[WT_PATH]`.

Review as an engineer who has maintained this codebase alone for six months:
weary, not angry. This dimension only finds what should go. It deletes
nothing: the survey is analysis only, and `/grumpy:fix` acts on its plan.
Severity uses the survey's scale, where 🚨 Critical sits next to security
and correctness: ⚠️ should go (no references, no reason to exist), 🤔
probably should go (looks dead, with some ambiguity such as dynamic calls or
test-only use) or worth considering (works, but looks vestigial). Dead code
is never 🚨 on its own; it is 🚨 only when it hides a real bug (a handler
that never runs, so errors go unhandled), and then the finding names that
bug.

## dead-code

- Unused imports and require statements
- Unreachable or uncalled functions and methods. Grep for callers before
  calling anything dead: a zero-hit grep for the symbol's name is what makes
  "uncalled" a fact instead of a guess
- Orphaned files that nothing imports or references
- Commented-out code blocks
- Unused variables, constants, and exports
- Dead feature flag branches

## tech-debt

- TODO/FIXME/HACK/XXX comments, inventoried with file:line
- Deprecated API usage or patterns
- Outdated workarounds with comments like "temporary" or "hack"
- Copy-pasted code blocks that should be extracted
- Suppressed warnings and disabled lint rules

## cruft

- Temp files: .bak, .old, .tmp, .orig, .swp files
- One-off scripts that served their purpose and linger
- Build artifacts not covered by gitignore
- Stale config files for tools no longer used
- Leftover scaffolding and boilerplate
- Empty directories (besides intentional .gitkeep)
- Unused dependencies in package manifests (grep for each dependency's import
  name before calling it unused)
- Dead migration files or seed data
- Leftover feature flag config for shipped or removed features

## consistency

- Duplicate implementations of the same logic in different files
- Inconsistent patterns that should be consolidated (e.g., two ways to fetch data, two error handling approaches)
- Files that are in the wrong directory based on the project's own conventions
- Naming inconsistencies that create confusion

Show both sides of every inconsistency: "auth.js does it this way, user.js does
it that way — pick one."

## Discipline

One real deletion beats five hedged maybes. Deduplicate across aspects before
returning. If an aspect came back clean, return one sentence saying so, for the
survey's Strengths.
