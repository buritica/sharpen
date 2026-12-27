# sharpen

This repo **is** `sharpen`: the SDLC plugins (`sdlc`, `grumpy`) for four native hosts.
Claude Code installs them from `.claude-plugin/marketplace.json`, Codex reads the same
plugin layout and `hooks/hooks.json`, pi installs the `package.json` bundle, and OpenCode
loads the files `install-opencode.py` lists (`docs/hosts.md` is the matrix). It must
**dogfood its own tools**: changes here go through the same workflow the plugins enforce
elsewhere. If a command is awkward to use on this repo, that is a bug report about the
command, not a reason to skip it.

## Beyond the managed block

`/sdlc:audit` grades this repo's own pipeline against
[`plugins/sdlc/templates/spec.md`](plugins/sdlc/templates/spec.md). Run it when you touch
CI, and treat a FAIL here as more embarrassing than a FAIL anywhere else. `/sdlc:secrets`
owns the 1Password tiers. `/grumpy:review`'s `tests` aspect deepens gate 1 when a change adds
real behavior, because exit 0 proves the suite ran, not that it means anything.

This repo has no secret-scan job (P4 in the audit spec) by deliberate choice — the
gitleaks workflow it shipped with silently no-op'd without an undocumented
`GITLEAKS_LICENSE` secret, so it was removed rather than fixed. `/sdlc:audit` will flag
P4 as missing here; that's expected, not a regression to chase.

The same goes for P1-C and P1-D (the always-runs path gate) and the P1-A concurrency shape.
CI here has no path filter on purpose: a filter that missed one file the checks depend on
once let `ci-pass` go green having validated nothing, and every job is cheap enough to run on
every PR. Concurrency cancels superseded PR runs but gives runs on `main` a group per run, so
a quick second merge can't cancel the first one's result. `/sdlc:audit` will report both as
deviations from `spec.md`; they are deliberate, not regressions.

`/sdlc:init`'s empty-repo step is for new consumer repos, not this one; this repo is
already scaffolded. The managed **SDLC** block at the bottom of this file is
`/sdlc:init` step 10's output — when the toolchain changes, re-run
`python3 plugins/sdlc/scripts/agents_md.py --root .` with the new commands rather than
editing inside the markers.

Review runs through `grumpy`, not by hand: `/grumpy:review` and `/grumpy:imagine` are gates
3 and 5, and `/grumpy:fix` is how their findings get resolved. Reviewing your own diff in
your head does not record a gate, by design.

If you edit `plugins/grumpy/commands/review.md`, `imagine.md` or `fix.md` (or their generated
SKILL.md), or change the model a pass runs on, run the review benchmark before merging and
compare against your last baseline. Tune against `--cases climb`, then run `--cases
holdout` once the change is done to check that the gain holds on cases nobody tuned for,
and compare each run against a baseline with the same `--cases` (`compare` counts a case
the candidate lacks as a regression). Don't read the holdout's reports finding by finding
while you tune: once you have, that case is a climbing case and the holdout needs a new
one (the bench README's holdout section has the rest):

```sh
python3 scripts/bench-grumpy.py run --host claude --pass review --cases climb    # or imagine, fix, all
python3 scripts/bench-grumpy.py run --host claude --pass review --cases holdout
python3 scripts/bench-grumpy.py compare <baseline results.json> <new results.json>
```

A change meant to make grumpy cheaper or faster runs it too: each run records cost, tokens,
time and whether the passes ran in one session, one subagent or several, `--pass review
--model a,b --mode inline,single,fanout` runs every combination in one go (`single` is review
only, so drop it for other passes; `inline` on Claude Code is the path review 2.24.0 forbids,
kept as a baseline), and `compare` flags a cost rise as it does a recall drop.

It runs the real pass headlessly on Claude Code, Codex, pi, OpenCode or the no-agent `oneshot` path
(`--host oneshot`, which also needs a run after a change to `scripts/oneshot.py` or
`scripts/oneshot_prompts.py`, the two files its prompts are built in) against the fixture repos in `plugins/grumpy/tests/bench/` (planted issues,
plus clean, comment-only and capability-bait diffs that measure noise), scores the report the pass writes for recall,
precision and blocking noise (a fix run by scripts that check the code it left: findings fixed, behavior kept, files
touched outside scope), and writes results to the gitignored `.sharpen/bench/`. See
`plugins/grumpy/tests/bench/README.md` for cases, cost and the per-host command lines. It
is manual, not CI-enforced (no LLM calls in CI, per the stdlib-only constraint below), so
skipping it means a prompt change can regress silently. `compare` exits non-zero on a
recall drop, a rise in blocking noise or overrated findings, or a precision drop of more
than 10 points, or a cost rise of more than 50%, or a rise in files a fix run changed outside its scope (those thresholds are flags), and on more failed runs or a missing case; don't merge on a regression you can't
explain.

## Gates on this repo

The managed **SDLC** block at the bottom of this file is the contract; these are the
parts of it that are easy to get wrong here:

- **Instruction vs enforcement are different layers.** This file reminds the agent to run
  `/sdlc:gate`; it cannot block anything. The `sdlc` plugin's `enforce-sdlc-gates` hook is
  what blocks opening a PR (any path in `pr_paths.py`, including MCP tools) when gates are
  incomplete. The git pre-push hook `/sdlc:gate` installs is the floor under it for paths
  no tool hook sees.
- **Enforcement is opt-out per branch.** `auto-init-gate-cycle` arms a `small-medium`
  cycle on the first `git commit` to any non-default branch. Manual `/sdlc:gate --init
  tiny` *before* that commit takes precedence, because auto-init no-ops when a cycle
  exists. For a docs-only diff say that you classified it docs-only.
- **Batch fixes, reset once.** A reset clears gates 2–6, which only their skills can
  re-earn. Resetting per fix means running five skills per fix.
- **The installed plugin cache may lag this repo.** The chain runs whatever version is
  installed; if a branch changes a command, exercise its mechanics directly as the
  dogfood step and say in the PR body which installed versions ran the gates.
- **This repo dogfoods the `ponytail:` marker convention too.** A deferred finding needs
  a comment naming an observable trigger, not "later" — and gates 4/6's "all critical
  findings resolved" never accepts a deferral for a Critical finding, on this repo or any
  other. See the grumpy plugin README for the full eligibility table.

## Plugin changes need a version bump in every manifest

A fix doesn't reach installed copies unless you bump the version in **both**:

1. `plugins/<name>/.claude-plugin/plugin.json`
2. `.claude-plugin/marketplace.json` (the matching entry)

and, for pi, in `plugins/<name>/package.json`; an `sdlc` bump also moves the top-level
bundle `package.json` (see pi support below).

**The bump must be in the same PR as the change, never a follow-up.** A merged PR without
it is live in the repo and undelivered to users. `scripts/check-marketplace.py` catches the
mismatch; CI runs it.

The Release tags workflow (`.github/workflows/release-tags.yml`, running
`scripts/release-tags.py --push`) tags each new version `<plugin>-v<version>` at the commit
that bumped the version. A tag is only created by a run after CI passed on main at or after
that commit; the tagged commit itself may not have passed CI. Tags are never moved, so don't
create one by hand ahead of a merge. If a Release tags run fails, re-run the Release tags
workflow, or run `python3 scripts/release-tags.py` (no `--push`) to list what's missing.

Note that `sdlc` and `grumpy` share a path contract (`.sharpen/sdlc/<branch>/` and
`.sharpen/grumpy/<branch>/`, read from the old `.claude/` folders when only those exist): grumpy's review reads a plan sdlc writes, and sdlc's gate chain
reads what grumpy writes. If you change that contract, both plugins move together; a skew
leaves one side reading a directory the other never wrote.

## Editing a command's frontmatter or body regenerates its SKILL.md

Every `commands/<name>.md` has a generated `skills/<name>/SKILL.md` (the cross-host format
Codex CLI, Gemini CLI, Cursor, and Copilot read — see `plugins/sdlc/README.md`, "SKILL.md
for other hosts"). After editing a command's `description`/`name` frontmatter or its body, run
`python3 scripts/generate-skill.py --write-all-in <plugin-dir>` before opening a PR.
`scripts/check-marketplace.py` fails if any `skills/*/SKILL.md` is missing or stale, and
this repo's own pre-merge hook (`scripts/pre-merge-check.sh`) blocks `gh pr create`/`gh pr
merge` on that failure — so a branch that edited a command before this check existed will
need one `--write-all-in` run the first time it rebases past this point.

## Hook authoring

- Always quote `${CLAUDE_PLUGIN_ROOT}` in hook commands and paths.
- Do **not** build cross-plugin paths from `$CLAUDE_PLUGIN_ROOT` (e.g.
  `$CLAUDE_PLUGIN_ROOT/../other-plugin/...`). The plugin cache is version-nested
  (`cache/<marketplace>/<plugin>/<version>/`), so `../other-plugin` resolves to
  `<plugin>/other-plugin` and **never exists**. The read fails *open*, so the command
  proceeds from memory with no error. Detect sibling capabilities by command availability
  instead, the way `/sdlc:gate` detects `grumpy`.
- Each plugin's `hooks/hooks.json` is auto-loaded; do **not** also declare a `hooks` key in
  `plugin.json` (double-load error).
- In command and skill text, spell every plugin path with the plugin's own variable first:
  `${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}`, `${GRUMPY_PLUGIN_ROOT:-...}`. Claude Code
  fills in only the **braced** shared name and never exports it to the agent's shell, and pi
  sets only the per-plugin names. `scripts/check-marketplace.py` fails on anything else. See
  `docs/hosts.md`, which is also the host support matrix (regenerate its table with `python3
  plugins/sdlc/scripts/hosts.py --write docs/hosts.md` after changing `HOSTS`).
- A native host's `HOSTS` row also needs `prose_names`, the names the docs call it by.
  `scripts/check-marketplace.py` uses them to fail a prose sentence in which two or more
  native host names sit adjacent (joined by `,`, `and`, `or`, `/` or parentheses) but the
  sentence leaves one out. It skips `CHANGELOG.md`, `UPDATE.md`, the generated
  `skills/*/SKILL.md` files (it still reads the hand-written `skills/*/references/*.md`),
  `tests/` under `plugins/`, `node_modules` and hidden directories. A sentence
  that names a subset on purpose goes in `HOST_LIST_ALLOWLIST` in that script as a
  `(repo-relative path, fragment)` pair, the fragment copied from the sentence as the
  checker prints it (code spans replaced by a space, link targets and emphasis stripped,
  lines joined).
- Adding a host to `HOSTS` means: give its row a `recording` key (`None` for an
  instructions-only row; `native_hosts()` rejects a row without one) and, for a native host,
  `prose_names`, regenerate the matrix with
  `python3 plugins/sdlc/scripts/hosts.py --write docs/hosts.md`, update the host-key list in
  `plugins/sdlc/tests/test_hosts.py`, and fix the hand-written counts like "four native
  hosts" in `README.md`, `AGENTS.md`, `docs/portable-core.md` and `plugins/sdlc/UPDATE.md`,
  which the checker cannot see because they name no host.

## pi (coding agent) support

The plugins also install into pi via `package.json` `pi` manifests (per-plugin, plus a top-level
bundle that is pi's analog of `marketplace.json`). pi has no Claude hook events, so the hooks are
ported as pi TypeScript extensions (`extensions/*.ts`) that translate pi lifecycle events into the
Claude hook payloads the existing `scripts/*.py` read on stdin. **The gate logic stays in the
python scripts — the TS adapter is a thin spawn-and-map layer, never a reimplementation** (Node
stdlib only, mirroring the repo's pure-stdlib rule). See `docs/pi.md` for the event mapping, the
interactive gate-confirmation replication, and the pi-only gaps (no `Skill` tool, so skill
gates record from grumpy receipts via `--verify` and the `agent_end` sweep; flat skill names,
so no two plugins may share a skill name).

Every adapter runs the scripts through sdlc's `extensions/lib/run-hook.ts`. It owns the
contract every host shares: only exit 2 denies, and a script that can't run, crashes or
passes its `hooks/hooks.json` timeout lets the call through with a notice (`docs/hosts.md`,
"When a hook can't run").

When a hook script changes, the pi extension needs no change (it only names the script); when a
plugin's version bumps, its `package.json` must bump too, and the top-level bundle `package.json`
carries sdlc's version, so it moves whenever sdlc does. `scripts/check-marketplace.py` enforces
both version syncs and that every referenced hook script still exists.

## OpenCode support

Each plugin also ships an OpenCode plugin at `plugins/<name>/opencode/<name>.ts` (sdlc,
grumpy), listed by absolute path in a consumer's `opencode.json`. Like the pi
extensions they are thin: they reuse the pi adapter's `extensions/lib/run-hook.ts`, map
OpenCode's `tool.execute.before` / `tool.execute.after` / `session.idle` onto the same python
scripts, and throw to deny. Each exports exactly one function, because OpenCode calls every
exported function as a plugin. `opencode/lib/skills.ts` is one file copied into each plugin
(a plugin can't import another's directory); `scripts/tests/opencode/plugins.test.mjs` fails
when the copies differ. OpenCode reads no manifest, so there is no version to bump for it, but
`scripts/check-marketplace.py` checks that each plugin has an `opencode/*.ts` and that every
script it names exists. See `docs/opencode.md`.

## Tests

```sh
python3 scripts/run-tests.py          # every plugin's suite, plus scripts/tests/
python3 scripts/check-marketplace.py  # registry consistency (incl. pi manifests)
scripts/install-hooks.sh              # once per clone: wires .githooks/pre-push
```

Stdlib python only, so there is no runtime to install. **Python 3.9 is the floor** (macOS's
system `python3`), and CI tests 3.9 and 3.13. ruff targets `py39` and selects `FA102`, so
`match` and `int | None` annotations fail lint. Newer stdlib APIs and keywords
(`zip(strict=True)`, `itertools.pairwise`) still pass lint and fail at runtime on 3.9; only
the 3.9 test leg catches them, for code the tests reach. Don't reach for them without a
fallback.

The tests and the adapter stubs prove the scripts, not that a real host with a real model
gets through the chain. `python3 scripts/prove-chain.py --host claude|codex|pi|opencode`
does that in a throwaway repo, checking each step from outside the agent, and writes its
verdict to the gitignored `.sharpen/prove/`. It spends real model time, so it is manual, not
CI. Run it for a host after changing that host's adapter, its profile in
`scripts/prove_chain_hosts.py`, the hooks, or `gate.md`, and see
`docs/hosts.md`, "Proving the chain", for what has been proven on which host. On Codex
it proves the sharpen installed in Codex, not this checkout, so install the branch's copy
there first (steps in that section), or a branch change passes against the old install.

`run-tests.py` also runs two contract suites that sit outside any plugin:

- `scripts/tests/test_hook_payloads.py` replays full Claude and Codex hook payloads
  (`scripts/tests/fixtures/hook-payloads/`) through the real hooks. Most are
  `transcribed/` from the hosts' docs; captures from live sessions go in `recorded/`, which
  holds one so far, Codex 0.175.0's PostToolUse commit (steps in that README).
- `scripts/tests/test_ts_adapters.py` runs `scripts/tests/pi/extensions.test.mjs` and
  `scripts/tests/opencode/plugins.test.mjs`, which load the pi extensions and the OpenCode
  plugins against stub host APIs and drive them through the real hooks. Node 22.6+ with
  `node:test` only, no npm. Without Node the wrapper prints SKIP; CI's `adapters` job runs it
  with `--require-node`, so it can't skip there.

Tests must pass as root too: containers and cloud sessions usually run as root, and that is
where agents run gate 1. Don't rely on file modes to make a write fail; patch the call.

CI (`.github/workflows/ci.yml`) runs every job on every PR, on each push to `main`, weekly and
by hand, with no path filter. `ci-pass` is the one check to require on `main` (branch
protection or a ruleset; it only gates merges once that setting exists) and fails on any job
that didn't succeed, skipped included. The `test` job splits the suites over three jobs per
Python with `run-tests.py --shard K/3`; every suite runs in exactly one of them. If one
shard gets much slower than the others, update `SUITE_SECONDS` in that script.

Two repo-local hooks back that up before a PR exists: `.githooks/pre-push` (any agent or
human; it also chains the sdlc plugin's own `pre-push.py`, found through the
`git config sharpen.sdlcScripts` path that the plugin's `install-pre-push.py` records, and any
other hook left in `.git/hooks`. While no sdlc version that ships `pre-push.py` is installed,
that step is silent, and `scripts/tests/test_pre_push_hook.py` pins that its absence never
fails a push), and `.claude/settings.json`, which runs `scripts/pre-merge-check.sh` before
`gh pr create` / `gh pr merge` under Claude Code.

<!-- sdlc:begin -->
<!-- rendered by sdlc 4.38.0 from templates/agents-sdlc.md; `agents_md.py --check` reports drift -->
## SDLC

Managed by `/sdlc:init` between the `sdlc:begin`/`sdlc:end` markers — re-running init updates this block and nothing else. Repo rules go outside the markers, in this file. `CLAUDE.md` includes this file via `@AGENTS.md`; hosts that read `AGENTS.md` directly (Codex, Gemini, Cursor, Copilot) get the same contract.

### Lifecycle
- `/sdlc:plan` before any code. It opens a worktree off `origin/main` — never work on `main` — on a `<prefix>/short-name` branch (`feature/`, `fix/`, `chore/`, `docs/`) and writes `.sharpen/sdlc/<branch>/plan.md`. When product decisions are open it writes `spec.md` there first and stops for answers; a bug fix skips the spec.
- `/sdlc:gate` before every PR. Gates run in order; fix failures before advancing; a code change after the chain completes resets it.
- `/sdlc:ship` pushes, opens the PR, and squash-merges once CI is green.

### Gates
- Tiers: **tiny** (≤3 lines, no behavior change), **small-medium** (any code change — the default), **significant** (new behavior, new integration, >3 files or >200 lines). A docs-only diff (no executable files) uses the `tiny` cycle; its tests/lint/typecheck gates are vacuously satisfied, and it needs one `/grumpy:review docs` pass (it checks the docs' claims against the code) — say that you classified it docs-only.
- The `sdlc` hook arms a small-medium cycle on the first commit to a branch and blocks opening a PR (`gh pr create`, `gh api`, `glab`, `hub`, MCP PR tools) until every gate is recorded; `/sdlc:gate` also installs a git pre-push hook that warns when a pushed branch isn't ready. For docs-only or trivial changes run `/sdlc:gate --init tiny` **before** the first commit.
- Gates 2–6 are `/grumpy:simplify`, then `/grumpy:review` → `/grumpy:fix` → `/grumpy:imagine` → `/grumpy:fix`. Run the skills; reviewing the diff in your head records nothing.
- Never record a gate you did not run. Gates 2–6 can only be stamped by their skills.
- Each pass leaves a receipt; `record-gate.py --verify <pass>` records the gate from it (on Claude Code, pi and OpenCode a turn-end hook also sweeps receipts; on Codex run it yourself). Commit before the pass. The chain is done when every gate shows recorded (re-run tests after gate 6, whose fix clears it): don't re-run review to check gate 4/6's own fixes. A commit after the last review gate makes the chain stale and blocks the PR; `record-gate.py --carry` carries the gates over a clean rebase, release bookkeeping, whitespace, safe docs (not README or changelog edits, which make claims about the code), or a small comment fix or mechanical conflict resolution with `--reason`, and anything else needs a reset.

### Commands
- test: `python3 scripts/run-tests.py`
- lint: `ruff format --check . && ruff check .`
- format: `ruff format .`
- typecheck: not configured — wire one and re-run `/sdlc:init`
- CI runs these commands, and may run more; `ci-pass` is the single required check on `main`. CI checks the code; it never reads gate state.

### Pull requests
- Title: conventional-commit prefix (`feat`, `fix`, `chore`, `docs`, `refactor`) with a scope, under 70 characters.
- Body: `## Summary` and `## Verification`; `Closes #N` when an issue exists. (Consumer repos that run a post-merge confirmation window own that in their own `.claude/skills/sdlc/SKILL.md` overlay — generic sdlc does not mandate one.)
- Squash merge only. Never force-push `main`. Never bypass hooks (`--no-verify` and friends are forbidden; fix the failure or ask).

### Artifacts (gitignored)
- `.sharpen/sdlc/<branch>/` — plan and spec. `.sharpen/grumpy/<branch>/` — review, imagine, simplify reports and pass receipts. `.claude/worktrees/` — `/sdlc:plan` worktrees. Older checkouts may still hold plans and reports under `.claude/sdlc/` and `.claude/grumpy/`; sharpen reads them there but no longer writes there.
- `.sharpen/data/` — gate state, shared across worktrees. `.sharpen/simplify.json` (the simplify policy) and `.sharpen/models.yaml` (grumpy model overrides) are the committed files under `.sharpen/`, when present, so never ignore `.sharpen/` as a whole.
- Each of these folders ignores itself when sharpen creates it (a `.gitignore` holding `*` inside it); `/sdlc:init` also lists them in the repo's `.gitignore`.
<!-- sdlc:end -->
