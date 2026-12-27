# sdlc

The full single-repo software lifecycle: init → plan → build → **gate** →
ship → **CI** → **deploy**. The TDD workflow, the local quality gate chain, and
the pipeline scaffolding/audit for the repo's own CI.

Two layers, two jobs, and they never swap:

- **The gate chain is local, and it is sharpen's product.** It runs on the
  developer's machine before a PR exists, records to a gitignored store, and
  blocks opening a PR, by any path `pr_paths.py` knows, until review is done,
  with a git pre-push hook as the floor. It is opt-out per branch and not
  an adversarial control: it stops an agent talking itself past its process,
  not a person editing the store. Nothing about it is sent to CI.
- **CI checks the code.** `init` / `audit` / `secrets` scaffold and grade a pipeline against one canonical
  spec at [`templates/spec.md`](templates/spec.md), with exactly one required
  check, `ci-pass`, for tests, lint, typecheck and build. It never reads gate
  state.

That spec is a statement of **capabilities, not templates** — it says what a
pipeline must do, never how to lint Python or which host to deploy to. Every
command here reads the repo and derives the answer for *that* repo. The files
under `templates/examples/` are one concrete instantiation, never a thing to
copy.

`/sdlc:secrets` is the deliberate exception: it is opinionated, with 1Password as
its one backend and a vault plus a read-only service account per tier. It opens
with the four rules it enforces, takes the 1Password account from whoever runs
it, and states its vault names and paths as defaults.

This plugin ships the gate commands **and** their enforcement — gate tracking, the PR-blocking hook, and receipt-based skill-gate recording are pure-python scripts in `scripts/`, wired by `hooks/hooks.json` (auto-loaded). The git pre-push hook can also refuse pushes to your default branch, [opt-in](#protecting-the-default-branch).

## Installation

On Claude Code:

```sh
claude plugin marketplace add buritica/sharpen
claude plugin install sdlc@sharpen
```

Codex reads the same plugin layout and `hooks/hooks.json`. The expected steps are
`codex plugin marketplace add buritica/sharpen`, then installing from `/plugins` in a
Codex session and trusting the hooks with `/hooks` (Codex skips them until trusted, and
again after an update changes them; see the [top-level README](../../README.md#codex)).
These steps are unverified until someone runs them; see
[`docs/hosts.md`](../../docs/hosts.md#verifying-codex). On pi, `pi install git:https://github.com/buritica/sharpen --dir plugins/sdlc`
(see "pi (coding agent) support" below). On OpenCode, clone sharpen and run
`plugins/sdlc/scripts/install-opencode.py` (see "OpenCode support").

## Commands

| Command | Purpose |
|---------|---------|
| `/sdlc:plan` | Open a worktree, write a spec first when product decisions are open (problem, goals, BDD scenarios, metrics, open questions), then classify scope, identify files, propose an approach |
| `/sdlc:gate` | Run the full gate chain (test → review → lint → typecheck) |
| `/sdlc:ship` | Push, open PR, optionally merge |
| `/sdlc:init` | Scaffold the CI pipeline + `ci-pass` required check + changed-files hooks + a reversible deploy workflow; on an empty repo, first the README, `.gitignore` and `.env.op` |
| `/sdlc:audit` | Read-only drift report: pipeline + enforcement posture vs the spec (`--json` for tools) |
| `/sdlc:secrets` | Wire 1Password secrets: one vault and one read-only service account per tier |
| `/sdlc:test-flake` | Rerun the suite N times to surface intermittent failures |
| `/sdlc:worktrees` | List linked worktrees with their PRs and remove the merged ones (`--list` only lists) |

## CI pipeline: `init` / `audit` (the code's required check)

`/sdlc:init` detects the stack(s), derives the idiomatic toolchain (researching
when unfamiliar), and instantiates the language-agnostic patterns in
[`templates/spec.md`](templates/spec.md): PR validation with concurrency +
least-privilege permissions + an always-runs path gate, a **`ci-pass` aggregator
job**, **branch protection requiring only `ci-pass`** (default-on; `--no-protect`
to skip), secret scanning, dependabot, and **pre-commit-only** changed-files
hooks (pre-push only when a genuinely slow check exists). It never wires
opinionated auto-fix that fights an intentional style.

`/sdlc:audit` is read-only. Beyond the structural CI checks it grades the
**enforcement posture** — is `ci-pass` actually a required check, or has
enforcement silently fallen back to git hooks? — plus the auto-fix footgun, gate
linter stack coverage, and whether the default-branch push guard is on. This is the tool
that catches "CI isn't a required check" before it bites. `--json` prints the
same findings as one JSON document (`scripts/audit_report.py` fixes its shape),
for a tool that audits many repos.

The `ci-pass` aggregator resolves the path-gated-required-check deadlock: marking
individual path-gated jobs required hangs a docs-only PR forever (the skipped job
never reports), so a single `if: always()` aggregator that fails on any real
failure becomes the one required context.

## Gate chain

Default order for Small-medium+ changes:

1. **Test** — the `test` command AGENTS.md declares, else auto-detects the runner (bun/npm/pytest/cargo/go). In a repo whose managed block declares a changelog (`/sdlc:init` asks), the docs check runs here too: `scripts/docs_check.py`, no model call, fails a version bump with no `## <version>` changelog section and an `exports`/`bin` change with no changelog line
2. **Simplify** — review for dead code, over-abstraction, complexity — thresholds are judged against the merge base, so pre-existing debt is reported rather than failed
3. **Review** — correctness bugs, edge cases, security (uses grumpy if installed)
4. **Fix** — resolve review findings (a non-critical finding may instead be deferred with a `ponytail:` comment, per `/grumpy:fix`'s eligibility table; critical findings are never deferred)
5. **Imagine** — mental production walkthrough (uses grumpy if installed)
6. **Fix** — resolve imagination findings (same deferral option as step 4)
7. **Lint** — the declared `lint` command, else auto-detects the linter (biome/eslint/ruff/clippy)
8. **Typecheck** — the declared `typecheck` command, else auto-detects the checker (tsc/pyright/mypy)

The declared commands are the ones `/sdlc:init` writes into the AGENTS.md managed block (`scripts/declared_commands.py` reads them back). When they and the detection table disagree, AGENTS.md wins, and the gate says which source each command came from.

Tiny changes (≤3 lines of code): test + lint + typecheck.

Docs-only changes (no executable files, any size): test + lint + typecheck, all vacuously satisfied (nothing executable to verify), plus one `/grumpy:review docs` pass that checks the docs' claims (paths, commands, table rows) against the code. Simplify, imagine and the fix passes don't run. Size does not promote a docs-only change to a code tier.

## Gate tracking (JSON, pure python)

`/sdlc:gate` records gate state to one JSON file **shared across every worktree of the repo**, keyed by branch: `<main-checkout>/.sharpen/data/gates.json` (override with `$SDLC_GATES_PATH`). The path is resolved via `git rev-parse --git-common-dir`, which points at the main checkout's `.git` from any linked worktree, so every worktree and any cwd inside the repo reads and writes the same file. Existing installs that only have `<main-checkout>/.claude/data/gates.json` keep using that file until `.sharpen/data/` exists, so an upgrade does not hide active cycles. A cycle recorded in one worktree is therefore visible when the PR is created from another, while two branches checked out in two worktrees stay isolated by their branch key — no `$SDLC_*` pinning footgun.

### Portable adapters

Every native host (Claude Code, Codex, pi, OpenCode) runs the session-start adapter, `scripts/session-start.py`, which writes `.sharpen/data/capabilities.<host>.json`. It names the host honestly (`SHARPEN_HOST`, else Claude Code's `CLAUDECODE=1`, else `unknown`), lists the grumpy passes it found, and records whether this host sweeps receipts on its own (`x-recording`) and whether the installed grumpy writes receipts at all (`x-receipts`). Auto-init reads it to tell you how gates 2 to 6 record here; with a grumpy that predates receipts it arms an event-only cycle on Claude Code only, and everywhere else says to upgrade grumpy. The tier alone decides which gates are required; the manifest never changes it. [`docs/hosts.md`](../../docs/hosts.md) is the per-host support matrix.

With no agent host at all, the same gate evidence works from a v1 capability manifest. The manifest declares a non-empty subset of `plan`, `simplify`, `review`, `imagine`, `fix`, `test`, `lint`, `typecheck`, and `ship`. The adapters run the test, lint and typecheck commands the repo declares in its AGENTS.md managed block (the ones `/sdlc:gate` runs) for each of those the manifest lists; `x-host-command-map` overrides one when this host needs a different command. A command marked "not configured" is skipped, and a listed capability with no command anywhere fails rather than running a guess:

```json
{
  "protocol_version": "1",
  "provider": {"name": "my-agent", "agent": "my-agent"},
  "capabilities": ["test", "lint", "typecheck", "review"],
  "x-host-command-map": {
    "typecheck": "mypy ."
  }
}
```

`python3 plugins/sdlc/scripts/generic_adapter.py capabilities.json` runs those commands and prints PASS, FAIL or SKIP for each; it reviews nothing and records nothing. For a review with no coding agent installed, `openai_adapter.py` (OpenAI's API, `OPENAI_API_KEY`) and `local_llm_adapter.py` (any OpenAI-compatible server such as Ollama, `SHARPEN_LLM_URL`) run the same commands and then, when the manifest declares `review` as above, grumpy's `scripts/oneshot.py review`, and when it declares `imagine`, `scripts/oneshot.py imagine` after it, found through `GRUMPY_PLUGIN_ROOT` or `--grumpy <path>` (grumpy 2.16 or newer, 2.17 for imagine; a grumpy with no `oneshot.py` there is named by path, exit 2, before any gate command runs). A review that earns nothing still lets imagine run, since they are separate gates; a setup error (exit 2) stops both. Imagine runs on the same commit as the review, before any fix (nobody runs `/grumpy:fix` between them here), so its report covers the pre-fix code: after you commit fixes, re-run the adapter on the new `HEAD`, since an imagine gate left on an older commit blocks the PR as stale. With neither in the manifest they run no pass, need no grumpy, say so and exit 0. The model is `SHARPEN_LLM_MODEL`, else the manifest's `provider.model`, else (OpenAI only) grumpy's `models.yaml`; whatever is named is sent to the provider as its model id, so a local server always needs one and a placeholder fails the call. That is grumpy's own review built from `commands/review.md` (and imagine from `commands/imagine.md`), not a separate prompt: it saves `.sharpen/grumpy/<branch>/review.md` (`imagine.md`) and a receipt, so `record-gate.py --verify review` records gate 3 (`--verify imagine`, gate 5), and `--status` shows `(via oneshot: <provider> <model>)` next to it. Nothing arms a gate cycle on this path (auto-init is a host hook), so run `record-gate.py --init small-medium` on the branch before the pass; without a cycle `--verify` has nothing to record into, and a `tiny` cycle has no review gate unless its diff is docs-only. With `openai_adapter.py` the diff leaves the machine. See grumpy's README, "No agent installed", for what this path can't do that an agent host can. Exit codes: 2 setup error, 1 a gate command failed or a pass earned nothing, 0 every gate command passed and every declared pass wrote its report and receipt.

The `scripts/` are stdlib python (`gate_store.py`, `gate_receipts.py`, `gate_convergence.py`, `shell_parse.py`, `pr_paths.py` and the hook/CLI scripts), so tracking **and** enforcement run on any box with `python3` 3.9 or newer:

- `gate_store.py` — the store plus the rules. `record_gate()` refuses a skill-gated gate unless the caller passes `authorized=True`, so the rule holds for every caller that goes through it: the CLI, the hooks, an inline `python3 -c` that imports the module. A direct write to `gates.json` still bypasses it — the guard is against an agent talking itself past its own process gate, not against an adversary.
- `gate_receipts.py` — receipt-backed evidence: where a grumpy pass's receipt lives, whether it earns a gate (right branch, a commit on it, newer than the cycle and than the receipt of the pass it follows), and which review gates went stale after a later commit.
- `gate_base.py` — resolves the base a review round covers, for stacked branches: `--set-base` (git config `branch.<b>.sdlcBase`), then the open PR's base via `gh`, then the branch's local upstream parent, then the default branch. `--init`, auto-init, `--carry` and `--set-base` resolve it, `--status` prints the stored one, and it writes `.sharpen/sdlc/<branch>/base.json` for the grumpy passes.
- `gate_convergence.py` — keeps a finished chain from re-running for commits that can't change what the review saw (sharpen#37). `--carry` classifies the commits since the last review gate as a clean rebase (a conflict-free `git merge-tree` replay, or the branch's own changed lines unchanged, each side against the base it was reviewed or restacked on), release bookkeeping (an explicit list of version fields, render stamps and release notes), trailing-whitespace or blank-line only, safe docs (an explicit safe list that never includes a file an agent executes), or a small comment fix or mechanical conflict resolution with a stated reason (30 changed lines across all manual carries in a cycle, no new files; on a restack, only the lines where the branch's own patch changed count). A carry is recorded and shown in `--status` as a carry, and re-opens tests, lint and typecheck. It also keeps the advisory round counter: each `--init` that replaces a cycle with earned skill gates is a new round, and from round 2 `--init` and `--status` report it with the branch's growth.
- `record-gate.py` (CLI) — `--init` (with `--new-rounds`)/`--record`/`--verify`/`--carry`/`--set-base`/`--status`/`--oneline`; the locked read-modify-write that `/sdlc:gate` drives. `--verify <pass>` records a skill gate from the receipt its grumpy pass left, on any host.
- `pr_paths.py` — the one answer to "does this tool call open a PR, for which branch, in which checkout?", shared by every host: `gh pr create` and its `gh pr new` alias, `gh api` POSTs to `repos/<o>/<r>/pulls` and the graphql `createPullRequest` mutation, `glab mr create`, `hub pull-request`, `git push -o merge_request.create`, and MCP `create_pull_request`/`create_merge_request` tools. A head the shell would expand (`--head "$(git branch --show-current)"`, `$B`, `{}`) or `HEAD`/`@` resolves to the checked-out branch instead of reading as an unknown branch. When the cwd isn't the PR's checkout (an MCP call, `-R owner/repo`, a cloud session sitting above several repos), it finds the checkout whose remote matches, comparing by path suffix so a host, URL or nested GitLab group spelling still matches. A cwd checkout whose own store has a cycle for the PR's branch is judged first, so a sibling clone of an upstream can't capture `-R upstream/repo` from a gated fork. MCP heads are read from `head`, `source_branch`, `sourceBranch`, `sourceRefName`, `headRefName` or `head_branch` (`refs/heads/` stripped); with none, the cwd's branch is judged, with a note. When none matches and the cwd is a checkout, it judges that checkout, with a note; only from a non-checkout cwd does a named repo with no checkout in reach allow, with a note. It does not try to read opaque scripts, user gh aliases, `curl` or `$GH`-style spellings; the pre-push floor covers those.
- `enforce-sdlc-gates.py` (PreToolUse on `Bash`, plus `Monitor` and MCP PR tools) — blocks every PR path `pr_paths.py` recognizes until all required gates for the branch's tier pass. On a receipt-backed cycle it also blocks when a commit has landed since the last review gate, naming the stale gates and pointing at `--carry`. Opt-in: no cycle for the branch → allowed (an MCP PR says so, since a branch pushed only through MCP never arms a cycle); an unreadable store fails closed.
- `block-direct-gate-record.py` (PreToolUse on `Bash` and `Monitor`) — blocks manual `--record` of skill-gated gates (`simplify`, `grumpy-*`) before the command runs, with a message pointing at the skill, and blocks hand-driving `auto-record-skill-gate.py`. It reads argv via `shell_parse.py`, so wrapped forms are caught; anything it can't resolve is left to the store, which refuses it there.
- `worktree-guard.py` (PreToolUse on `Bash`, `Monitor` and the file-edit tools) — with `sharpen.requireWorktree` on, blocks an agent's file edits and `git commit` in the main checkout and says how to open a worktree ([below](#keeping-agents-out-of-the-main-checkout)). Off, it allows everything.
- `worktree-note.py` (SessionStart, matcher `startup`) — names worktrees whose PR has merged, in one line for the person ([below](#cleaning-up-worktrees)).
- `auto-record-skill-gate.py` (PostToolUse Skill) — records the matching gate after `/grumpy:simplify`, `/grumpy:review`, `/grumpy:imagine`, `/grumpy:fix`. On a receipt-backed cycle it records only once the pass's receipt exists; `--verify` and the receipt sweep reach the same `authorized=True` recorder. It skips when the Skill call itself reported an error, and redirects (rather than silently no-oping) a stale invocation of an old, renamed skill name (`gate_store.RENAMED_SKILLS`). Note what it can and cannot attest: PostToolUse fires when the *tool* returns, and a Skill call returns the skill's instructions — so this proves the skill was invoked, not that the agent then followed it. The guard stops an agent talking itself past its own process gate; it is not adversarial. When the current branch has no cycle it will adopt a cycle from another checked-out branch only if there is exactly one candidate — a gate stamped on the wrong branch cannot be corrected. Recording `simplify` or either fix gate also clears any already-recorded `tests`/`lint`/`typecheck` (`gate_store.CODE_MUTATING_GATES`) — those three pass by editing code, so a bash-gate stamp from before the edit no longer verifies anything, and the hook surfaces the clear loudly rather than leaving it to `--status` to notice later. **Receipt-backed cycles** (every cycle created since 4.14.0): the Skill event fires when the instructions load, before the work, so it records only when the pass's receipt already exists; in practice `--verify` or the Stop sweep records the gate.
- `sweep-skill-receipts.py` (Stop; pi `agent_end`; OpenCode `session.idle`) — at the end of each turn, records every skill gate whose grumpy receipt is already on disk and names the branch's HEAD or an ancestor of it (a later fix may have committed). It says so when the store can't be read. Never blocks, never touches a legacy cycle.
- `auto-init-gate-cycle.py` (PostToolUse Bash) — starts a gate cycle on the first `git commit` to a non-default branch, which is what makes enforcement opt-out rather than opt-in. Defaults to `small-medium`, auto-downgraded to `tiny` when every file changed since `main`/`master` confidently matches a docs/text/asset allowlist (conservative by construction — an unrecognized extension or an undeterminable diff keeps `small-medium`). It announces the arming (exit 2 — visible, non-blocking; the commit already ran), because for anyone who never runs `/sdlc:gate` that is the only notice of which tier landed and how to widen or narrow it. A commit that leaves the branch with *no* cycle says so the same way; genuinely routine outcomes stay quiet.

- `default_branch.py` — the default-branch guard's setting and the branches it covers, shared by the next two.
- `pre-push.py` (git pre-push, installed by `install-pre-push.py`) — the host-agnostic floor: for each branch pushed, the same missing/stale check the PR hook runs, so a PR opened by a script, an alias, another tool or the web UI after a push still meets it. Warns by default; `git config sharpen.prePush block` makes it refuse the push (one-shot escape: `SDLC_ALLOW_PUSH=1 git push`), `off` silences it. Even in block mode it lets the push through, with a message, when the gate store is unreadable or the script itself fails: a push hook must never wedge a push, and the PR hook still fails closed on the same store. A `git push origin HEAD` resolves to the checked-out branch. It reaches an instructions-only host only where the sdlc scripts are installed on the machine and the shim is in the repo (for example by a Claude Code, Codex, pi or OpenCode session); `npx skills add` ships no scripts. `install-pre-push.py` writes a path-free shim to the repo's common hooks dir (all worktrees), atomically, and records the scripts dir in `git config sharpen.sdlcScripts`; every `/sdlc:gate` run and every auto-armed cycle run it, so the path refreshes after a plugin update. The shim fails open when `python3` isn't on the hook's PATH. It never overwrites another hook: when husky or `core.hooksPath` own the hooks it prints a chain line (safe under `sh -e`, and a no-op on machines without sdlc), and when lefthook does it prints a `lefthook.yml` command with `use_stdin: true`, since lefthook regenerates its hook files and passes stdin only when asked. With `sharpen.protectDefaultBranch` it also refuses pushes to the default branch ([below](#protecting-the-default-branch)).
- `install-opencode.py` (run by hand or by a sandbox setup step, not a hook) — writes the absolute paths of this checkout's OpenCode plugin files into an `opencode.json`: the user's global one by default, `--project DIR` for a repo's, `--config PATH` for any other. It keeps every other key and plugin entry, replaces entries from another sharpen checkout, drops one for the removed sdlc-guardrails, `--check` verifies without writing, `--uninstall` removes every sharpen entry, and it never rewrites a file that isn't plain JSON (exit 2, saying what to add, look for or remove by hand). See [`docs/opencode.md`](../../docs/opencode.md).

`hooks/hooks.json` is auto-loaded when the plugin is installed. Run the suite with `python3 tests/test_gate.py` from this directory, or `python3 scripts/run-tests.py` from the marketplace repo root to run every plugin's tests.

Version-specific migration notes older than the current release live in [`CHANGELOG.md`](CHANGELOG.md); the current release's own upgrade note is [`UPDATE.md`](UPDATE.md), read by `/sdlc:init` as step 0.

## AGENTS.md is the contract

`/sdlc:init` writes the SDLC contract — lifecycle, tiers, gate enforcement, the
derived test/lint/format/typecheck commands, PR conventions, artifact paths —
into `AGENTS.md` between `<!-- sdlc:begin -->` / `<!-- sdlc:end -->` markers,
and makes `CLAUDE.md` include it with a single `@AGENTS.md` line. Re-running
init replaces only the marked block; everything outside it is yours. Hosts that
read `AGENTS.md` directly (Codex, Gemini, Cursor, Copilot) get the same
contract Claude Code gets through the include. The block is inline in
`AGENTS.md` rather than a separate included file on purpose: those hosts do
not resolve `@` includes, so an include there would be inert text for exactly
the readers `AGENTS.md` exists to serve. The first line inside the block stamps
the sdlc version that rendered it; `scripts/agents_md.py --check` with no
other flags compares that stamp against the installed plugin (exit 1 when
stale — `/sdlc:gate` runs this once per cycle and mentions it), and with the
command flags it reports full drift without writing. `record-gate.py --init` and
`--status`, and the arming message on a branch's first commit, print a one-line NOTE when
a template change landed after the stamp, the repo has docs rules the block doesn't point
at, or the pointer names a heading that is gone, and a WARN when there is no block
(`scripts/managed_block.py`; none fails a gate). `--refresh` (`/sdlc:init --refresh`)
re-renders only the existing block from the facts it states, and is idempotent. When the
repo has docs-rule headings (docs, release notes, a changelog) outside the markers, the
block's `### Docs` section points at them with a `- rules:` line, which grumpy's docs
review reads. Command flags repeat
once per area in a monorepo; `--no-claude` manages AGENTS.md only. The
template lives at `templates/agents-sdlc.md`. Repos that already carried the older
`## Run gates before every PR` reminder in `CLAUDE.md` (a heading, a fenced
`/sdlc:gate`, and two sentences) have it migrated on the next init run; a
symlinked `CLAUDE.md` or `AGENTS.md` is refused rather than written through.

## Codex CLI support

Codex reads this plugin's own `hooks/hooks.json`, with no translation layer, and
fills in `${CLAUDE_PLUGIN_ROOT}` in its hook commands the way Claude Code does.
Seen working in a live Codex session: `SessionStart` runs `session-start.py`,
the `PreToolUse` hook `enforce-sdlc-gates.py` blocks a real `gh pr create` on an
incomplete cycle with its full reason, and the `PostToolUse` hook
`auto-init-gate-cycle.py` arms a cycle on a real `git commit`.

Codex fires no `Skill` event, so `auto-record-skill-gate.py` never runs there.
Gates 2 to 6 record from the receipt each grumpy pass leaves: run
`record-gate.py --verify <pass>` after each pass (`/sdlc:gate` does). See
`gate.md`'s "How skill gates record: receipts (every host)" for the commands and
the staleness rule.

Still unverified on Codex ([`docs/hosts.md`](../../docs/hosts.md), "Verifying
Codex", has the checks):

- The install path above: `codex plugin marketplace add`, `/plugins` and
  trusting the hooks with `/hooks`.
- MCP PR tools. The `PreToolUse` entry in `hooks/hooks.json` whose matcher
  is `Monitor|mcp__.*create_(pull|merge)_request$` blocks an MCP
  `create_pull_request` call and a `Monitor` call running `gh pr create` on
  Claude Code. Codex's hooks docs say `PreToolUse` fires for MCP tools under the
  same `mcp__<server>__<tool>` names, but nobody has watched it. The git
  pre-push floor applies either way.
- The worktree guard on file edits. Codex's source shows `apply_patch` reaching
  `PreToolUse` with the patch text in `tool_input.command`, and a `Write` or `Edit`
  matcher matching it too, but nobody has watched the block.
- Whether Codex fills in `${CLAUDE_PLUGIN_ROOT}` in skill text.
- Whether its `Stop` hook fires, which would make recording automatic.
- Which environment variable names the host. Until one is known, a Codex
  session reports its host as `unknown` and auto-init tells it to run
  `--verify` after each pass.

## SKILL.md for other hosts

Every `commands/<name>.md` has a generated `skills/<name>/SKILL.md`, the
cross-host format Codex CLI, Gemini CLI, Cursor, and Copilot read (`name` and
`description` frontmatter, same body). `python3 scripts/generate-skill.py
<path-to-commands-file>`, or `--write-all-in <plugin-dir>` for all of a
plugin's commands, produces them from the repo root using
`scripts/frontmatter.py`, a parser scoped to this repo's frontmatter shapes.
The generated files are committed, not built at install time, because no host
runs a build step. `scripts/check-marketplace.py` fails if any SKILL.md is
missing or stale, so regenerate after editing a command's frontmatter or body.
The generated body still says `$ARGUMENTS`, since there is no cross-host
argument convention.

Command text describes capabilities, not one host's tools: "spawn a subagent
if your harness supports it, otherwise do the work yourself"; see
[`../grumpy/README.md`](../grumpy/README.md), "Portability beyond Claude Code".

## Finding grumpy from session-start

`session-start.py` declares `review`, `imagine` and `fix` in the capability
manifest when it finds grumpy's `skills/{review,imagine,fix}/SKILL.md`. It is a
plain subprocess with no list of available skills, so it looks on disk, which
`CLAUDE.md`'s "Hook authoring" note otherwise discourages. It tries, in order:

1. `GRUMPY_PLUGIN_ROOT`, which the pi and OpenCode grumpy adapters export.
2. A sibling `grumpy/` directory next to sdlc's root (a flat checkout).
3. `../../grumpy/*/` from sdlc's root (Claude Code's and Codex's
   version-nested plugin cache, `cache/<marketplace>/<plugin>/<version>/`).
4. `SDLC_GRUMPY_ROOT` (generally `SDLC_<PLUGIN>_ROOT`), one more candidate,
   checked last, for a cache layout that matches neither shape.

The version glob does not tell cached versions apart, so a stale leftover can
report a capability the active install no longer has. If `review`, `imagine`
or `fix` is missing from the manifest, set `SDLC_DEBUG=1` before the
`SessionStart` hook runs: it prints one stderr line per capability naming the
candidate that matched, or every candidate it tried.

## pi (coding agent) support

pi has no Claude-style `PreToolUse`/`PostToolUse`/`SessionStart` hook events, so
this plugin ships a small pi **extension** (`extensions/sdlc-hooks.ts`) that
replicates the hook layer and its interactive gate confirmations. It does not
reimplement any gate logic — it translates pi lifecycle events into the Claude
hook payloads the pure-stdlib `scripts/*.py` already read on stdin, spawns the
existing script, and maps its exit code / stderr back to a pi decision:

| Claude hook | pi event | adapter action |
|---|---|---|
| `SessionStart` | `session_start` | run `session-start.py` (the extension exports `SHARPEN_HOST=pi` first), then `worktree-note.py` for a new interactive session |
| `PreToolUse` Bash | `tool_call` (bash) | run `enforce-sdlc-gates.py` + `block-direct-gate-record.py`; block on exit 2 |
| `PreToolUse` file edits, `git commit` | `tool_call` (edit, write, bash) | run `worktree-guard.py`; block on exit 2, with no override prompt |
| `PostToolUse` Bash | `tool_result` (bash) | run `auto-init-gate-cycle.py`; its exit-2 notice goes to the tool result and `ctx.ui.notify` |
| `Stop` | `agent_end` | run `sweep-skill-receipts.py`; surface its notice |
| `PostToolUse` Skill | — | not needed: skill gates record from receipts |

**Gate confirmations are replicated, not dropped.** When a hook denies (e.g. an
ungated `gh pr create`), pi shows an interactive confirmation with the reason
and only an interactive human in the TUI can override. Headless (print/rpc/json)
mode has no human to ask, so it **fails closed** — the tool call is blocked with
`terminate: true`, and the model can never self-bypass.

**A hook that can't run doesn't block.** Only exit 2 denies. No `python3`, a
crash, or a script past its `hooks.json` timeout lets the call through with a
notice that it was not checked, as on every host
([`docs/hosts.md`](../../docs/hosts.md#when-a-hook-cant-run), which also covers
what failing open costs).

`SDLC_PLUGIN_ROOT` and `SHARPEN_HOST=pi` are exported into `process.env` at
extension load; pi's bash tool spawns shells inheriting `process.env`, so the
shared SKILL.md bodies, which spell every path
`${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}`, run verbatim. No extension sets
the shared `CLAUDE_PLUGIN_ROOT` (see [`docs/hosts.md`](../../docs/hosts.md)).

Install as a pi package (`pi install git:...sharpen`, or `--dir plugins/sdlc` for
this plugin alone). The pi manifest is `package.json`'s `pi` key; the top-level
`package.json` bundles both plugins. `scripts/check-marketplace.py` keeps
the pi manifest's version in sync with `plugin.json` and verifies every hook
script the extension references still exists.

**No `Skill` tool, and gates 2–6 still record**: each grumpy pass writes a
receipt, the gate chain runs `record-gate.py --verify <pass>`, and the
`agent_end` sweep catches a skipped one. grumpy's own pi extension exports
`GRUMPY_PLUGIN_ROOT` so the passes find `receipt.py`. `--attest` stays the last resort. See [`docs/pi.md`](../../docs/pi.md) for
the full contract and why no two plugins may ship a skill of the same name
(pi's skill names are flat; `scripts/check-marketplace.py` fails on a
duplicate).

## Protecting the default branch

Off by default. Work committed on the default branch never arms a gate cycle, so without
this the chain says nothing when it is pushed. In the repo to protect, run this plugin's
installer (from a sharpen clone, `plugins/sdlc/scripts/`; `/sdlc:init` offers it too):

```sh
python3 <sdlc>/scripts/install-pre-push.py --protect on    # or off
```

That sets `git config sharpen.protectDefaultBranch true` and installs sdlc's git pre-push
hook, which then refuses any push that updates or deletes the remote's default branch. It
is a git hook, so it holds for every agent and for you in a terminal, and it covers a plain
`git push`, `git push origin HEAD` and linked worktrees. It
covers `main`, `master` and the default branch this clone recorded for the remote, and the
installer names them. A clone made with `git remote add` may have none recorded, and a rename
on the remote leaves it stale: `git remote set-head origin -a` fixes both. The first push to
an empty remote is allowed, and commits on the default branch are not stopped, only the push.

- One push anyway: `SDLC_ALLOW_PUSH=1 git push`.
- Every repo that has the hook: `git config --global sharpen.protectDefaultBranch true`.
  A repo gets the hook when a gate cycle starts, on `/sdlc:gate`, or from the command above.
  A hook installed by an sdlc before 4.38 ignores the setting until one of those runs again.
- It fails open, with a line on stderr, when `python3` is missing, the setting isn't a
  boolean, or the sdlc version that installed the hook has been deleted. The hook's path is
  refreshed by a gate cycle starting, `/sdlc:gate`, or an agent's commit on a protected
  `main` or `master`; if you only use a terminal, rerun the command after updating sdlc.
- Every agent in a repo shares that path, so update sdlc in all of them: one still before 4.38
  points the hook at scripts that don't know the setting. `--check` then says `stale`.
- Hooks managed elsewhere (husky, lefthook, `core.hooksPath`): the installer prints the line
  to add, and nothing is enforced until you add it.
- `install-pre-push.py --check` says whether protection is on, which branches it covers and
  whether the hook is installed (under `core.hooksPath` it can't tell, and says so).

It is a local guard, per clone. A required check or ruleset on the host is what protects
the branch for everyone.

## Keeping agents out of the main checkout

Off by default. `/sdlc:plan` opens a linked worktree, but an agent that skips it can still
edit and commit in your main checkout, next to your own uncommitted work. To stop that, in
the repo:

```sh
git config sharpen.requireWorktree true    # or false
```

An agent's file edit or `git commit` in the main checkout is then blocked, on any branch,
and the reason tells it to use the task's worktree or open one. It is an agent hook, not a
git hook, so your own edits and commits are never touched. It works on Claude Code, Codex,
pi and OpenCode ([`docs/hosts.md`](../../docs/hosts.md) says how on each).

- Still allowed in the main checkout: gitignored files, and everything that isn't an edit or
  a commit (reading, tests, `git pull`, `git worktree add`).
- A file written through the shell (`sed -i`, a redirect) isn't seen; the `git commit` that
  follows is. A commit through a git alias isn't, and one in a directory the command text
  can't name (`cd "$DIR"`) goes through with a notice.
- Every repo on the machine: `git config --global sharpen.requireWorktree true`. A repo with
  no commits yet is left alone, and in one with no remote the worktree opens from `HEAD`.
- The setting belongs to one clone and isn't committed. A cloud session's fresh clone is
  already isolated and doesn't have it, so nothing is blocked there.
- It fails open with a notice when the setting isn't a boolean, git can't read the repo, or
  the hook can't run.
- To check it is on: `git config --get sharpen.requireWorktree` should print `true`, and an
  agent asked to edit a tracked file in the main checkout should be refused. An agent on sdlc
  4.38 or earlier, or a Codex whose hooks aren't trusted again after an update, edits as if
  the setting were off.
- A merge or rebase in progress in the main checkout can only be finished there. The agent is
  told to abort it if it started it, and to leave it to you if not.

## Cleaning up worktrees

`/sdlc:ship --merge` removes the task's worktree. A PR merged any other way leaves the
worktree and its branch behind; `/sdlc:worktrees` clears those (`scripts/worktrees.py`).

It removes a worktree and its local branch only when the PR merged, the worktree's last commit is
one of the PR's, no running process is in it (seen on Linux and macOS), and nothing in it would
be lost: no uncommitted or untracked files, no tracked file marked `--skip-worktree` or
`--assume-unchanged`, no submodule, no other worktree or git repo inside, and no gitignored file
the main checkout lacks a copy of. What goes with it: gitignored folders (`node_modules/`; one
the main checkout doesn't have is named), folders that ignore themselves (`.venv/`, sharpen's
reports), links, and files tools write again (`.DS_Store`, `*.pyc`, `*.tsbuildinfo`). It looks
again right before each removal. It prints the commit each branch was at, so a branch can be brought
back. The rest stay, each with its reason; one that looks abandoned (no PR, or one closed
unmerged) is only ever listed. Merged is what GitHub says through `gh`, so without `gh` signed
in nothing is removed.

When a new session starts, `worktree-note.py` says in one line that merged worktrees are lying
around. It makes one GitHub call, for the 100 PRs updated last, only when a clean linked
worktree exists, and stays silent when that fails. `git config sharpen.worktreeNote false` turns it off.
OpenCode has nowhere to show a line when a session starts, so there you get only the command.

## OpenCode support

OpenCode, the agent Ramp's Inspect runs, has no Claude hooks, so this plugin
ships an OpenCode plugin (`opencode/sdlc.ts`) that does what the pi extension
does, through the pi extension's own `runHook`:

| Claude hook | OpenCode hook | adapter action |
|---|---|---|
| `SessionStart` | plugin init | run `session-start.py` (`SHARPEN_HOST=opencode` is set first) |
| `PreToolUse` Bash, MCP PR tools | `tool.execute.before` | run `enforce-sdlc-gates.py` + `block-direct-gate-record.py`; throw on exit 2 |
| `PreToolUse` file edits, `git commit` | `tool.execute.before` | run `worktree-guard.py`; throw on exit 2 |
| `PostToolUse` Bash | `tool.execute.after` | run `auto-init-gate-cycle.py`; append its exit-2 notice to the tool output |
| `Stop` | `session.idle` event | run `sweep-skill-receipts.py` |

A throw skips the tool call and hands the model the script's message, so a
denial fails closed with no override prompt. The plugin also sets
`SDLC_PLUGIN_ROOT` for the bash tool through `shell.env`, and registers this
plugin's skills and `/sdlc:*` commands from OpenCode's `config` hook. Install
it with `plugins/sdlc/scripts/install-opencode.py`, which writes the absolute paths of the
sdlc and grumpy plugin files into `opencode.json` (`--project DIR`,
`--check`, `--uninstall`). See [`docs/opencode.md`](../../docs/opencode.md), which also lists what
was verified live.

## Composability

- **grumpy** installed? Gates 3-6 use `/grumpy:review`, `/grumpy:fix`, `/grumpy:imagine`. Without grumpy, the agent performs self-review and announces the fallback at the start of the gate — but note that self-review **cannot record** gates 3-6: they record only from the receipt a real grumpy pass leaves. With the hooks registered and grumpy absent, a `small-medium`/`significant` cycle cannot complete, so install grumpy or use the `tiny` cycle where it genuinely applies (not for a docs-only diff, whose `tiny` cycle needs `/grumpy:review docs`).
- **sdlc hooks registered** (from `hooks/hooks.json`)? Opening a PR (any path in `pr_paths.py`) is blocked until all required gates pass for the branch. Without hooks, the gate chain is advisory apart from the git pre-push floor.
- **`sharpen.protectDefaultBranch`** on? The git pre-push hook also refuses pushes to the default branch, independent of gate tracking.
- **`sharpen.requireWorktree`** on? Agent edits and commits in the main checkout are blocked, whether or not a cycle exists.
- Works with any language/framework — runs the commands AGENTS.md declares, and auto-detects the toolchain from lock files and config for anything it doesn't.

## Worktree targeting

`/sdlc:gate` accepts `--worktree <path>` (alias `--path <path>`): branch detection and gate recording run against that worktree instead of the current directory. Use it when the invoking session's cwd isn't the worktree being gated (orchestrators, parallel worktree agents). Flag absent = current directory, unchanged.

`--branch` carries the bash-verifiable gates (`tests`, `lint`, `typecheck`) to the target. The skill-gated ones (`simplify`, `grumpy-*`) are recorded by `--verify`, the Stop sweep or the PostToolUse hook, all of which start from the cwd they run in — the *driving* session, not the target. So `--init` also writes a route:

```bash
record-gate.py --init small-medium --branch "$TARGET_BRANCH" --route-from "$PWD"
```

The hook resolves its own worktree root and, when a cycle is routed from it, records there — outright, without consulting the local branch. That makes cross-worktree gating deterministic with any number of live worktrees, where the previous "adopt the one other checked-out cycle" heuristic gave up at two. A worktree drives at most one branch, but several worktrees may drive the same one, so two agents gating the same target both land their gates there instead of evicting each other. The route survives `--init` resets (it is not gate state), shows up in `--status` as `Driven from: <path>`, and is dropped by `record-gate.py --unroute` or by the driving session initializing a cycle for its own branch. **Without `--route-from`, gates 2–6 land on the driving session's branch instead** — and skill-gated gates have no manual `--record` to undo it with.

## Core principles

- TDD strict: failing test → minimal pass → refactor
- Always work in worktrees, never edit main ([enforced, if you opt in](#keeping-agents-out-of-the-main-checkout))
- A change after the chain resets it, unless `--carry` shows it can't change what the review saw (see `commands/gate.md`, "Carry")
- Squash merge, conventional commits

## Upgrading

Each release's upgrade note is in [`UPDATE.md`](UPDATE.md), which `/sdlc:init` reads as
step 0, with a one-line summary of every release since 4.13. Older notes, and the history
of how Codex support was found, are in [`CHANGELOG.md`](CHANGELOG.md).

One standing constraint: **`sdlc` and `grumpy` share a path contract** —
`.sharpen/sdlc/<branch>/` and `.sharpen/grumpy/<branch>/` (under `.claude/` before sdlc 4.21
and grumpy 2.15, and still read from there). grumpy's review and imagine read a
plan `/sdlc:plan` writes; sdlc's gate chain reads what grumpy writes. Upgrade them
together. Nothing enforces it, because a marketplace has no dependency field.

What sharpen writes inside a repo stays out of git without any setup:
`.sharpen/data/`, `.sharpen/sdlc/`, `.sharpen/grumpy/` and `.claude/worktrees/` each get
a `.gitignore` holding `*` the moment they are created, on every host. `/sdlc:init` also
lists them in the repo's `.gitignore`. The one exception is a repo still on the legacy
`.claude/data/` store, a folder sharpen shares and never marks; init's block covers it.
`.sharpen/simplify.json` and `.sharpen/models.yaml` are config and stay tracked, so never ignore `.sharpen/` as a
whole. A team that commits its plans replaces `.sharpen/sdlc/.gitignore`'s contents with
`!*` (deleting it doesn't last: the next command writes it back).
