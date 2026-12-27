# sharpen

An opinionated, local SDLC: a gate chain that runs before the pull request exists, and an adversarial reviewer that means it.

Two plugins that make review and enforcement real instead of aspirational: [sdlc](plugins/sdlc/) runs `plan → gate → ship` and blocks the pull request until the gate chain is done, on your machine, and [grumpy](plugins/grumpy/) is the reviewer that actually reads the diff. They run natively on four coding agents (Claude Code, Codex, pi and OpenCode), and grumpy's review also runs with no agent at all. Point them at any repo: they read the codebase and derive the toolchain, they don't ship one.

On Claude Code:

```sh
claude plugin marketplace add buritica/sharpen
claude plugin install sdlc@sharpen
```

That's the whole install. [Other hosts](#hosts) are below. `/sdlc:init` scaffolds CI for whatever language it finds; nothing to configure first.

## What actually changes

Without `sdlc`, "review before merge" is a norm — real when someone remembers, gone the day they don't. With it, review is a recorded gate, and opening the pull request is blocked until it's recorded:

```
$ gh pr create --title "feat: add refund flow" ...

[gate] enforce: SDLC gates incomplete for branch "feature/refund-flow" (tier "small-medium").

Completed (3/8): tests, lint, typecheck
Missing (5): simplify, grumpy-review, grumpy-fix-post-review, grumpy-imagine, grumpy-fix-post-imagine

Run /sdlc:gate to finish the chain, then retry.
```

That's the real text the PR gate writes (a `PreToolUse` hook on Claude Code and Codex, an adapter on pi and OpenCode) — pure Python, no LLM call, so there's no talking it out of blocking. And the gates it's tracking aren't rubber stamps: `/grumpy:review` and `/grumpy:imagine` are real subagent passes over your actual diff, and `/grumpy:fix` is what resolves what they find.

## How it works

1. `/sdlc:plan` opens a worktree off `origin/main`, classifies the change's size, and writes a plan (when product decisions are open it writes a spec first and pauses for answers).
2. `/sdlc:gate` runs the chain for that size — a docs-only tweak passes on 3 near-vacuous checks, a real change runs all 8:
   `test → simplify → review → fix → imagine → fix → lint → typecheck`.
3. A non-critical finding can be deferred instead of fixed — a `ponytail:` marker at the site, visible in the PR, never silent, never for anything critical.
4. `/sdlc:ship` pushes, opens the PR, and squash-merges once `ci-pass` — the one required check — is green. A worktree whose PR merged some other way goes with `/sdlc:worktrees`.

Every step is a real command you can run by hand and inspect. None of it is a black box that just reports "done."

## The plugins

| Plugin | What it does |
|---|---|
| [sdlc](plugins/sdlc/) | `init → plan → gate → ship → CI → deploy`. Scaffolds your CI and deploy pipelines by reading the repo. Makes `ci-pass` the one required check. |
| [grumpy](plugins/grumpy/) | Review from a principal engineer who's been paged at 3am too many times. Fans out specialized reviewers, then fixes what they find. |

`sdlc` works alone, running self-review when nothing else is installed. Add `grumpy` and the gate chain runs real reviews instead. sdlc can also refuse pushes to your default branch, and keep agents' edits and commits out of your main checkout, each opt-in per repo ([push protection](plugins/sdlc/README.md#protecting-the-default-branch), [worktrees](plugins/sdlc/README.md#keeping-agents-out-of-the-main-checkout)). The two find each other by command availability at runtime, so nothing breaks when one is missing — and nothing here requires installing both.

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

## Hosts

The gate policy is stdlib Python that every host runs the same way. Each host gets a thin adapter that feeds its own events to those scripts, so a fix to the policy reaches every host at once. [`docs/hosts.md`](docs/hosts.md) is the support matrix: what blocks a PR, what arms a cycle and how gates record on each host, and which behaviours nobody has watched happen yet.

Every command is also written host-neutral ("spawn a subagent if your harness supports it", never a hardcoded tool call) and ships as a generated `SKILL.md`, the format the other agents read. [`docs/portable-core.md`](docs/portable-core.md) is the contract every host shares.

### Claude Code

The plugin marketplace install above. The hooks in each plugin's `hooks/hooks.json` load with it.

### Codex

Codex reads the same `hooks/hooks.json` as Claude Code, so the same plugins work there with no translation layer.

```sh
codex plugin marketplace add buritica/sharpen
```

Then install `sdlc` (and `grumpy` if you want it) from `/plugins` inside a Codex session, and review and trust their hooks with `/hooks`. Codex skips a plugin's hooks until they are trusted, and asks again after an update changes them, so until then nothing blocks. The install path and the hook-trust behaviour are unverified until someone runs them; see [`docs/hosts.md`](docs/hosts.md#verifying-codex).

A Codex session has been seen blocking `gh pr create` on an incomplete cycle and arming a cycle on the first commit. Codex fires no `Skill` event, so run `record-gate.py --verify <pass>` after each grumpy pass to record it from the pass's receipt (`/sdlc:gate` does this). Several Codex behaviours are still unverified, among them MCP PR tools and the `Stop` hook. [`docs/hosts.md`](docs/hosts.md#verifying-codex) lists them with the checks that would settle them.

### pi

The [pi coding agent](https://github.com/earendil-works/pi-coding-agent) has no Claude-style hook events and no `Skill` tool, so each plugin ships a small pi extension that turns pi's lifecycle events into the hook payloads the Python scripts read.

```sh
# one install, both plugins (a top-level package.json bundles them)
pi install git:https://github.com/buritica/sharpen

# or per plugin, if you only want one
pi install git:https://github.com/buritica/sharpen --dir plugins/sdlc
```

When a hook denies (an ungated `gh pr create`, say), pi shows an interactive confirmation with the reason, and only a human in the TUI can override it. Headless (print/rpc) mode has no human to ask, so it blocks. Gates 2 to 6 record from grumpy's receipts, swept at the end of every turn. See [`docs/pi.md`](docs/pi.md).

### OpenCode (and Ramp Inspect)

[OpenCode](https://opencode.ai), the open-source agent that Ramp's Inspect runs in its sandboxes, gets one small OpenCode plugin per sharpen plugin, which maps OpenCode's `tool.execute.before`, `tool.execute.after` and `session.idle` hooks onto the same Python scripts. Clone sharpen and let its installer list the plugin files in `opencode.json`:

```sh
git clone https://github.com/buritica/sharpen ~/.local/share/sharpen
python3 ~/.local/share/sharpen/plugins/sdlc/scripts/install-opencode.py
```

That writes your user config. `--project .` writes the repo's `opencode.json` instead, but the paths in it are absolute, so commit it only when sharpen sits at the same path on every machine (a sandbox image's `/opt/sharpen`, say).

The plugins register their own skills and `/sdlc:*`, `/grumpy:*` commands, so nothing is copied into the repo. A gate denial fails closed, with no override prompt, which suits a background agent. [`docs/opencode.md`](docs/opencode.md) has the event mapping, what was verified live, and the open questions about Inspect itself.

### Instructions only, and no agent at all

Gemini CLI, Cursor, Copilot and `npx skills add` read the generated `SKILL.md` files and run no hooks, so there the workflow is guidance, not enforcement. With no coding agent, grumpy's `scripts/oneshot.py` runs the review and imagine passes against an OpenAI-compatible chat API and leaves the same receipts. See [`docs/hosts.md`](docs/hosts.md#no-agent-at-all).

## Pairs with ponytail

[ponytail](https://github.com/DietrichGebert/ponytail) shapes code *before* the gate chain ever sees it — an external peer plugin, nothing from it vendored here. `grumpy` honors its `ponytail:` comment convention as documented debt, and `/grumpy:fix` can defer non-critical findings into a marker instead of fixing everything at review time. Neither plugin requires the other; skip ponytail entirely and deferral still works exactly the same way.

## Requirements

`python3` 3.9 or newer for gate tracking and enforcement, stdlib only, nothing to install. `gh` for the ship commands. Everything else comes from the repo you point it at.

## Uninstall

On Claude Code:

```sh
claude plugin remove sdlc
claude plugin remove grumpy
```

On OpenCode, `install-opencode.py --uninstall` takes every sharpen entry out of `opencode.json`.

On pi, `pi remove` with the source you passed to `pi install` should take it out again, and on Codex the plugins come out from the same `/plugins` screen they went in from. Neither has been run against sharpen; [`docs/hosts.md`](docs/hosts.md#verifying-codex) tracks the Codex install path as unverified.

A repo's git pre-push hook outlives `sdlc` too. Delete `.git/hooks/pre-push` if it says `sdlc pre-push shim`; until then it prints that the scripts are missing, or, from a sharpen clone still on disk, keeps checking pushes.

Removing `sdlc` doesn't touch a repo's own `AGENTS.md` contract or its `.sharpen/data/gates.json` history — both are plain files that outlive the plugin that wrote them.

## Contributing

This repo runs its own gates. `/sdlc:gate` before every PR, and the hook blocks opening a PR (gh, glab, hub, `gh api` or an MCP tool) until the chain finishes.

Plugin changes need the version bumped in `plugins/<name>/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, **and** `plugins/<name>/package.json` (the pi manifest), in the same PR — a merged change without the bump is live in the repo and undelivered to users. `scripts/check-marketplace.py` enforces all three. It also checks that every hook script a pi extension or OpenCode plugin names still exists, and that every prose host list outside history files, generated SKILL.md files, plugin test fixtures and a short allowlist in that script names all four native hosts in `plugins/sdlc/scripts/hosts.py`.

```sh
python3 scripts/run-tests.py
python3 scripts/check-marketplace.py
```

## License

MIT. See [LICENSE](LICENSE).
