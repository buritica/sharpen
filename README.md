# sharpen

An opinionated, local SDLC: a gate chain that runs before the pull request exists, and an adversarial reviewer that means it.

Three Claude Code plugins that make review and enforcement real instead of aspirational: [sdlc](plugins/sdlc/) runs `plan → gate → ship` and blocks the pull request until the gate chain is done, on your machine, [grumpy](plugins/grumpy/) is the reviewer that actually reads the diff, and [sdlc-guardrails](plugins/sdlc-guardrails/) keeps commits off your default branch. Point them at any repo — they read the codebase and derive the toolchain, they don't ship one.

```sh
claude plugin marketplace add buritica/sharpen
claude plugin install sdlc@sharpen
```

That's the whole install. `/sdlc:init` scaffolds CI for whatever language it finds; nothing to configure first.

## What actually changes

Without `sdlc`, "review before merge" is a norm — real when someone remembers, gone the day they don't. With it, review is a recorded gate, and merging is blocked until it's recorded:

```
$ gh pr create --title "feat: add refund flow" ...

[gate] enforce: SDLC gates incomplete for branch "feature/refund-flow" (tier "small-medium").

Completed (3/8): tests, lint, typecheck
Missing (5): simplify, grumpy-review, grumpy-fix-post-review, grumpy-imagine, grumpy-fix-post-imagine

Run /sdlc:gate to finish the chain, then retry.
```

That's the real text a `PreToolUse` hook writes — pure Python, no LLM call, so there's no talking it out of blocking. And the gates it's tracking aren't rubber stamps: `/grumpy:review` and `/grumpy:imagine` are real subagent passes over your actual diff, and `/grumpy:fix` is what resolves what they find.

## How it works

1. `/sdlc:plan` opens a worktree off `origin/main`, classifies the change's size, and writes a plan (when product decisions are open it writes a spec first and pauses for answers).
2. `/sdlc:gate` runs the chain for that size — a docs-only tweak passes on 3 near-vacuous checks, a real change runs all 8:
   `test → simplify → review → fix → imagine → fix → lint → typecheck`.
3. A non-critical finding can be deferred instead of fixed — a `ponytail:` marker at the site, visible in the PR, never silent, never for anything critical.
4. `/sdlc:ship` pushes, opens the PR, and squash-merges once `ci-pass` — the one required check — is green.

Every step is a real command you can run by hand and inspect. None of it is a black box that just reports "done."

## The plugins

| Plugin | What it does |
|---|---|
| [sdlc](plugins/sdlc/) | `init → plan → gate → ship → CI → deploy`. Scaffolds your CI and deploy pipelines by reading the repo. Makes `ci-pass` the one required check. |
| [grumpy](plugins/grumpy/) | Review from a principal engineer who's been paged at 3am too many times. Fans out specialized reviewers, then fixes what they find. |
| [sdlc-guardrails](plugins/sdlc-guardrails/) | Blocks direct commits to your default branch. Opt-in per repo. |

`sdlc` works alone, running self-review when nothing else is installed. Add `grumpy` and the gate chain runs real reviews instead. Add `sdlc-guardrails` and `main` gets protected. They find each other by command availability at runtime, so nothing breaks when one is missing — and nothing here requires installing all three.

## grumpy argues with your diff

It doesn't render findings as a bulleted report and call that a review:

> "You built a factory factory for something that happens once."
> "I'm going to pretend I didn't see this catch block that swallows exceptions."
> "This abstraction is solving a problem you don't have."

`--level grumpy|grumpier|linus` turns that up or down. It's not just flavor — a review that reads like a linter's word salad gets skimmed, not acted on. See [`plugins/grumpy/README.md`](plugins/grumpy/README.md) for what a finding actually looks like and how `/grumpy:fix` resolves it.

## The gate is local, and that's the point

Review happens before the pull request, in the agent's own session. The chain records to a gitignored JSON store keyed by branch, and a review gate records only from the receipt its grumpy pass leaves when it finishes, naming the commit it reviewed — `record-gate.py --record grumpy-review` is refused, by the hook and by the store behind it. While gates are missing, or a commit has landed since the review, opening the PR stays blocked, whichever way the agent opens it: `gh pr create`, `gh api`, `glab`, or a GitHub MCP tool. A git pre-push hook is the floor under that for anything the host hooks can't see, and it warns unless the repo opts in to blocking. Nothing goes to CI, and no CI job checks gate evidence.

The limit is stated plainly in the code: enforcement is opt-out per branch, and it's not an adversarial control. It stops an agent talking itself past its own process; it doesn't stop a person who edits the store or opens the PR from somewhere the hooks don't run. That's deliberate. The people and agents using it are coworkers, not attackers.

CI does a different job. `/sdlc:init` scaffolds your pipeline with one required check, `ci-pass`, that verifies the code itself (tests, lint, typecheck, build), so merge safety for the code never depends on a git hook someone skipped. It doesn't read gate state, and it doesn't need to.

## Capabilities, not templates

[`templates/spec.md`](plugins/sdlc/templates/spec.md) says what a pipeline must do, never how to lint Python or where to deploy. Each command reads your repo and derives the answer, researching the toolchain when it doesn't recognize your stack. The files under `templates/examples/` are one worked instance, not something to copy — template-shaped tooling has to name something concrete, so it only ever fits repos shaped like the author's.

`/sdlc:secrets` is the deliberate exception. It is opinionated: 1Password is its one backend, with a vault and a read-only service account per tier, because "whatever fits your repo" is how a token ends up in a chat log. It opens with the rules it enforces (only references in the repo, chat and logs; one read-only credential per tier; a token is stored the moment it prints; tokens expire), and it carries no one person's setup: the account comes from whoever runs it, and the vault names and paths are defaults.

## Cross-host, not just Claude Code

`sdlc` and `grumpy`'s commands are written host-neutral on purpose — "spawn a subagent if your harness supports it," never a hardcoded Claude tool call. Every command also ships a generated `SKILL.md`, the shared format Codex CLI, Gemini CLI, Cursor, and Copilot all read.

Codex CLI support is **live-verified**, not inferred from docs: a real `gh pr create` got blocked and a real gate cycle got armed on an actual Codex session, hooks firing the same way they do under Claude Code. The one confirmed gap, skill gates never recording because Codex fires no `Skill` event, is closed by receipts: each grumpy pass leaves one and `record-gate.py --verify` records from it — see [`plugins/sdlc/README.md`, "Codex CLI support"](plugins/sdlc/README.md#codex-cli-support). The full cross-agent contract, current state and future shape both, is in [`docs/portable-core.md`](docs/portable-core.md).

## pi (the coding agent) support

The same three plugins also install into the [pi coding agent](https://github.com/earendil-works/pi-coding-agent). pi has no Claude-style `PreToolUse`/`PostToolUse`/`SessionStart` hook events and no `Skill` tool, so the hooks are ported as a small pi **extension** that translates pi lifecycle events into the Claude hook payloads the existing pure-stdlib `scripts/*.py` already read on stdin — the gate logic stays in Python, single source of truth, nothing reimplemented in TypeScript.

```sh
# one install, all three plugins (a top-level package.json bundles them)
pi install git:https://github.com/buritica/sharpen

# or per plugin, if you only want one (avoids the cross-plugin `audit` skill collision)
pi install git:https://github.com/buritica/sharpen --dir plugins/sdlc
```

Under pi the gate confirmations are **replicated**, not dropped: when a hook denies (e.g. an ungated `gh pr create`), pi shows an interactive confirmation with the reason, and only an interactive human in the TUI can override. Headless (print/rpc) mode has no human to ask, so it fails closed and blocks. Each extension exports its own plugin root (`SDLC_PLUGIN_ROOT`, `GRUMPY_PLUGIN_ROOT`, `GUARDRAILS_PLUGIN_ROOT`), which the shared SKILL.md bodies read first, so they run unchanged. [`docs/hosts.md`](docs/hosts.md) has what every host supports.

Two gaps are inherent to pi, documented in [`docs/pi.md`](docs/pi.md): pi has no `Skill` tool, so skill-gated gates record from grumpy receipts via `record-gate.py --verify` (and the extension's `agent_end` sweep), the same path every non-Claude host uses; and pi skills are flat-named, so the top-level bundle keeps sdlc's `audit` and drops grumpy's (install grumpy alone for it).

## OpenCode (and Ramp Inspect) support

[OpenCode](https://opencode.ai), the open-source agent that Ramp's Inspect runs in its sandboxes, gets the same treatment: one small OpenCode plugin per sharpen plugin, which maps OpenCode's `tool.execute.before`, `tool.execute.after` and `session.idle` hooks onto the same python scripts. Clone sharpen and let its installer list the plugin files in `opencode.json`:

```sh
git clone https://github.com/buritica/sharpen ~/.local/share/sharpen
python3 ~/.local/share/sharpen/plugins/sdlc/scripts/install-opencode.py
```

That writes your user config. `--project .` writes the repo's `opencode.json` instead, but the paths in it are absolute, so commit it only when sharpen sits at the same path on every machine (a sandbox image's `/opt/sharpen`, say).

The plugins register their own skills and `/sdlc:*`, `/grumpy:*` commands, so nothing is copied into the repo. A gate denial fails closed, with no override prompt, which suits a background agent. [`docs/opencode.md`](docs/opencode.md) has the event mapping, what was verified live, and the open questions about Inspect itself.

## Pairs with ponytail

[ponytail](https://github.com/DietrichGebert/ponytail) shapes code *before* the gate chain ever sees it — an external peer plugin, nothing from it vendored here. `grumpy` honors its `ponytail:` comment convention as documented debt, and `/grumpy:fix` can defer non-critical findings into a marker instead of fixing everything at review time. Neither plugin requires the other; skip ponytail entirely and deferral still works exactly the same way.

## Requirements

`python3` 3.9 or newer for gate tracking and enforcement, stdlib only, nothing to install. `gh` for the ship commands. Everything else comes from the repo you point it at.

## Uninstall

```sh
claude plugin remove sdlc
claude plugin remove grumpy
claude plugin remove sdlc-guardrails
```

Removing `sdlc` doesn't touch a repo's own `AGENTS.md` contract or its `.sharpen/data/gates.json` history — both are plain files that outlive the plugin that wrote them.

## Contributing

This repo runs its own gates. `/sdlc:gate` before every PR, and the hook blocks opening a PR (gh, glab, hub, `gh api` or an MCP tool) until the chain finishes.

Plugin changes need the version bumped in `plugins/<name>/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, **and** `plugins/<name>/package.json` (the pi manifest), in the same PR — a merged change without the bump is live in the repo and undelivered to users. `scripts/check-marketplace.py` enforces all three, and now also validates the pi `package.json` manifests and that every pi extension's referenced hook script still exists.

```sh
python3 scripts/run-tests.py
python3 scripts/check-marketplace.py
```

## License

MIT. See [LICENSE](LICENSE).
