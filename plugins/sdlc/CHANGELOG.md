# sdlc changelog

Version-specific migration notes older than the current release. `UPDATE.md` always covers
only the latest version (`/sdlc:init` reads it as step 0); an entry moves here once a newer
release supersedes it. Nothing reads this file programmatically — it exists so past behavior
changes stay discoverable without bloating either the README or `UPDATE.md`.
[History](#history) at the bottom keeps how Codex support was found, which the README no
longer carries.

## 4.39.0 — sdlc can keep agents out of the main checkout

`/sdlc:plan` opens a worktree, but nothing stopped an agent that skipped it from editing and
committing in the main checkout. Now a repo can opt in:

```sh
git config sharpen.requireWorktree true    # in the repo; false undoes it
```

An agent's file edits and `git commit` in the main checkout are then blocked, on Claude Code,
Codex, pi and OpenCode, with a reason that says how to open a worktree. Your own edits and
commits are never touched. Gitignored files stay editable, and a file written through the
shell is only caught at the commit. Update sdlc on every agent you use: one still on 4.38 or
earlier ignores the setting without saying so. Details:
[README](README.md#keeping-agents-out-of-the-main-checkout).

Nothing to do unless you want it. It adds a hook on file edits, which allows everything
while the setting is off.

## 4.38.0 — sdlc can protect the default branch; sdlc-guardrails is removed

sdlc said nothing about work done on the default branch: no cycle arms there, so a commit
and push to `main` met no gate. The git pre-push hook can now refuse it. Off by default:

```sh
python3 <sdlc>/scripts/install-pre-push.py --protect on    # in the repo; `off` undoes it
```

This sets `git config sharpen.protectDefaultBranch` and installs the hook, which refuses a
push that updates or deletes `main`, `master` or the remote's recorded default branch, from
any agent or terminal.
`SDLC_ALLOW_PUSH=1 git push` lets one through. Details, and what to do under husky, lefthook
or `core.hooksPath`: [README](README.md#protecting-the-default-branch).

The sdlc-guardrails plugin, whose per-agent hook guessed from the command text and missed a
plain `git push` and linked worktrees, is gone. If you had it:

- First, in each repo it protected, run `--protect on`. `/guard list` names them; if that is
  gone already, they are `protectedRepos` in `sdlc-guardrails.json` (in `$CLAUDE_CONFIG_DIR`,
  or `~/.claude`). `record-gate.py --init` and `--status`, and a commit on `main` through an
  agent, also print a note in such a repo until you run `--protect on` or `off`.
- If you used `/guard default-on`: `git config --global sharpen.protectDefaultBranch true`,
  then `--protect off` in each `unprotectedRepos` entry. It takes effect in a repo once its
  hook is from 4.38: run `install-pre-push.py` or `/sdlc:gate` there once.
- Claude Code: `claude plugin uninstall sdlc-guardrails`. On Codex, remove it in `/plugins`.
  On pi, `pi remove` it if you installed it on its own.
- OpenCode: rerun `install-opencode.py`, which drops its entry; in an `opencode.jsonc`, which
  it won't rewrite, delete the `guardrails.ts` line yourself. `--guardrails` is ignored now.
- Then delete `sdlc-guardrails.json`. `SDLC_ALLOW_MAIN` is no longer read.
- Update sdlc on every agent you use in a protected repo. They share one hook path, and an
  sdlc before 4.38 that runs last points it at scripts that don't know the setting.
- What changes: a commit on the default branch is no longer stopped, only its push.

## 4.37.0 — stale and missing managed blocks are flagged; `/sdlc:init --refresh`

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

## 4.36.0 — docs-only PRs get one docs review; README and changelog edits stop auto-carrying

A docs-only diff still uses the `tiny` cycle (tests, lint and typecheck vacuous), but the
cycle now also requires `grumpy-review`: run `/grumpy:review docs` once, then
`record-gate.py --verify review`. With grumpy 2.28 that pass runs only the `docs` aspect, in
one agent, and checks the diff's claims about the code against the tree at HEAD: paths,
commands, flags, exported names, and tables that map files to modules. Three docs-only PRs
on 2026-12-10 added "Shared code from rootstock" tables, two of them missing rows; no
reviewer read them because the tiny cycle skipped review (sharpen#110).

The cycle learns it is docs-only from the committed diff: at `--init tiny` when the diff
already is, from auto-init on the first commit, or else at the next `--record`, the review's
`--verify`, a push, or the PR hook, so recording the vacuous gates before the docs commit doesn't
skip the review. A tiny cycle on a small code change is unchanged (tests, lint, typecheck).
In a repo without grumpy a docs-only cycle can no longer complete: install grumpy before a
docs-only PR.

`--carry` no longer treats README, CHANGELOG, CHANGES or HISTORY as safe docs: a
capabilities row or a release note is a claim about the code. An edit to one after the
review gates carries only as `manual` with `--reason` (the 30-line cap applies), or the
review re-runs. LICENSE, NOTICE, COPYING, CONTRIBUTING, AUTHORS, prose under `docs/` and
raster images still carry as `docs`. The managed block's wording changed for both; re-run
`/sdlc:init` step 10 (or `agents_md.py`) to refresh it.

Nothing to do otherwise, except for a docs PR already in flight: a `tiny` cycle armed before
this version picks up the review at its next `--record`, `--verify review`, push or PR, so
run `/grumpy:review docs` on it before opening the PR.

## 4.35.0 — a changelog check at gate 1, for repos that publish versions

Opt-in: nothing changes in a repo that doesn't declare a changelog. `/sdlc:init` step 10
now asks whether the repo publishes versions from a root `package.json` or
`pyproject.toml` (the only manifests the check reads) and, on yes, passes
`--changelog CHANGELOG.md`, which adds a `### Docs` section to the managed block. In a
repo with that section, `scripts/docs_check.py` runs at gate 1 with no model call:

```
gate docs: FAIL
  package.json version 0.19.0 -> 0.20.0
  CHANGELOG.md: file not found
  fix: add CHANGELOG.md with a "## 0.20.0 (YYYY-MM-DD)" section (what changed, who should upgrade, breaking, migrations)
```

A version bump needs a non-empty `## <version>` section (no override); an `exports`/`bin`
or `[project.scripts]` change needs the changelog to change too, normally a line under
`## Unreleased`, unless `docs_check.py --reason "<why>"` waives it for that HEAD (`--status`
shows the waiver). `record-gate.py --record tests` runs the same check and refuses on a
failure, and `--carry` no longer carries a version bump as release bookkeeping while its
section is missing.

To opt an existing repo in, re-run step 10 with `--changelog <path>`, or run
`/sdlc:init` again. Leaving the flag off on a later re-run removes the section.

## 4.34.2 — hooks judge the directory Codex reports

Nothing to do in the repo; on Codex, trust the hooks again after the update. The
`SHARPEN_HOOK_DUMP` capture from 4.34.1 showed what Codex 0.175.0 sends for a shell call: no
directory in `tool_input`, and the directory the call ran in as the payload's top-level
`cwd`, while the hook process starts in the session's main checkout. A commit in a
`/sdlc:plan` worktree therefore armed nothing on every Codex run so far. `auto-init-gate-cycle.py`,
`enforce-sdlc-gates.py` and `block-direct-gate-record.py` now start in that `cwd` when
`tool_input` names no directory. When that `cwd` can't be entered, auto-init and enforce say
so; block-direct, which only refuses hand-recorded gates, falls back quietly. On Claude Code the
top-level `cwd` is where the hook already runs, so nothing changes there.

## 4.34.1 — hooks read Codex's shell payload, and can record what a host sends

Nothing to do. The live Codex run on 4.33.1 committed in a `/sdlc:plan` worktree and
the hooks, though trusted and run, armed nothing and said nothing: 4.33.0's workdir fix
reads `tool_name` `Bash` with `tool_input.command` a string, and Codex's commit did not match
that shape. `auto-init-gate-cycle.py`, `enforce-sdlc-gates.py` and
`block-direct-gate-record.py` now also accept Codex's `cmd` argument and a command given as
an argv list (`["/bin/zsh", "-lc", "<script>"]`), and read Codex's own shell-tool names
(`exec_command`, `shell`, `local_shell`, `unified_exec`) as `Bash`. The hooks are still
registered on the `Bash` matcher, so another name reaches them only if Codex matches its
shell to `Bash` while sending that name. Which of these Codex 0.174 sends is still unseen, so
those three hooks can now record their input: set `SHARPEN_HOOK_DUMP=<absolute path>` (a
relative one is ignored, so it can't land in the repo under review) and each
appends the raw payload it was handed to that file, one JSON line per call (the
SessionStart, Skill and Stop hooks record nothing). A PostToolUse payload carries the
command's output, so the file is created readable by you only; delete it after the capture.
`scripts/prove-chain.py` sets it for every step and summarizes the shapes it saw in the result.

## 4.34.0 — `/sdlc:test-gaps` and `/sdlc:test-critique` fold into review

Both commands are gone. `/grumpy:review`'s `tests` aspect (grumpy 2.25.0) now carries
the checks worth keeping from them: changed source with no covering test, assertions
that can't fail, tests with no assertion, mocks that replace the thing under test,
skips with no linked issue, shared state left behind, and vague titles. Review runs as
gate 3 on every `small-medium` and `significant` cycle, so these checks now run without
anyone remembering to ask for them. `/sdlc:test-flake` stays: rerunning a suite N times
is something a review can't do.

What changes for users: the checklist needs grumpy **2.25**. With grumpy 2.17 to 2.24 the
gates still record, but only review's old one-line `tests` aspect runs. A repo without grumpy
loses these checks; `gate.md`'s gate 1 note points a self-review at the checklist, but
nothing runs or records it. Review only looks at the diff, so for a whole-suite audit (the old
`/sdlc:test-critique --scope all`) run `/grumpy:survey --dimensions review`, which applies
review's aspect list, `tests` included, to the whole project (`--scope <path>` narrows it). If
a repo's own docs tell people to run `/sdlc:test-gaps` or `/sdlc:test-critique`, point them
at `/grumpy:review`, or at that survey for a whole-suite pass.
A repo that installed the SKILL.md copies (with `npx skills add`, say) should delete its
`test-gaps` and `test-critique` skill folders; an update doesn't remove them.

## 4.33.1 — the OpenCode installer keeps the guard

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

## 4.33.0 — Codex's tool working directory is the one the hooks judge

Nothing to do in the repo. On Codex, after the plugin updates its hooks show "Failed" until
they are trusted again in `/plugins` ([docs/hosts.md](../../docs/hosts.md), "Verifying Codex"); until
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

## 4.32.0 — the docs describe all four hosts as they are today

Docs only; the one optional step is below. sharpen's own READMEs, `AGENTS.md` and `docs/hosts.md`, and the
AGENTS.md managed block, now describe sharpen as plugins for four native hosts (Claude Code,
Codex, pi and OpenCode), with Claude Code as one of them, and the sdlc docs name OpenCode
wherever a host list left it out. One grumpy sentence (`/grumpy:audit`, on choosing a model
per subagent) still names only Codex and pi and sits on the checker's allowlist until
grumpy's own docs change. `/sdlc:gate` no longer names a host called fx. The README's account of how
Codex support was found moved to the "History" section at the bottom of this file.

`scripts/check-marketplace.py` in the sharpen repo now fails when a prose sentence lists two
or more native hosts without naming every one in `HOSTS` (`hosts.py`), so the next host
can't be half-documented. `HOSTS` rows for native hosts carry a `prose_names` key for it.

`/sdlc:gate` reports the AGENTS.md managed block as stale until you re-run `/sdlc:init`
step 10, which picks up its new wording (OpenCode's `session.idle` sweeps receipts too). It
changes nothing a gate does.

## 4.31.0 — `/sdlc:spec` folds into `/sdlc:plan`, `/sdlc:new` into `/sdlc:init`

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

## 4.30.0 — `/sdlc:audit --json`, and release tags

- **`/sdlc:audit --json`** prints the audit as one JSON document (schema version, repo,
  counts per severity, and every check with its id, pattern and finding) and nothing else,
  so a tool can audit many repos without parsing a table. Without the flag the table is
  unchanged, but it is now rendered from the same JSON by `scripts/audit_report.py`, which
  refuses an unknown check id or severity. Pattern 8's "is there a deploy at all" check is
  now named `P8`. Nothing to do.
- **Releases are tagged.** Each plugin version gets a `<plugin>-v<version>` tag (such as
  `sdlc-v4.30.0`) at the commit that bumped the version, so an install can pin a release
  instead of a commit. A tag is only created by a run after CI passed on main at or after
  that commit; the tagged commit itself may not have passed CI. Nothing to do.

## 4.29.0 — the portable protocol keeps only what decides something

Capability profiles and review-report attachment are gone. Neither changed an outcome: a
profile was recorded on the cycle "for diagnostics" while the tier alone decided which gates
were required, and an attached report blocked nothing. What stays is what the gate reads:
receipts, the per-host capability manifest, and the no-agent runner.

- **Removed flags.** `record-gate.py --profile`, `--capabilities-file` and `--attach-review`
  now exit 1 with a message saying what to do instead. Drop them from any script that passes
  them. `--init <tier>` alone arms the same cycle it always did, and the review gate records
  from grumpy's receipt (`--verify review`), as before.
- **Removed files.** `schemas/review-report.v1.schema.json` and its example, and
  `scripts/review_report.py`. `capabilities.py` keeps manifest validation only.
- **Old cycles still load.** A cycle that recorded a `profile`, `capabilities` or
  `review_report` key keeps working; `--status` no longer shows them, and the next `--init`
  drops them.
- **The no-agent adapters run the commands your repo declares.** `generic_adapter.py`,
  `openai_adapter.py` and `local_llm_adapter.py` read test, lint and typecheck from the
  AGENTS.md managed block, the same ones `/sdlc:gate` runs, for each of those the manifest
  lists. `x-host-command-map` still overrides one. A command marked "not configured" is
  skipped. Every command now runs from the repo root, as `/sdlc:gate` runs it, not from the
  directory you started the adapter in. They no longer fall back to `compileall` (which ran
  as both lint and typecheck), so a manifest that lists `lint` in a repo with no managed
  block and no mapped command now fails that gate and says why: run `/sdlc:init`, or map
  the command. With `openai_adapter.py` or `local_llm_adapter.py` a failed gate command
  also means no review or imagine pass runs, so in such a repo gates 3 and 5 stop recording
  until the block or the mapping is there.
- **A manifest no longer has to cover test, lint and typecheck.** The adapters used to exit 2
  without a complete "baseline profile"; now they run whichever of the three it lists.
- `docs/portable-core.md` is shorter: receipts, the manifest, state and the enforcement model.

## 4.28.0 — `/sdlc:secrets` states its rules and carries no one setup

`/sdlc:secrets` stays opinionated (1Password, a vault and a read-only service account per
tier) and now says so up front. It opens with the four rules it enforces: only `op://`
references in the repo, the chat and logs; one read-only credential per tier; a token is
stored the moment it prints; tokens expire.

- **The 1Password account comes from whoever runs it.** `--account`, or the signed-in `op`
  session (`op account list`); with several accounts it asks. The prod bootstrap template
  has a fourth placeholder, `{{account}}` (or `BOOTSTRAP_OP_ACCOUNT` at run time), and refuses to run
  until it is filled. It no longer assumes `my.1password.com`, which only fits an individual
  or family account.
- **The dev vault and token path are defaults.** `dev` and `~/.config/op/dev-token` are
  stated as defaults; the template reads `DEV_TOKEN_PATH`.
- **The dev service account is read-only by default.** Granting it `write_items` is now a
  stated exception, not the default.
- **Neutral examples**, and the "1Password Environments" wording is gone from the README,
  `/sdlc:init`, `/sdlc:new` and the pipeline spec: the scoping unit has always been a vault.
- **If you scaffolded `bootstrap-<repo>-prod-tier.sh` before,** nothing breaks: your copy
  keeps its hardcoded account. To pick up the new guard, add
  `ACCOUNT="${BOOTSTRAP_OP_ACCOUNT:-"<your sign-in address>"}"` and `ACCOUNT` to the placeholder loop,
  or regenerate it with `--scaffold-prod`.

## 4.27.0 — a hook that can't run never blocks, on any host

pi and OpenCode now follow Claude Code's contract for the hook scripts: only exit 2 is a
denial. If `python3` is missing, a script crashes, or it runs past its timeout, the call
goes ahead with a `[sharpen]` notice that it was not checked. Before this, pi blocked on any
non-zero exit, so one broken script stopped every shell call in the session.

- **Timeouts on pi and OpenCode.** Each script gets the timeout `hooks/hooks.json` gives
  Claude Code, read from that file, and is killed when it runs over, together with any
  `git` it started. Before, a hung script hung the call. The verdict comes from the
  script's exit, so a child it leaves running can't turn a deny into a timeout.
- **On pi the notice reaches the model too**, appended to the tool result, as well as the
  user through `ctx.ui.notify`, so a headless session sees it. The tool's own
  `structuredContent` (an MCP PR tool's URL and number) is kept.
- **Session start and the end-of-turn receipt sweep say when they can't run**: through
  `ctx.ui.notify` on pi, and as a `[sharpen]` stderr line on OpenCode.
- **Auto-init's messages follow Claude Code's PostToolUse rules.** Its exit-2 notice (the
  cycle-armed message, or a commit that left the branch ungated) is appended to the tool
  result on pi, where a headless model used to miss it, and to the output on OpenCode. Its
  exit-0 stderr, which Claude Code keeps in the debug log, is no longer shown.
- **Failing open is a trade-off.** A bug that makes `enforce-sdlc-gates.py` throw turns PR
  gating off on every host, with the notice as its only trace. Where that matters, set
  `git config sharpen.prePush block`: the pre-push hook only warns by default.
- **sdlc-guardrails 1.6.0** carries the same runner. Nothing to do on any host.
  `docs/hosts.md`, "When a hook can't run", has the table.

## 4.26.0 — an installer for OpenCode and Ramp Inspect

`scripts/install-opencode.py` writes the absolute paths of sharpen's OpenCode plugins
(4.25.0) into an `opencode.json`, so installing on OpenCode is one command, and a sandbox
image or setup step, such as Ramp Inspect's, can run it:

```sh
git clone https://github.com/buritica/sharpen /opt/sharpen && git -C /opt/sharpen checkout <commit>
python3 /opt/sharpen/plugins/sdlc/scripts/install-opencode.py
git config --global sharpen.prePush block
```

- **Targets:** the user's global config by default, `--project DIR` to commit one with a
  repo, `--config PATH` for anything else. `--guardrails` adds sdlc-guardrails,
  `--uninstall` takes sharpen out, `--check` verifies without writing.
- **Safe to re-run.** Other keys and plugins are kept, entries from another sharpen checkout
  are replaced, and a file that isn't plain JSON (an `opencode.jsonc` with comments) is
  never rewritten.
- **Nothing to do on other hosts.** `docs/opencode.md` has the Inspect recipe and the open
  questions about Inspect itself. The grumpy benchmark also gains `--host opencode`.

## 4.25.0 — OpenCode support, for Ramp Inspect

sdlc ships an OpenCode plugin, `opencode/sdlc.ts`. OpenCode is the agent Ramp's Inspect
runs in its sandboxes, and it has no Claude hooks, so the plugin maps OpenCode's own
hooks onto the same scripts: `tool.execute.before` blocks an ungated PR on every
`pr_paths` path (bash and `<server>_create_pull_request` MCP tools), `tool.execute.after`
arms a cycle on the first commit, and `session.idle` sweeps grumpy receipts, so gates 2
to 6 record on their own. A denial throws, which skips the call and gives the model the
missing gates. There is no human override prompt. Only a denial (exit 2) blocks: if a
script can't run (no `python3` in the image, a crash), the call goes ahead with a
`[sharpen]` notice that it was not checked, so make sure the image has `python3`.

- **Nothing to do on Claude Code, Codex or pi.**
- **On OpenCode**, list the plugin file's absolute path in `opencode.json`'s `plugin`
  array, with grumpy's `opencode/grumpy.ts` beside it. The plugins register their skills
  and the `/sdlc:*` and `/grumpy:*` commands themselves. `docs/opencode.md` has the
  install, the event mapping, and the open questions about Inspect.
- **The TS adapter test wrapper is renamed** to `scripts/tests/test_ts_adapters.py` and
  runs both the pi and OpenCode tests. This only matters inside the sharpen repo.

## 4.24.0 — a restack that resolved a conflict can carry

`record-gate.py --carry --reason "<what the resolution did>"` now covers a restack that had to
resolve a conflict (sharpen#65). Before, a rewrite carried only when git replayed it cleanly or
the branch's own changed lines came out byte-for-byte the same, so two stack layers editing one
line (a README line that lists the scripts, say) left the upper layer's gates stale after every
restack, even when the resolution just kept both edits.

- **With `--reason`, a rewrite can carry as `manual`.** The lines counted are those where the
  branch's own +/- lines differ from the reviewed ones (a line diff of the two patches, file by
  file), against the same 30-line cap that covers every manual carry in the cycle. What the
  layers below changed elsewhere never counts, and neither does renumbered release bookkeeping
  that would carry on its own. A line both layers edited counts on both sides of the branch's
  patch, so one conflicting line spends 4. It still cannot add a file or change a binary one. The reason is recorded and shown in
  `--status`, and tests, lint and typecheck re-open as after every carry.
- **Without `--reason`, the refusal names the flag**, as it already did for commits on top.
- **Nothing to do in an existing repo.** Re-run `/sdlc:init` step 10 to pick up the reworded
  carry line in the AGENTS.md block, or leave it: the old line is still true.

## 4.23.0 — the no-agent adapters run imagine too

`openai_adapter.py` and `local_llm_adapter.py` now run grumpy's imagine pass as well as its
review: when the manifest declares `imagine`, they run grumpy 2.17's `scripts/oneshot.py
imagine` after the review, which builds its prompts from grumpy's `commands/imagine.md`,
saves `.sharpen/grumpy/<branch>/imagine.md` and leaves a receipt, so
`record-gate.py --verify imagine` records gate 5 and `--status` says
`(via oneshot: <provider> <model>)` next to it.

- **Only a manifest that declares `imagine` changes.** Without it, the adapters behave as in
  4.22. With it, they need grumpy 2.17 or newer (an older grumpy's `oneshot.py` refuses
  `imagine` with exit 2), and check for it up front (below).
- **A review that earns nothing no longer ends the run.** Review and imagine are separate
  gates, so the imagine pass still runs, and the adapter exits 1. A setup error (exit 2: a
  bad key, model or URL) still stops both.
- **Imagine runs on the same commit as review, before any fix.** Nobody runs `/grumpy:fix`
  between them on this path, so the imagine report and receipt cover the pre-fix commit.
  That is deliberate (one run, both reports), not the agent chain's review → fix → imagine
  order. Once you commit fixes, imagine's gate sits on an older commit than `HEAD`, and
  while it is the last review gate recorded the PR is blocked as stale; re-run the adapter
  on the new `HEAD` so both passes see the fixed code.
- **`generic_adapter.py` skips `imagine` too.** An `adversarial` manifest no longer needs a
  shell command mapped for `imagine`; the adapter says the pass comes from grumpy.
- **An existing `x-host-command-map` entry for `imagine` (or `review`) is now ignored.** All
  three adapters skip it and log a line saying `x-host-command-map` maps it and that command
  is ignored. `openai_adapter.py` and `local_llm_adapter.py` run grumpy's paid `oneshot.py
  imagine` in its place, and `generic_adapter.py` runs neither. Remove the entry, or drop
  `imagine` from the manifest to keep the adapters from calling the API for it.
- **Declaring `imagine` needs grumpy 2.17.** The adapters check for grumpy's
  `scripts/oneshot_prompts.py` before any gate command runs, and stop with exit 2 naming
  grumpy 2.17 when it is missing, rather than paying for the review first.
- **The benchmark measures this path.** `scripts/bench-grumpy.py run --host oneshot` (in the
  sharpen repo) runs `oneshot.py` on the same fixtures as Claude Code, Codex and pi. No
  real-model numbers are recorded yet.

## 4.22.0 — the no-agent adapters run grumpy's review

`openai_adapter.py` and `local_llm_adapter.py` no longer send a prompt of their own. After
the manifest's gate commands pass, they run grumpy 2.16's `scripts/oneshot.py review`, which
builds its prompts from grumpy's `commands/review.md`, saves a real report to
`.sharpen/grumpy/<branch>/review.md` and leaves the same receipt an agent host leaves. So
`record-gate.py --verify review` now records gate 3 from them, and `--status` names the path:
`grumpy-review — <time> (via oneshot: openai gpt-6.2-astra)`.

- **They need grumpy 2.16 or newer when the manifest declares `review`.** Set
  `GRUMPY_PLUGIN_ROOT` to the grumpy plugin folder or pass `--grumpy <path>`; without it,
  or with an older grumpy there (no `scripts/oneshot.py`), they stop with exit 2 before
  running any gate command, naming the path they tried. A manifest without `review` runs
  the gate commands with no grumpy at all.
- **New variable names.** `SHARPEN_LLM_URL`, `SHARPEN_LLM_MODEL` and `SHARPEN_LLM_API_KEY`
  replace `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL` and `LOCAL_LLM_API_KEY`, and `SHARPEN_LLM_MODEL`
  replaces `OPENAI_MODEL`. The old names still work for now and print a deprecation line.
  One precedence change rides along: the variable (`SHARPEN_LLM_MODEL`, or a legacy name
  mapped to it) now beats the manifest's `provider.model`, where before the manifest beat
  `OPENAI_MODEL`/`LOCAL_LLM_MODEL`. A repo that sets both switches to the variable's model
  on upgrade; unset one. The adapter says on stderr when the variable overrides a
  manifest model.
- **No more `gpt-4o-mini` or `llama3.1` defaults.** The model is `SHARPEN_LLM_MODEL`, else
  the manifest's `provider.model`, else, for OpenAI only, grumpy's `models.yaml`
  (`analysis.openai`, currently `gpt-6.2-astra`, unverified until measured). A local
  server has no default and needs a model named. Whatever is named goes to the provider
  as its model id; OpenAI and Ollama answer an unknown one with 404, which oneshot treats
  as a setup error, so a placeholder in the manifest exits 2 before anything else is spent.
- **`generic_adapter.py` no longer attaches a "review" report.** It runs the gate commands
  and prints PASS/FAIL (a FAIL is followed by the command's output); a gate summary was
  never a review. `record-gate.py --attach-review <path>` still attaches a report you
  produce yourself.

## 4.21.0 — plans and reports move out of `.claude/`

Plans and specs are now written to `.sharpen/sdlc/<branch>/`, and grumpy 2.15 writes its
reports and pass receipts to `.sharpen/grumpy/<branch>/`. Headless Claude Code refuses to
write under `.claude/`, which it treats as its own configuration, so a pass run with
`claude -p` printed its report instead of saving it. `.sharpen/` already held gate state,
and no host treats it specially.

- **Nothing to migrate.** The old `.claude/sdlc/` and `.claude/grumpy/` folders are still
  read, and never written. A receipt in both places counts by whichever copy is newer. A
  plan or `fix.md` that only exists in the old folder is copied into `.sharpen/` the first
  time a pass appends to it (its Settled and Deferred entries come along). Other reports,
  specs and `base.json` are read from the new folder first and the old one when the new
  copy is missing.
- **Rolling back** to sdlc 4.20 and grumpy 2.14 means copying back what was written since,
  because they read only `.claude/`. Run this in each worktree that holds work in progress
  (`/sdlc:plan` worktrees included); `-p` keeps the reports' mtimes, so grumpy 2.14 doesn't
  count a copied report as freshly saved:
  `mkdir -p .claude/sdlc .claude/grumpy && cp -pR .sharpen/sdlc/. .claude/sdlc/ && cp -pR .sharpen/grumpy/. .claude/grumpy/`.
- **Upgrade grumpy to 2.15 with this release.** They share the path contract. With an
  older grumpy, receipts still record (the fallback above), but `/grumpy:review` and
  `/grumpy:imagine` look for the plan only under `.claude/sdlc/`, so they miss a plan this
  version wrote, and its `diff_base.py` misses the stack base (`base.json`) and resolves the
  base on its own (sdlc 4.21 removes a legacy `.claude/sdlc/<branch>/base.json` whenever it
  writes the new one, so an older grumpy never reads a stale one).
- **`/sdlc:init` adds `.sharpen/sdlc/` and `.sharpen/grumpy/` to its ignore block.** Both
  folders also ignore themselves when created, so a repo that skips init stays clean.
  `.sharpen/` as a whole is still never ignored, because `.sharpen/simplify.json` and
  `.sharpen/models.yaml` are committed. The `.claude/sdlc/` and `.claude/grumpy/` lines stay, for checkouts that
  still hold old files there.
- **A team that commits its plans** keeps the ones already tracked under `.claude/sdlc/`.
  New plans land in `.sharpen/sdlc/`, which ignores itself; put `!*` in
  `.sharpen/sdlc/.gitignore` (deleting it doesn't last) to commit them there.
- `/sdlc:plan` worktrees stay under `.claude/worktrees/`. `git worktree add` creates them
  from a shell, which Claude Code's check on its file tools doesn't cover.

## 4.20.0 — CI no longer checks gate state

`ci-validate.py` and the `gates` CI job it backed are gone. They read the gate store in CI,
but the store is gitignored, so the job never had a store to read and always passed. sharpen
is local and pre-PR: the gate chain runs on your machine and blocks the PR (every path 4.16.0
gates, plus the pre-push floor); CI checks the code through `ci-pass`, and never gate
evidence.

- **If your CI has a `gates` job** that runs `plugins/sdlc/scripts/ci-validate.py`, delete
  the job and drop it from `ci-pass`'s `needs`. `/sdlc:init` never scaffolded one and the
  script only ever existed in sharpen's own checkout, so most repos have nothing to do.
- `record-gate.py --attach-review` and `--status` are unchanged: an attached review report is
  still shown locally.
- The README, this plugin's README, `docs/portable-core.md` and `/sdlc:gate` now describe
  the local gate as the product and state its limit: opt-out per branch, not adversarial.

## 4.19.0 — the gate runs the commands AGENTS.md declares

`/sdlc:init` (step 10) writes the repo's test, lint, format and typecheck commands into
the AGENTS.md managed block, but `/sdlc:gate` ignored them and re-detected from its own
table. On a repo whose real runner isn't the obvious one (this repo runs
`python3 scripts/run-tests.py`; the table said `pytest`), the gate ran something other
than what the repo says it runs.

- `/sdlc:gate` now reads the block first, through the new `scripts/declared_commands.py`
  (prints the declared commands as JSON; "not configured" reads back as null).
- **AGENTS.md wins** when it and the detection table disagree. The table only fills a
  command the block leaves null, or all of them in a repo with no block.
- The gate names the source of each command in its mode line, e.g.
  `Commands: AGENTS.md (test, lint); detected (typecheck)`.
- A block stamped by an older sdlc is still read (it is still the repo's declaration).
- A declared command whose program isn't installed (`command -v` can't find it) is
  reported as a wrong declaration: the gate runs the detected command for that run and
  suggests re-running `/sdlc:init` step 10. A declared command that starts and then
  fails fails the gate, whatever its exit code. Declared commands run from the repo root.
- Monorepo entries (`web: bun test`) run per area, split at the first colon; `format` is never run by a gate;
  shellcheck still runs alongside a declared `lint` that doesn't include it.
- A line edited inside the markers past parsing (`make test (needs docker)`, an item
  without backticks, `- Test:`, a duplicate entry) is reported as unreadable and falls
  back to detection, instead of failing silently.

**What an existing repo needs to do:** nothing. A repo without the block behaves exactly
as before. A repo with one now runs what it declares; if a declared command is wrong or
out of date, fix it by re-running `/sdlc:init` step 10, not by editing inside the markers.

## 4.18.0 — artifact folders keep themselves out of git

Gate state lives in `.sharpen/data/` (since the neutral-root move), but `/sdlc:init`'s
ignore block still listed only the `.claude/` folders, so a repo initialised by an earlier
version can have its gate state untracked and one `git add -A` away from a commit. And a
repo that never ran init (the auto-init hook arms a cycle on the first commit anyway, and
grumpy runs without sdlc) had nothing ignored at all.

- Every folder sharpen writes inside a repo now **ignores itself** when it is created:
  `.sharpen/data/`, `.claude/sdlc/`, `.claude/grumpy/` and `.claude/worktrees/` each get
  a `.gitignore` holding `*`. This works on every host, needs no init, and an existing
  folder gets the file on its next write. `.sharpen/` itself never gets one, because the
  committed `.sharpen/simplify.json` lives there.
- `/sdlc:init`'s ignore block adds `.sharpen/data/`, checks coverage with
  `git check-ignore` instead of by eye, and never adds a blanket `.sharpen/`.
- The top-level pi bundle's version now moves with sdlc, and `check-marketplace.py`
  enforces it (it had drifted to 4.12.1). The pi install URLs point at
  `github.com/buritica/sharpen` instead of a placeholder.

**What an existing repo needs to do:** nothing required; the next gate write adds
`.sharpen/data/.gitignore`. To make the repo's own `.gitignore` say so too, re-run
`/sdlc:init` (it appends only the missing `.sharpen/data/` line) or add it by hand. If
`git status` already shows `.sharpen/data/` as untracked, it clears on the next write.
A repo whose live gate state is still in the legacy `.claude/data/` gets no self-ignore
there (sharpen shares that folder and never marks it); keep its `.gitignore` line.
A repo that already *committed* any of these folders has to untrack them once: an
ignore file never untracks anything, so a tracked `gates.json` or `review.md` keeps
showing as modified, and a grumpy receipt refuses a dirty tree. Run
`git rm -r --cached .sharpen/data .claude/sdlc .claude/grumpy` (whichever exist) and
commit that.
Also dropped from this repo's own `.gitignore`: `.pr-body.md`, which nothing writes any more.

Two side effects of the folders now being *ignored* rather than merely untracked:

- `git clean -fdX` (a common `make clean`) now removes gate state and grumpy receipts in a
  repo that never ran init, as it already did in repos that did. A cycle cleaned that way
  loses its recorded gates; re-run the chain.
- A team that commits plans under `.claude/sdlc/` keeps the ones already tracked, but new
  ones are skipped by `git add -A`. Deleting `.claude/sdlc/.gitignore` doesn't last (the
  next command puts it back); replace its contents with `!*` instead, or `git add -f`.
- A plain `git worktree remove` (what `/sdlc:ship` runs) used to refuse a worktree
  holding untracked plans and reports. Now that they're ignored, it succeeds and deletes
  them with the worktree. Copy anything worth keeping out of `.claude/sdlc/<branch>/` or
  `.claude/grumpy/<branch>/` before shipping.

Update grumpy alongside (2.12.0+) so its report folder ignores itself too.

_From 4.21 the per-branch folders are `.sharpen/sdlc/` and `.sharpen/grumpy/`. Everything
above applies to them the same way: a team that commits plans puts `!*` in
`.sharpen/sdlc/.gitignore`, and `git rm -r --cached` names the new folders._

## 4.17.0 — a finished chain stops re-running (sharpen#37)

A two-line fix once took 13 gate rounds. Five changes cut the rounds that review nothing new:

- **The chain is done when every gate shows recorded.** `gate.md` used to list "fixes from
  review/imagine" as changes that reset the chain, though those fixes are gates 4 and 6
  of it. It now says plainly: don't re-run review to check gate 4's or gate 6's own fixes.
- **`record-gate.py --carry`.** When a commit after the last review gate makes the chain
  stale, `--carry` checks whether it could have changed what the review saw. It carries
  the review gates over a clean rebase (the branch's own changed lines are unchanged; context a lower
  layer rewrote around them doesn't count),
  release bookkeeping (version fields and release notes renumbered while restacking), a
  change to trailing whitespace or blank lines only, safe docs (READMEs, changelogs, prose under `docs/`, images,
  never a command, skill, template, hook or other file an agent executes), or a small
  comment, docstring or wording fix with `--reason` (at most 30 changed lines, no new files). A carry
  is recorded as a carry and shown in `--status`, and it re-opens tests, lint and
  typecheck. Anything else still needs a reset. `/sdlc:ship`'s rebase note now points
  at it.
- **A review base for stacked branches.** The chain resolves the base your branch's
  review covers: `record-gate.py --set-base <branch>` (a branch name, never `HEAD` or the
  branch itself; `--set-base auto` unpins it), else the open PR's base (via `gh`),
  else the branch's local upstream parent, else main. `--carry`, the round counter and
  `--status` use it, and grumpy 2.11+ passes read it from `.claude/sdlc/<branch>/base.json`,
  so a stacked branch no longer reviews (or edits) the layers below it. With an older
  grumpy the passes still diff against the default branch. `--carry` takes the reviewed
  patch against the base it was reviewed on, so a parent that moved between review and
  restack is not read as the branch's own change (`--carry --reviewed-base <ref>` names
  that base for a cycle armed before 4.17).
- **One fix run earns one fix gate.** A fix receipt that earned one fix gate can't earn
  the other; grumpy 2.11+ writes `fix-review.json` and `fix-imagine.json` separately.
- **An advisory round counter.** Each `--init` that replaces a cycle with earned skill
  gates is a new round. From round 2, `--init` and `--status` say which round it is and
  how much the branch grew since round 1; from round 3 they suggest shipping and filing
  the rest, or splitting. It never blocks. `--init <tier> --new-rounds` starts the count
  over (a reused branch name, say).

**What an existing repo needs to do:** re-run `/sdlc:init` to refresh the managed
`AGENTS.md` block, which now carries the completion rule and `--carry`. Nothing else: the
store gains a `rounds` key on the next `--init` (or auto-init) and a `carries` key on
the first `--carry`, and older cycles read fine. Only 4.17.0 and later read carries: restart sessions,
update pi, and run `/sdlc:gate` once to refresh the pre-push hook, or an older copy will
still call a carried chain stale.

_From 4.21 receipts, reports, plans and `base.json` live under `.sharpen/grumpy/` and `.sharpen/sdlc/` instead of `.claude/`; see `UPDATE.md`._

## 4.16.0 — every way to open a PR is gated, plus a git pre-push floor

The PR gate used to recognize one thing: a Bash call that ran `gh pr create`. Now one
shared detector (`scripts/pr_paths.py`) feeds the same missing-and-stale check from:

- `gh pr create` and its built-in alias `gh pr new`; `gh api` POSTs to
  `repos/<o>/<r>/pulls` and the graphql `createPullRequest` mutation; `glab mr create`;
  `hub pull-request`; `git push -o merge_request.create`.
- Claude Code's `Monitor` tool, which runs shell commands outside the `Bash` matcher.
- MCP `create_pull_request` / `create_merge_request` tools on Claude Code and Codex (a
  second `PreToolUse` matcher in `hooks/hooks.json`) and on pi (the `tool_call` handler
  now passes those tools through, not only bash).

Three bypasses inside the old path are closed: `gh pr new`, a head the shell expands
(`--head "$(git branch --show-current)"`, `$B`, xargs' `{}`), and `--head HEAD`/`@`. Each
used to read as an unknown branch, so "no cycle, allow". They now resolve to the branch
checked out in the working directory. When the session's cwd isn't the PR's checkout (an
MCP call, `gh pr create -R owner/repo`, a cloud session sitting above several repos), the
hook finds the checkout whose remote matches instead of missing the store. If no remote
matches and the cwd is itself a checkout, that checkout is judged, so a `-R` spelling
never turns into "allow" from inside a gated repo. A checkout whose own store has a cycle
for the PR's branch is always the one judged, so from a gated fork, `-R upstream/repo` can't
be redirected to a sibling clone of the upstream. MCP tools are read for the head under
`head`, `source_branch`, `sourceBranch`, `sourceRefName` (Azure DevOps, `refs/heads/x`),
`headRefName` or `head_branch`; one that names none of them is judged on the cwd's branch,
with a note saying so. An MCP PR for
a branch with no cycle is still allowed, as before, but now says so: a branch pushed only
through MCP never had a local commit to arm one.

**The git pre-push floor.** `scripts/install-pre-push.py` runs on every `/sdlc:gate`, and
auto-init runs it whenever it arms a cycle on a first commit (the arming message says so
the first time). It
puts a small path-free shim in the repo's common hooks dir (every worktree gets it) and
records the plugin's scripts dir in `git config sharpen.sdlcScripts`. On each push it runs
the same check for every pushed branch that has a cycle. This catches what no tool hook
sees: `make pr`, scripts, gh aliases, `curl`, and a push followed by the web UI. It reaches
an instructions-only host (Gemini, Cursor, Copilot) only when the sdlc scripts are already
installed on that machine and the shim is in that repo, for example by a Claude Code, Codex
or pi session: `npx skills add` ships no scripts, so it can't install the floor itself. A
`git push origin HEAD` (how `/sdlc:ship` pushes) is checked against the checked-out branch. It **warns by default**. `git config sharpen.prePush block` makes it refuse
the push, with `SDLC_ALLOW_PUSH=1 git push` as the one-shot escape. `off` silences it. A
corrupt gate store or an error in the script lets the push through with a message, even in
block mode. It never overwrites another hook. If husky or `core.hooksPath` own your hooks,
it prints one line to add to theirs. That line exits 0 on a machine without sdlc configured,
also under `sh -e` (husky v9) or `set -e`, so it is safe in a committed `.githooks/`; with a
stale `sharpen.sdlcScripts` it prints one "skipped" line. For lefthook, which regenerates its
hook files, it prints a `lefthook.yml` command with `use_stdin: true` instead. The shim also
lets the push through, with a message, when `python3` isn't on the hook's PATH.

**`/sdlc:ship` no longer commits after the chain.** The up-to-date check now says to
rebase before `/sdlc:gate`, and the post-PR step that committed `plan.md` (a gitignored
file) is gone, since any commit after the chain makes the review gates stale.

**What an existing repo needs to do:** nothing for the tool hooks. They arrive with the
plugin update. The pre-push shim is installed the next time a cycle is armed or
`/sdlc:gate` runs, or right away with `python3 <sdlc>/scripts/install-pre-push.py`. After a
plugin update, `install-pre-push.py --check` reports a shim pointing at an old cache dir as
`stale`; the next `/sdlc:gate` refreshes it. Delete
`.git/hooks/pre-push` to remove it.

## 4.15.0 — each host declares itself, and plugin paths resolve everywhere

- **Plugin paths in skill text work on Claude Code again.** Claude Code fills in only the
  braced `${CLAUDE_PLUGIN_ROOT}` in a plugin's command text and does not export it to the
  agent's shell, so the unbraced `$CLAUDE_PLUGIN_ROOT` calls in `/sdlc:gate` pointed at
  `/scripts/...`. Every plugin path is now spelled with the plugin's own variable first,
  `${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}`, and `scripts/check-marketplace.py` enforces it.
- **pi stops sharing one plugin root.** The pi extension used to set `CLAUDE_PLUGIN_ROOT` to
  sdlc's directory for the whole process, so grumpy's simplify and fix looked in the wrong
  plugin. It now exports `SDLC_PLUGIN_ROOT` and `SHARPEN_HOST=pi`, and no extension sets the
  shared name.
- **The capability manifest names the real host.** `scripts/claude-session-start.py` is now
  `scripts/session-start.py`. It writes `.sharpen/data/capabilities.<host>.json`, with the
  host from `SHARPEN_HOST`, else Claude Code's `CLAUDECODE=1`, else `unknown` (Codex reports
  `unknown` until a signal is verified). It also records `x-recording` (does this host sweep
  receipts by itself) and `x-receipts` (does the installed grumpy write them), and lists
  `simplify` as a capability.
- **Auto-init says how gates record on this host.** The arming message tells a Claude Code
  or pi session that receipts record at the end of the turn, and anyone else to run
  `record-gate.py --verify <pass>` after each pass. It names the detected host and prints
  the absolute path of `record-gate.py`. It names any grumpy pass the manifest lacks, except
  `simplify` in a pre-4.15 manifest, which predates that capability. With a grumpy older than 2.9.0 on Claude Code, it arms an event-only cycle
  (Claude Code's `Skill` event can stamp it) instead of a receipt-backed one that could
  never complete. Other hosts have no such event, so they keep the receipt-backed cycle and
  are told gates 2-6 can't record until grumpy is upgraded to 2.9.0+ (`--attest` per gate
  as a last resort).
- **Profiles don't change tiers, and the docs now say so.** `docs/portable-core.md` claimed
  a host must not auto-arm a profile it can't complete; the code never did that, and with
  receipts it shouldn't. The `claude-enforced` profile, which the code never had, is gone
  from the docs.
- **A host support matrix**, [`docs/hosts.md`](https://github.com/buritica/sharpen/blob/main/docs/hosts.md), generated from
  `scripts/hosts.py`, says what Claude Code, Codex, pi and the instructions-only hosts
  (Gemini, Cursor, Copilot, `npx skills add`) each do (sharpen#46).

**What an existing repo needs to do:** nothing. A Claude Code session started before the
upgrade still has its old `capabilities.claude.json` read until the next session writes
`capabilities.claude-code.json`; both live under the gitignored `.sharpen/data/`. Upgrade
grumpy (2.10.0) and sdlc-guardrails (1.4.5) alongside sdlc.

## 4.14.0 — skill gates record from receipts, on every host

Gates 2 through 6 (`simplify` and the grumpy passes) used to be stamped by a `PostToolUse`
hook on the `Skill` tool call. That fired when the skill's instructions loaded, before any
work ran (sharpen#53), it did not fire at all on a cached repeat call (sharpen#52), and
hosts with no such event (Codex, fx, pi) could not record the gates without `--attest`.

A new gate cycle is now **receipt-backed**:

- Each grumpy pass (needs grumpy 2.9.0+) ends by writing
  `.claude/grumpy/<branch>/receipts/<pass>.json`, naming the branch, its current HEAD and
  the sha256 of the report the pass saved. A receipt whose report is gone doesn't count;
  one whose report changed afterwards records with a warning.
- `record-gate.py --verify <simplify|review|fix|imagine|all>` records the gate from a
  receipt that names a commit on the branch (HEAD, or an ancestor once a later fix has
  committed), is newer than the cycle, and (for a fix gate) is newer than the receipt
  of the pass it follows. It works the same on every host.
- Claude Code runs the same check on its `Stop` hook and pi on `agent_end`, so nothing
  extra is needed there. The `Skill` hook still fires, but now only records once the
  receipt exists.
- `enforce-sdlc-gates` blocks `gh pr create` when the last review gate was earned on
  an older commit than HEAD, and names the stale gates. Re-run the chain on the new
  HEAD. A rebase counts, so rebase before the chain (`/sdlc:ship` now says so).
  `--status` and `--oneline` show the same warning, so it doesn't surface first at
  `gh pr create`.

**What an existing repo needs to do:** nothing. A cycle that was already open keeps the old
event-only recording until it is re-initialised, and receipts are written under the
already-gitignored `.claude/grumpy/` directory. Update grumpy alongside sdlc: an older
grumpy writes no receipt, so `--verify` will say "no receipt yet". To keep event-only
recording for new cycles, set `SDLC_GATE_EVIDENCE=events`.

_From 4.21 receipts, reports, plans and `base.json` live under `.sharpen/grumpy/` and `.sharpen/sdlc/` instead of `.claude/`; see `UPDATE.md`._

## 4.13.0 — `/sdlc:ship` drops the post-merge confirmation loop

`/sdlc:ship` no longer runs a post-merge confirmation window; that loop was specific to one
consumer repo, which now owns it in its own `.claude/skills/sdlc/SKILL.md` overlay. Nothing
in an existing repo needs to change. (This release shipped without an `UPDATE.md` section;
4.14.0 adds this note retroactively.)

## 4.12.2 — the Rust lint reference lints test code

`templates/stacks.md` told `/sdlc:init` to render `cargo clippy -- -D warnings`, which does not lint test code. It now renders `cargo clippy --all-targets -- -D warnings`. A repo initialised under 4.12.1 or earlier therefore has a documented lint command weaker than the one this version renders; re-running `/sdlc:init` updates the `Commands` block (edits outside the `sdlc:begin`/`sdlc:end` markers are untouched). Nothing in an existing repo breaks — the stricter flag only adds coverage, and a repo whose test code already passes it sees no change. Repos that want the stricter form now without re-running init can edit the `lint:` line themselves.

## 4.12.1 — host-neutral skill-gate completion adapters

Automatic skill-gate recording now has a host-neutral `record_skill_completion()` interface. The Claude `PostToolUse` hook is a thin adapter over the shared route resolution, ordering, invalidation, and atomic store write behavior. A future host adapter must call it only from a trustworthy successful post-skill callback; it must not turn arbitrary manual recording into hook evidence. fx and Codex currently have no such Sharpen callback, so their documented reason-required `record-gate.py --attest` fallback remains unchanged.

## 4.12.0 — deferring findings with `ponytail:` markers

`/grumpy:fix` (a `grumpy` 2.7.0+ requirement, not something this plugin implements itself) can now defer a non-critical finding into a `ponytail:` comment instead of forcing a fix at review time, and `--file-issues` can open a GitHub issue for the ones that need one. Gates 4 and 6's "all critical findings resolved" pass criterion is unchanged — a deferral is never accepted for a Critical finding, on this repo or any other consuming sdlc. Nothing about the gate keys, the store, or the enforcement hook changed; this is purely about what counts as "resolved" for a Serious or Questionable finding. See the grumpy plugin's own README, "Deferring findings", for the full eligibility table.

Moved here from `UPDATE.md` by 4.12.2, which superseded it. It had been left in place when 4.12.1 released, so for one release the file claimed to cover v4.12.0 while the plugin shipped 4.12.1 — this entry corrects that rather than quietly dropping the notes.

## 4.11.0 — the contract lives in AGENTS.md

Step 10 of `/sdlc:init` used to append a three-line gate reminder to `CLAUDE.md` and nothing
else. It now renders `templates/agents-sdlc.md` with the toolchain it derived and upserts the
result into `AGENTS.md` between `<!-- sdlc:begin -->` / `<!-- sdlc:end -->` markers, and makes
`CLAUDE.md` include it via `@AGENTS.md`. On a repo that already has sdlc scaffolding, re-run
`/sdlc:init`: the block is added (or replaced, if a previous 4.11 run wrote one), hand-written
content in either file is preserved, and the old `## Run gates before every PR` section in
`CLAUDE.md` is removed because the block carries it. `scripts/agents_md.py --root . --check`
shows drift without writing; with no other flags it only compares the version stamped inside
the block against the installed sdlc, and `/sdlc:gate` runs that check once per cycle.

## 4.10.4 — `/simplify` replaced by `/grumpy:simplify`

The gate-2 recorder was a Claude-Code-only bundled skill, invisible to every other host —
unlike gates 3-6, which have always come from the portable `grumpy` plugin. The `simplify`
gate *key* is unchanged (stored JSON, `--record`/`--attest` arguments, all identical); only
the skill that records it changed. Re-running the chain after this upgrade means running
`/grumpy:simplify` where older docs still say `/simplify`.

## 4.5.0 — docs-only commits auto-arm `tiny` instead of `small-medium`

`auto-init-gate-cycle.py` now diffs the branch against `origin/main`/`origin/master`
(falling back to local `main`/`master`) before arming a *new* cycle, and picks `tiny` when
every changed file matches a docs/text/asset allowlist. This only affects the tier a *new*
cycle starts at — an in-flight cycle is untouched, and the tier is decided once, at arm time;
a docs-only first commit followed by a real code commit does **not** auto-upgrade the tier
back to `small-medium` (same as any other post-gate change, a manual
`/sdlc:gate --init small-medium` is required). If you were relying on every branch starting
`small-medium` regardless of content, that assumption no longer holds for docs-only branches.

## 4.2.1 — skill-gated gates are enforced in the store

Until 4.2.0 the block on manually recording `simplify`/`grumpy-*` lived only in the
PreToolUse hook, so any form it couldn't parse — an `eval`, an inline `python3 -c`, a
generated script — recorded the gate. Those gates are now refused by `record_gate()` itself.
Four things to know (`/simplify` below is this release's actual command name, later replaced
by `/grumpy:simplify` in 4.10.4):

- An in-flight cycle needs no migration; the store format is unchanged and the remaining
  gates record normally when their skills run.
- A one-line fix after the chain completes really does mean re-running `/simplify` and the
  `grumpy` skills, since there is no longer a way to hand-stamp the re-run.
- Piping a payload to `auto-record-skill-gate.py` from Bash is now blocked; call it from
  python if you are testing the hook.
- **If you don't have `/simplify` and grumpy installed, this is the release where that stops
  being survivable.** `auto-init-gate-cycle.py` starts a `small-medium` cycle on the first
  commit to any non-default branch, and gates 2-6 can now only be recorded by their skills —
  the manual `--record` that used to slip through is gone. Install the skills, or start the
  branch with `/sdlc:gate --init tiny` where the change genuinely qualifies. Editing
  `gates.json` by hand is the last resort and the store does not stop you; it is a deliberate
  hole, not an oversight.

## 2.2.0 — per-worktree store

Main-checkout users are unaffected — the path is identical across versions. But if you had
an in-flight gate cycle on a **linked worktree**, its state lived in that worktree's
`.claude/data/gates.json` and won't be seen at the new shared location. Re-run `/sdlc:gate`
on that branch to re-establish the cycle (gates are cheap to re-run and reset on any code
change anyway).

## History

### How Codex support was found

Moved from the README's "Codex CLI support" in 4.32.0, which now says only what is true
today.

- **Hooks before a live test.** An early revision shipped a separate
  `hooks/codex-hooks.json` and host detection in `hook_out.py`, written from Codex's public
  docs alone, in case Codex choked on Claude Code's stdout JSON. A live Codex session then
  showed Codex reads the plugin's own `hooks/hooks.json`, fills in `${CLAUDE_PLUGIN_ROOT}` in
  hook commands, runs `SessionStart` (then `claude-session-start.py`), denies through
  `PreToolUse` (`enforce-sdlc-gates.py` blocked a real `gh pr create`, its reason on stdout
  and stderr, with no schema errors from the Claude-shaped envelope) and fires `PostToolUse`
  (`auto-init-gate-cycle.py` armed a cycle on a real `git commit`). Both hedges were removed.
- **Skill gates never recorded.** The same session ran a real grumpy review, and
  `grumpy-review` was never recorded: event recording (`auto-record-skill-gate.py`) needs a
  `Skill` tool call to fire `PostToolUse`, and Codex has none. fx (sharpen#41), another
  harness, fired no `PostToolUse` at all. 4.14.0 made every new cycle
  receipt-backed, so `record-gate.py --verify` records from the receipt each pass leaves, on
  any host.
- **Command prose.** `commands/*.md` first named Claude Code's own tools (`Task tool`,
  `TaskCreate`, `Skill tool`). Every command in sdlc, grumpy and sdlc-guardrails was
  rewritten to name the capability instead, with a sequential fallback.
- **Generated SKILL.md.** `scripts/generate-skill.py` started writing a `SKILL.md` per
  command so Codex, Gemini CLI, Cursor and Copilot could read them. That was meant to let
  session-start's capability detection find grumpy's `skills/{review,imagine,fix}/SKILL.md`,
  which until then never existed, so the manifest had never listed those passes.
- **The sibling path was still wrong.** `detect_capabilities()` built grumpy's path as
  `../grumpy` from sdlc's root, which holds only in a flat checkout. An installed Codex plugin
  cache, version-nested like Claude Code's (`cache/<marketplace>/<plugin>/<version>/`), sent
  the join to `cache/sharpen/sdlc/grumpy/...`, so `review`, `imagine` and `fix` were still
  missing from every real manifest. The unit tests stubbed `path_exists` and never saw it.
  The fix tries the flat path and a version glob, adds the `SDLC_<PLUGIN>_ROOT` override,
  and prints each candidate under `SDLC_DEBUG=1`, because finding the bug took a live
  debugging session.
- **MCP PR tools (4.16.0).** The second `PreToolUse` entry (matcher
  `Monitor|mcp__.*create_(pull|merge)_request$`) was seen blocking a headless MCP
  `create_pull_request` call and a `Monitor` call running `gh pr create` on Claude Code
  2.1.330, before the `$` anchor was added to keep `create_pull_request_with_copilot` out.
