# Simplify policy: thresholds, statuses, confidence, scope, config

The rules `/grumpy:simplify`'s policy script (`scripts/simplify_policy.py`)
applies. The script's `config` output is the source of truth for what
actually applied; these are the defaults and the meaning of each status.

| Metric                        | Healthy target | What it means when it fails |
| ------------------------------ | --------- | ---------------------------- |
| Cyclomatic Complexity          | < 22      | Too many independent paths through one function to reason about or test exhaustively |
| Cognitive Complexity           | < 22      | Too much nesting/branching for a human to hold in their head, even if cyclomatic complexity is survivable |
| Halstead Difficulty            | < 80      | Too many distinct operators/operands — the function is doing too much vocabulary at once (advisory by default) |
| Lines of Code per File         | < 500     | The file has outgrown being one coherent unit (tiers: 500–1,000 warn, 1,000–1,500 strong warn, > 1,500 hard block for new files) |
| Test Coverage                  | 100% of changed lines | Some path through the changed code has never been executed by a test |
| CRAP score                     | < 25      | High complexity combined with low coverage — the two failure modes that compound into "nobody can safely touch this" |
| Surviving mutants              | 0         | The test suite didn't notice when the mutation-testing tool broke the code on purpose (advisory by default) |
| Dead code                      | 0         | Code with no caller, no reference, no reason to exist |
| Redundant code                 | 0         | The same logic implemented more than once |
| `any`/`unknown` types          | 0         | A type annotation that opted out of type checking instead of describing the value |

## Statuses

Every finding gets exactly one status from the policy script (never from you
or a sub-agent):

| Status | Meaning | Blocks gate 2? |
|---|---|---|
| `compliant` | Under the healthy target at head | No |
| `improved` | Over at base, measurably better at head | No — **debt improved** |
| `held` | Over at base, unchanged or within tolerance at head | No — **debt held** |
| `regressed` | Over at base and worse than tolerance allows | **Yes** |
| `new` | Over at head and not over (or absent) at base — new files, new functions, freshly introduced escape hatches | **Yes** |
| `excepted` | Would block, but a documented debt record in config covers it | No — **documented debt** |

Tolerances (default): complexity +2, LOC +10 lines, CRAP +5. Count metrics
(dead code, redundant code, `any`/`unknown`) have no tolerance — an
occurrence this diff introduced is `new`, a pre-existing one in a touched file
is `held`, one this diff deleted is `improved`.

A diff that only *improves* legacy debt still verdicts as **passes with
legacy debt**, not compliant — the file or function is still over target;
the credit is in the wording, not in the status.

## Confidence

| Confidence | Can block? |
|---|---|
| `measured:<tool>` | Yes |
| `estimated` | Only where estimation is mechanical — by default LOC, dead code (zero-hit grep on a new symbol), `any`/`unknown` (grep); `block_on_estimate` in config. Complexity, Halstead, coverage, CRAP estimates **warn only**. |
| `unmeasured` | Never. Reported as ⚪ with the reason in the verdict. |

## Scope exclusions

Generated and vendored files (`vendor/`, `node_modules/`, `*.min.js`, a
`@generated`/`DO NOT EDIT` header, …) are out of scope by default
(`exclude` in config extends the list). Test files never block on size or
complexity — a long test file is a smell, not a merge blocker — but a new
`any` or a dead helper in one still does (`test_advisory`, `test_patterns`).
The script's `summary.excluded` says exactly what it skipped and why. An
`exclude` entry starting with `!` un-excludes (e.g. `"!apps/foo/build/**"`),
for a real source directory the defaults would otherwise swallow. Debt
records match their `path` glob exactly against the repo-relative path — no
suffix matching, so `main.rs` does not excuse every `main.rs` in the tree.

## Config

An optional, committed `.sharpen/simplify.json` at the repo root sets
thresholds, tolerances, per-language overrides (keyed by file extension),
extra exclusions, which metrics are advisory, and **debt records** (`path`,
`reason`, optional `metric`/`issue`) that turn a would-be block into
`excepted`. Absent file = the defaults above. See the plugin README,
"Simplify policy and config", for the full shape.
