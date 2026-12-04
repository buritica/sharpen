# sdlc UPDATE — v4.31.0

`/sdlc:init` reads this file first (step 0) to learn what this version adds and what an
existing repo may need wired up. If you are installing for the first time, there is
nothing to migrate — read "What a repo gets" below and skip the rest. Notes for older
releases move to [`CHANGELOG.md`](CHANGELOG.md) once superseded.

## New in 4.31.0 — `/sdlc:spec` folds into `/sdlc:plan`, `/sdlc:new` into `/sdlc:init`

Two commands are folded into the command they always handed off to: `/sdlc:spec` into
the `/sdlc:plan` that followed it, `/sdlc:new` into the `/sdlc:init` it called. 23
commands become 21 (sdlc 11 to 9).

- **`/sdlc:plan` writes the spec.** When the task has open product decisions (what to
  build, for whom, what "done" looks like), its new Step 2 writes the same spec `/sdlc:spec`
  did (problem, goals, non-goals, success metrics, BDD scenarios, open questions,
  references) to the same `.sharpen/sdlc/<branch>/spec.md`, and stops until the open
  questions are answered. A bug fix or an internal change skips it. `--spec` forces the
  step and `--no-spec` skips it. A spec an earlier `/sdlc:spec` wrote is picked up, but
  it has no `Answer:` lines, so plan asks whether its questions are settled before
  planning (and stops on an unattended run).
- **`/sdlc:init` bootstraps an empty repo.** When it has no manifest and no source file anywhere, its
  new step 2b takes the stack from `--stack` (or asks), then writes `README.md`, `.gitignore` and a
  1Password `.env.op` template, each only if missing, and carries on with the pipeline as
  for any repo. `--deploy` matters most there: it is the only evidence of a runtime that
  an empty repo has. A repo that already has a manifest gets none of these files, where
  `/sdlc:new` wrote them on any repo: add a README yourself, and `/sdlc:secrets` writes
  `.env.op`.
<!-- ponytail: a consumer AGENTS.md keeps naming /sdlc:spec until init step 10 re-runs and nothing flags it; add an agents_md.py --check nudge if an issue or session log shows an agent invoking /sdlc:spec on sdlc 4.31 or later -->
- **What to change.** Run `/sdlc:plan` where you ran `/sdlc:spec`, and `/sdlc:init` where
  you ran `/sdlc:new` (`--stack` and `--deploy` carry over, but `--stack` now applies only to an empty
  repo: where manifests exist, init uses the detected stack and says it ignored the
  flag, where `/sdlc:new --stack` overrode detection). Re-run `/sdlc:init` step 10
  to refresh the AGENTS.md managed block, whose Lifecycle section no longer names
  `/sdlc:spec`. On Codex, Gemini, Cursor and Copilot, the `spec` and `new` skills are gone
  from `plugins/sdlc/skills/`; if you copied them (`npx skills add`, say), delete the
  copies.

## Coming from 4.13 or earlier

Eighteen releases (4.14 to 4.31) ship together. In upgrade order, what each one asks of an existing repo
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
- **4.31 — `/sdlc:spec` is a step of `/sdlc:plan`, `/sdlc:new` of `/sdlc:init`** (above). Re-run `/sdlc:init` step 10 to refresh the AGENTS.md block.

Upgrade grumpy to **2.17** at the same time (**2.21** on OpenCode, for its plugin). sdlc 4.31 with an older grumpy still records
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
