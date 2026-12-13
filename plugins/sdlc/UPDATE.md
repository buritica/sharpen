# sdlc UPDATE — v4.37.0

`/sdlc:init` reads this file first (step 0) to learn what this version adds and what an
existing repo may need wired up. If you are installing for the first time, there is
nothing to migrate — read "What a repo gets" below and skip the rest. Notes for older
releases move to [`CHANGELOG.md`](CHANGELOG.md) once superseded.

On Codex, every plugin update, this one included, leaves the hooks "Failed" until you trust
them again in `/plugins` ([docs/hosts.md](../../docs/hosts.md), "Verifying Codex").

## Added in 4.37.0 — stale and missing managed blocks are flagged; `/sdlc:init --refresh`

A repo keeps the managed block it was initialized with, so a rule added since never reaches
it: rootstock's block was rendered by 4.13, and mycel and dian-tax-rag have none
(sharpen#111). `record-gate.py --init` and `--status`, and the arming message on a branch's
first commit, now print one line for each of these. None of them fails a gate:

- `NOTE managed block rendered by sdlc 4.13.0; template changed in 4.14, ... Run
  /sdlc:init --refresh.` when a template change landed after the block's stamp.
- `NOTE repo docs rules found: AGENTS.md "Docs discipline" (not referenced from the managed
  block)` when the repo has a docs-rules heading (docs, documentation, release notes or a
  changelog, outside the markers) that the block doesn't point at, and `NOTE managed block
  points at docs rules no longer found: ...` when a heading the pointer names is gone.
- `WARN no sdlc managed block in AGENTS.md or CLAUDE.md; gates run with generic rules only.
  Run /sdlc:init.`

`/sdlc:init --refresh` (`agents_md.py --root . --refresh`) re-renders only the existing
block, from the facts it already states, and touches nothing outside the markers; a second
run prints `unchanged`. It refuses a block a newer sdlc rendered, and `agents_md.py --check`
calls that block `newer` rather than stale: update sdlc on that machine instead. The block now gets a `### Docs` section with a
`- rules: AGENTS.md "Docs discipline"` pointer when the repo has docs rules. sdlc writes it
from the root AGENTS.md and CLAUDE.md headings and rewrites it on every init or refresh, so
a hand-added entry for another file does not last. grumpy's docs surface (2.29) reads it,
and `docs_check.py` names it when it fails. A repo with no docs rules and no declared changelog renders exactly as
before.

To pick this up in a repo: run `/sdlc:init --refresh` where a block exists, or `/sdlc:init`
where none does. Update sdlc everywhere a repo is initialized: an older sdlc's `/sdlc:init`
re-renders the block without the pointer and with its own stamp, and 4.37 then asks for a
refresh again.

## Coming from 4.13 or earlier

Twenty-seven releases (4.14 to 4.37) ship together. In upgrade order, what each one asks of an existing repo
(full notes for each are in [`CHANGELOG.md`](CHANGELOG.md)):

- **4.14 — skill gates record from receipts.** Each grumpy pass leaves a receipt naming the
  commit it ran on, and `record-gate.py --verify <pass>` records the gate from it, on every
  host. Nothing to do; upgrade grumpy with sdlc (see the bottom of this list).
- **4.15 — each host declares itself.** The capability manifest becomes
  `.sharpen/data/capabilities.<host>.json`, and plugin paths in skills are spelled so they
  resolve on Claude Code, Codex and pi. Nothing to do; `docs/hosts.md` is the support matrix.
- **4.16 — every way to open a PR is gated**, plus a git pre-push hook as the floor under
  it. Nothing to do; auto-init installs the hook.
- **4.17 — a finished chain stops re-running.** `--carry` carries the gates over a clean
  rebase or a safe docs commit, and `--set-base` pins a stacked branch's review base.
- **4.18 — artifact folders ignore themselves.** If a repo committed any of them, untrack
  them once with `git rm -r --cached` (now naming the `.sharpen/` folders below).
- **4.19 — the gate runs the commands AGENTS.md declares.** Fix a wrong declared command by
  re-running `/sdlc:init` step 10.
- **4.20 — CI no longer checks gate state.** Delete a `gates` CI job if your repo has one.
- **4.21 — plans and reports move out of `.claude/`** to `.sharpen/sdlc/` and
  `.sharpen/grumpy/`. Nothing to migrate: the old folders are still read, never written.
- **4.22 — the no-agent adapters run grumpy's review.** Only a repo that uses
  `openai_adapter.py` or `local_llm_adapter.py` needs anything: grumpy 2.16 reachable
  through `GRUMPY_PLUGIN_ROOT` or `--grumpy`, and the `SHARPEN_LLM_*` variable names.
- **4.23 — the no-agent adapters run imagine too.** Only a manifest that declares
  `imagine` changes, and it needs grumpy 2.17.
- **4.24 — a restack that resolved a conflict can carry** with `--carry --reason`.
  Nothing to do.
- **4.25 — OpenCode support.** Nothing to do outside OpenCode.
- **4.26 — `install-opencode.py`.** Nothing to do outside OpenCode.
- **4.27 — a hook that can't run never blocks**. Nothing to do.
- **4.28 — `/sdlc:secrets` leads with its rules**. Nothing to do (a scaffolded prod script: see its CHANGELOG entry).
- **4.29 — profiles and review-report attachment are removed**. Drop `--profile`, `--capabilities-file` and `--attach-review` from any script; no-agent adapter users need the AGENTS.md managed block or `x-host-command-map`.
- **4.30 — `/sdlc:audit --json` and release tags**. Nothing to do.
- **4.31 — `/sdlc:spec` is a step of `/sdlc:plan`, `/sdlc:new` of `/sdlc:init`**. Re-run `/sdlc:init` step 10 to refresh the AGENTS.md block.
- **4.32 — the docs cover all four hosts**. Docs only; re-run `/sdlc:init` step 10 to refresh the AGENTS.md block.
- **4.33 — Codex's tool working directory is judged** ([CHANGELOG](CHANGELOG.md)). On Codex,
  re-trust the hooks in `/plugins` after the update; nothing to do in the repo.
- **4.33.1 — the OpenCode installer keeps the guard** ([CHANGELOG](CHANGELOG.md)). Nothing to do.
- **4.34 — `/sdlc:test-gaps` and `/sdlc:test-critique` fold into `/grumpy:review`** ([CHANGELOG](CHANGELOG.md)). Needs grumpy 2.25 for the checklist; repoint any docs that name the old commands.
- **4.34.1 — hooks read Codex's shell payload** ([CHANGELOG](CHANGELOG.md)). Nothing to do; on Codex, trust the hooks again.
- **4.34.2 — hooks judge the directory Codex reports** ([CHANGELOG](CHANGELOG.md)). Nothing to do; on Codex, trust the hooks again.
- **4.35 — a changelog check at gate 1, opt-in** ([CHANGELOG](CHANGELOG.md)). Nothing to do unless the repo publishes versions; then re-run `/sdlc:init` step 10 with `--changelog`.
- **4.36 — docs-only PRs get one docs review; README and changelog edits stop auto-carrying** ([CHANGELOG](CHANGELOG.md)). A docs-only tiny cycle needs `/grumpy:review docs` (grumpy 2.28) before the PR opens; a repo without grumpy needs it installed for docs-only PRs.
- **4.37 — stale and missing managed blocks are flagged; `/sdlc:init --refresh`** (above). Run `/sdlc:init --refresh` (or `agents_md.py --refresh`) when `--init` or `--status` says the block is stale; a repo with no block runs `/sdlc:init`.

Upgrade grumpy to **2.25** at the same time, for 4.34's `tests` checklist; **2.17** is the floor
for gates to record (**2.21** on OpenCode, for its plugin). sdlc 4.34 with an older grumpy still records
gates (the adapters' review and imagine steps excepted), but grumpy 2.15 or newer with an
sdlc older than 4.21 never does.

## What a repo gets

`/sdlc:init` scaffolds, and `/sdlc:audit` grades, against
[`templates/spec.md`](templates/spec.md):

- **PR validation** with a path gate, concurrency, and least-privilege permissions.
- **`ci-pass`** — the single aggregator job that branch protection requires. This is the
  one authoritative enforcement point; marking path-gated jobs required directly would
  hang a docs-only PR forever.
- **A deploy workflow** (pattern 8) when the repo ships a runtime — derived from the
  repo's own files, on the self-managed vs platform-managed axis. Reversible by
  construction: a retried smoke check, and a rollback guarded on the deploy step actually
  having succeeded.
- **Secret scanning, dependabot, and changed-files pre-commit hooks** as fast local echoes
  — never the enforcement point.
- **Three-tier secrets** via `/sdlc:secrets`, one read-only service account per tier, so a
  leaked CI token cannot reach production.

## Re-running on a repo that already has sdlc scaffolding

`init` is idempotent: it reads what exists, diffs against the spec, and offers to merge in
only what's missing. It does not overwrite hand-tuned steps.

Run `/sdlc:audit` first to see the gap as a severity table. The finding most likely to be
present in a hand-written deploy workflow is **P8-A**: a rollback step conditioned on a
bare `if: failure()` rather than `failure() && <deploy-step>.outcome == 'success'`. Bare
`failure()` fires when *any* earlier step failed — a dependency install, a secret fetch, a
notification with a stale token — so the workflow reverts a production release that was
never touched. Fix that one first.

## Gate cycles

The chain records to `.sharpen/data/gates.json` (an existing install that still only has
`.claude/data/gates.json` keeps using that file until the newer path exists), keyed by
branch and shared across every worktree of the repo. Two things worth knowing before you
run it:

- **Gates 2–6 are skill-gated.** They are recorded only when their skill actually runs.
  `record-gate.py --record grumpy-review` is refused by the hook and again by the store.
  If `grumpy` is not installed, a `small-medium` cycle cannot complete — `/sdlc:gate` says
  so before it initializes rather than after you've done the work.
- **A reset clears the skill-gated gates too**, and they can only be re-earned by running
  their skills again. That is correct — a gate that passed against different code proved
  nothing — but it means "just re-init" is not a cheap reflex. Batch your fixes and reset
  once.
