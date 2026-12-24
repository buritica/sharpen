# Portable core protocol

sharpen runs on four native hosts (Claude Code, Codex, pi and OpenCode; [`hosts.md`](hosts.md) has the matrix) and, with no coding agent at all, through grumpy's one-shot runner. This page is the contract all of them share: how a skill gate records (receipts), what each host declares about itself (the capability manifest), where state lives, and what the gate does and doesn't enforce. Anything else is a host adapter's business.

## Boundary

The portable core owns policy and durable data:

- gate tiers and the gates each one requires;
- receipts, the evidence a grumpy pass ran;
- the capability manifest each host writes; and
- the decision a host adapter uses to allow opening a pull request.

An adapter owns host mechanics:

- command syntax and user interaction;
- tool invocation, subagent delegation, and lifecycle hooks;
- model routing; and
- forge APIs such as GitHub, GitLab, or a manual fallback.

Claude commands, `Skill` lifecycle events, `Task` dispatch, Claude Code's `CLAUDE_PLUGIN_ROOT` substitution, and `PreToolUse`/`PostToolUse` hooks are therefore adapter features, not portable-core requirements.

## Schemas

- [`grumpy-receipt.v1.schema.json`](../schemas/grumpy-receipt.v1.schema.json): what a grumpy pass leaves when it finishes.
- [`capability-manifest.v1.schema.json`](../schemas/capability-manifest.v1.schema.json): what a host can run.

Every document declares `protocol_version: "1"`, and the schema `$id` values are versioned too. Readers ignore unknown fields; adapters put host-specific additions under `x-` keys. The files in [`schemas/examples/`](../schemas/examples/) are minimal valid documents.

## Receipts: how a skill gate records

A host that has a trustworthy post-skill lifecycle callback may automatically record a skill-gated gate by calling `plugins/sdlc/scripts/skill_gate_completion.py`:

```python
record_skill_completion(
    skill="grumpy:review",
    cwd="/canonical/repo/worktree",
    succeeded=True,
    host="example-host",
    host_version="1.2.3",  # optional
    invocation_id="host-event-7",  # optional
)
```

The event fields are a canonical skill ID, canonical invocation cwd, boolean success result, host name/version, and optional invocation ID. The shared recorder validates the event, resolves same- and cross-repo routes, preserves gate ordering and invalidation, and performs the authorized atomic store write. Adapter metadata is returned for diagnostics, not treated as stored authority.

On a receipt-backed cycle (every cycle `--init` or auto-init creates; see `gate.md`, "How skill gates record") the event alone proves nothing. The recorder stamps a gate only when the grumpy pass's receipt (`schemas/grumpy-receipt.v1.schema.json`, under the gitignored `.sharpen/grumpy/<branch>/receipts/`, or `.claude/grumpy/` for a receipt an older grumpy wrote) names a commit on the branch (HEAD, or an ancestor once a later fix has committed), was written after the cycle started, and, for a fix gate, after the receipt of the pass it follows. Enforce then requires the last skill gate to sit on HEAD. That makes every host equal:

- `record-gate.py --verify <pass>` is the host-neutral path. A gate chain runs it after each pass on any host that can run a shell.
- Claude Code's `PostToolUse` `Skill` hook and `Stop` hook, pi's `agent_end`, and OpenCode's `session.idle` call the same recorder sooner. They are conveniences; the receipt is the evidence.
- `record-gate.py --attest` stays the visible, reason-required fallback when a receipt can't be produced.

Receipts record that the work ran. They are not a security boundary, and are not meant to be.

Legacy cycles (no `evidence` key) keep event-only recording until their next `--init`, and the receipt-only paths (`--verify`, the sweeps) never stamp them.

## Capability manifest

Each host's session-start adapter (`plugins/sdlc/scripts/session-start.py`) writes `.sharpen/data/capabilities.<host>.json`, naming the host honestly: `SHARPEN_HOST` when the adapter sets it (pi does), `claude-code` when Claude Code's `CLAUDECODE=1` is present, otherwise `unknown`. One file per host, so hosts sharing a repo don't overwrite each other. Next to the v1 fields it records two extensions auto-init reads:

- `x-recording`: `automatic` when a host event sweeps receipts at the end of a turn (Claude Code, pi, OpenCode), `manual` otherwise (Codex) (run `--verify`). Auto-init takes this from the host table in `hosts.py`, not from the manifest; the field is a declaration for other readers.
- `x-receipts`: whether the installed grumpy writes receipts. When it doesn't, auto-init on Claude Code arms an event-only cycle (its `Skill` event can stamp one; a receipt-backed one could never complete). Other hosts have no such event, so they keep the receipt-backed cycle and are told gates 2-6 can't record until grumpy is upgraded to 2.9.0+ (`--attest` per gate is the last resort).

[`hosts.md`](hosts.md) has the per-host support matrix, generated from the same table.

## No agent installed

With no coding agent installed, grumpy's `scripts/oneshot.py` runs the review and imagine passes itself against a chat API (OpenAI, or any OpenAI-compatible server) and leaves a normal grumpy receipt with an `executor` field naming the path, provider and model, so that path earns gates 3 and 5 the same way an agent host does. sdlc's `openai_adapter.py` and `local_llm_adapter.py` first run the test, lint and typecheck commands the repo declares in its AGENTS.md managed block (the same ones `/sdlc:gate` runs; a manifest's `x-host-command-map` can override one), then call `oneshot.py` for each of `review` and `imagine` the manifest declares. `generic_adapter.py` runs only the commands. See grumpy's README, "No agent installed".

## State

```text
.sharpen/
  data/gates.json                  # gate state, gitignored
  data/capabilities.<host>.json    # one manifest per host, gitignored
  sdlc/<branch>/plan.md            # plans and specs, gitignored
  grumpy/<branch>/                 # reports and receipts, gitignored
  simplify.json                    # committed: the /grumpy:simplify policy
  models.yaml                      # committed: a repo's grumpy model overrides
```

Artifact folders ignore themselves, so keeping them out of git needs no host support and no `/sdlc:init`: whatever creates `.sharpen/data/`, `.sharpen/sdlc/`, `.sharpen/grumpy/` or `.claude/worktrees/` also writes a `.gitignore` holding `*` inside it (the stdlib writers through sdlc's `artifact_dirs.py` and grumpy's `receipt.py`, and one shell line beside each command's `mkdir -p`). `.sharpen/` itself never gets one, because it holds the committed `simplify.json` and `models.yaml`. `/sdlc:init` still lists the same folders in the repo's own `.gitignore` as a second layer.

Shared data resolves in this order: an explicit environment override, `.sharpen/data/`, then an existing `.claude/data/` from an older install. Per-branch plans, reports and receipts are written only under `.sharpen/`; a copy that exists only in the old `.claude/sdlc/` or `.claude/grumpy/` folder is still read. Nothing is written under `.claude/` because Claude Code treats that folder as its own configuration and a headless session refuses file-tool writes there. The two plugins can't import each other, so each names the grumpy root on its own (`artifact_dirs.GRUMPY_ROOT` in sdlc, `GRUMPY_ROOT` in grumpy's `receipt.py`), and `plugins/sdlc/tests/test_artifact_root.py` fails if they drift. The move, and how to roll it back, are in sdlc's CHANGELOG under 4.21.0. `/sdlc:plan` worktrees still live under `.claude/worktrees/`, because `git worktree add` creates them from a shell, which the file-tool check doesn't cover.

## Enforcement model

The gate is local, and it is the product. Everything runs on the developer's machine, inside the agent's session, before a pull request exists: the hooks and the CLI read and write a gitignored gate store, and opening a PR stays blocked until the branch's cycle is complete. Two layers do the blocking:

- **Host hooks** stop every PR path `pr_paths.py` recognizes (`gh pr create`, `gh api` POSTs, `glab`, `hub`, `git push -o merge_request.create`, MCP PR tools) on hosts that run them: Claude Code and Codex through `hooks/hooks.json`, pi through its extension, OpenCode through its plugin.
- **A git pre-push hook** (`pre-push.py`, installed by `/sdlc:gate`) is the floor under them: host-agnostic, it runs the same missing/stale check for whatever a script, alias or the web UI opens after the push. It warns by default and refuses only when the repo opts in with `git config sharpen.prePush block`. A second opt-in, `sharpen.protectDefaultBranch`, makes it refuse pushes to the default branch.

Nothing is sent to CI, and no CI job checks gate evidence.

Its limits, stated plainly:

- **Opt-out, per branch.** A branch with no cycle is not gated (auto-init arms one on the first commit where the host supports it). `--attest` stamps a gate on a human's word, with a required reason, and shows as unverified.
- **Not adversarial.** It stops an agent talking itself past its own process. It does not stop someone who edits the store, sets `SDLC_ALLOW_PUSH=1`, skips the hooks, or pushes from another clone. The people and agents using it are coworkers, not attackers.
- **One machine.** A fork's pull request, or an agent running without the host hooks, has no cycle in this checkout's store and is not covered. A repository that needs to hold outside contributions to a review standard needs its own review policy for them; sharpen does not supply a CI-side substitute.

CI still matters, for a different job. `/sdlc:init` scaffolds a consumer repository's pipeline with one required check, `ci-pass`, that verifies the code itself (tests, lint, typecheck, build). That check never reads gate state. Earlier versions shipped `ci-validate.py` and a `gates` job that did; because the store is gitignored, the job could only ever pass, and it was removed in sdlc 4.20.0.
