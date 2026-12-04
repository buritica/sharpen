# sdlc UPDATE — v4.33.1

`/sdlc:init` reads this file first (step 0) to learn what this version adds and what an
existing repo may need wired up. If you are installing for the first time, there is
nothing to migrate — read "What a repo gets" below and skip the rest. Notes for older
releases move to [`CHANGELOG.md`](CHANGELOG.md) once superseded.

## Fixed in 4.33.1 — the OpenCode installer keeps the guard

Bugs the review benchmark found, none of which asks anything of a repo:

- `install-opencode.py` run again without `--guardrails` (after a `git pull`, say) no
  longer drops sdlc-guardrails: a file that lists it keeps it, and the success line names
  the plugins it wrote. `--uninstall` still takes it out.
- `--check` without `--guardrails` now fails when the file lists a guard from another
  checkout but not this one's, where 4.33.0 passed: a listed guard counts as one of this
  checkout's plugins. A setup step whose `--check` turns red after upgrading is seeing a
  stale guard path, and the check says so; run the installer once to replace it.
- On a `.jsonc` or unreadable file, `--uninstall` now says which entries to remove and
  `--check` says what to look for, instead of both telling you to add entries, and a
  guard the file names is in the list even when the file can't be parsed. A
  commented-out guard in a `.jsonc` doesn't count as named, and when the file can't be
  read at all the guard is listed with a note that whether the file names it is unknown.
- `/sdlc:gate` no longer says a rebase plus an edit is refused: it is a `manual` carry,
  the edit counting toward the 30 lines, as `record-gate.py` already treats it, and the
  text says what the tooling checks (the reason, the cap, new and binary files) and what
  it can't: whether the edit is code.
- `docs/opencode.md`'s Inspect open question no longer points at a deleted "option 1".

## New in 4.33.0 — Codex's tool working directory is the one the hooks judge

<!-- ponytail: the re-trust step lives only here, which only /sdlc:init step 0 reads; say it in a Codex SessionStart notice if a Codex user ever reports an ungated PR after an update -->
Nothing to do in the repo. On Codex, after the plugin updates its hooks show "Failed" until
they are trusted again in `/plugins` ([docs/hosts.md](../../docs/hosts.md), "Codex"); until
then the hooks below do not run. Codex runs a shell call in the directory it passes beside the command
(`workdir`), with no `cd` in the command text. The hooks judged their own working directory
instead, so on Codex a commit in a `/sdlc:plan` worktree armed no gate cycle and installed no
pre-push hook, and a `gh pr create` there was judged against the main checkout. The first
live Codex run found it (Codex 0.174.0). `auto-init-gate-cycle.py`, `enforce-sdlc-gates.py`
and `block-direct-gate-record.py` now start in that directory when the hook payload names one
(`tool_input.workdir` or `tool_input.cwd`, a plain path or a `file://` URI); a `cd` or `-C` in
the command still wins, and a named directory the hook cannot enter is said in its notice or
verdict rather than judged from the wrong place. This reaches Codex only: the pi and OpenCode
adapters pass the hooks the command text alone, so a worktree commit made through OpenCode's own
`workdir` argument still arms nothing there. Which key Codex's hook payload carries, or whether
it carries one, is read from Codex's docs, not from a recorded payload; a re-run of
`scripts/prove-chain.py --host codex` on 4.33.0 is what confirms the fix.

## Coming from 4.13 or earlier

Twenty-one releases (4.14 to 4.33.1) ship together. In upgrade order, what each one asks of an existing repo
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
- **4.33 — Codex's tool working directory is judged** (above). Nothing to do.
- **4.33.1 — the OpenCode installer keeps the guard** (above). Nothing to do.

Upgrade grumpy to **2.17** at the same time (**2.21** on OpenCode, for its plugin). sdlc 4.33 with an older grumpy still records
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
