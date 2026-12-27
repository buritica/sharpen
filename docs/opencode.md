# OpenCode support

[OpenCode](https://opencode.ai) is an open-source coding agent. It is also the
agent that Ramp's Inspect runs inside its cloud sandboxes (see
[Ramp Inspect](#ramp-inspect)). OpenCode reads `AGENTS.md` and SKILL.md files,
but it has no Claude Code hooks and no plugin marketplace. So sharpen ships
one small OpenCode plugin per sharpen plugin, the same way it ships pi
extensions:

| sharpen plugin | OpenCode plugin file | What it does |
|---|---|---|
| sdlc | `plugins/sdlc/opencode/sdlc.ts` | The hook layer (below), sdlc's skills and `/sdlc:*` commands |
| grumpy | `plugins/grumpy/opencode/grumpy.ts` | grumpy's skills and `/grumpy:*` commands, `GRUMPY_PLUGIN_ROOT` |

As on pi, these files contain no gate logic. They turn OpenCode events into
the Claude hook payloads that the stdlib `scripts/*.py` read on stdin, and
turn the scripts' exit codes back into OpenCode decisions.

## Install

Clone sharpen somewhere stable, then let its installer write the plugin paths
into an `opencode.json`:

```sh
git clone https://github.com/buritica/sharpen ~/.local/share/sharpen
python3 ~/.local/share/sharpen/plugins/sdlc/scripts/install-opencode.py
```

By default it writes `~/.config/opencode/opencode.json` (or
`$XDG_CONFIG_HOME/opencode/opencode.json`), so every project on the machine
gets sharpen. Other targets and options:

| Flag | Effect |
|---|---|
| `--project DIR` | Write `DIR/opencode.json` instead, to commit with the repo |
| `--config PATH` | Write any other file |
| `--uninstall` | Take every sharpen entry out |
| `--check` | Change nothing; exit 0 if the file lists this checkout's plugins and they exist, else 1. An entry from another checkout, or for the removed sdlc-guardrails plugin, fails the check until the installer is rerun |

Any mode exits 2 when the file can't be read as plain JSON or can't be written, and says what to do by hand: the entries to add, to look for (`--check`), or which entries to remove (`--uninstall`).

The result is a `plugin` array of absolute paths:

```json
{
  "plugin": [
    "/home/you/.local/share/sharpen/plugins/sdlc/opencode/sdlc.ts",
    "/home/you/.local/share/sharpen/plugins/grumpy/opencode/grumpy.ts"
  ]
}
```

The paths must be absolute: OpenCode 1.19.6 doesn't expand `~` in a `plugin`
entry, and it skips a path it can't load without an error. The installer keeps
every other key and plugin entry in the file. It replaces entries that point
at another sharpen checkout, so running it again after moving the clone
leaves one set. It never rewrites a file that isn't plain JSON, such as an
`opencode.jsonc` with comments: it exits 2 and says what to do by hand for
the mode it ran in (add, look for, or remove entries).

Nothing needs to be copied into the repo. The plugins add their own skill
directories to OpenCode's `skills.paths`, and register the commands, when
OpenCode loads its config. `opencode debug skill` lists what loaded.

To update, run `git pull` in the clone and restart OpenCode. OpenCode reads no
version manifest, so there is no version for it to check.

## Event mapping

Confirmed live on OpenCode 1.19.6 (see [What was verified](#what-was-verified)):

| Claude hook | OpenCode hook | What the sdlc plugin does |
|---|---|---|
| `SessionStart` | plugin init (once per project directory) | Runs `session-start.py`, which writes `.sharpen/data/capabilities.opencode.json`. The merged-worktrees line other hosts show here has nowhere to go at plugin init, so it is left out; `/sdlc:worktrees` works |
| `PreToolUse` Bash | `tool.execute.before`, tool `bash` | Runs `enforce-sdlc-gates.py` and `block-direct-gate-record.py`, and throws on a deny |
| `PreToolUse` MCP | `tool.execute.before`, tool `<server>_create_pull_request` or `_create_merge_request` | Runs `enforce-sdlc-gates.py`, and throws on a deny |
| `PreToolUse` file edits, `git commit` | `tool.execute.before`, tools `edit`, `write`, `apply_patch`, and `bash` when the command looks like a commit | Runs `worktree-guard.py`, and throws on a deny (not yet run live) |
| `PostToolUse` Bash | `tool.execute.after`, tool `bash` | Runs `auto-init-gate-cycle.py`, and appends its exit-2 stderr and any `systemMessage` to the tool output; exit-0 stderr is dropped, as Claude Code keeps it in its debug log |
| `Stop` | `event`, type `session.idle` | Runs `sweep-skill-receipts.py` |
| `PostToolUse` Skill | none | Not needed: gates 2 to 6 record from grumpy receipts |

**A denial fails closed.** When `tool.execute.before` throws, OpenCode skips the
call and gives the model the error text as the tool's result. The text is the
script's own message, so the model reads which gates are missing and how to
finish them. Unlike pi, there is no human override prompt. OpenCode's tool
hooks can't ask for one, and a background agent like Inspect's has nobody to
ask. A person who wants to skip the gate runs the command themselves.

**A script that can't run doesn't block.** Only exit 2 is a denial, the same
contract as on Claude Code. If `python3` is missing, or a script crashes or
runs past its timeout (the one `hooks/hooks.json` gives it), the call goes
ahead and its output gets a `[sharpen]` notice that it was not checked. The
gate runs on every bash call, so treating a crash as a denial would stop the
session's shell entirely. Plugin init and `session.idle` have no tool output,
so when `session-start.py` or the receipt sweep can't run, the notice goes to
stderr as a `[sharpen]` line. See
[When a hook can't run](hosts.md#when-a-hook-cant-run), which also covers what
failing open costs.

**Notices go into the tool output.** Claude Code shows a hook's allow-time
caveat or the "gate cycle armed" notice to the user. A headless OpenCode
session has no user to show them to, so the sdlc plugin appends them to the
bash tool's output, prefixed `[sharpen]`, where the model reads them.

**Plugin roots.** Each plugin sets its own variable (`SDLC_PLUGIN_ROOT`,
`GRUMPY_PLUGIN_ROOT`) through OpenCode's `shell.env`
hook, which reaches every shell the bash tool starts. The sdlc plugin also
sets `SHARPEN_HOST=opencode`. None sets the shared `CLAUDE_PLUGIN_ROOT`:
OpenCode runs every plugin in one process, so one shared value would be wrong
for all but one plugin ([`hosts.md`](hosts.md#plugin-roots-in-skill-text)).

**Skills and commands.** Each skill is added to `skills.paths` one directory at
a time, and gets a `/<plugin>:<skill>` command (`/sdlc:gate`,
`/grumpy:review`) that loads it. A command you define under the same name
wins. OpenCode's skill names are flat, so no two plugins may ship a skill of
the same name (`scripts/check-marketplace.py` fails on a duplicate); grumpy's
whole-project pass is `survey` for that reason, since sdlc already has `audit`.

**grumpy's models.** OpenCode's `task` tool runs subagents, but its
parameters (`description`, `prompt`, `subagent_type`, `task_id`, `command`)
don't include a model, so grumpy's passes run on the session's model, as on Codex and
pi. `.sharpen/models.yaml` has no effect there.

## What was verified

These were checked live on 2026-12-03. OpenCode 1.19.6 was installed from npm
and pointed at a local mock OpenAI-compatible server that scripted the model's
tool calls. In a throwaway repo, with sharpen's plugins listed in
`opencode.json`:

- The bash tool saw `SDLC_PLUGIN_ROOT`, `GRUMPY_PLUGIN_ROOT` and
  `SHARPEN_HOST=opencode`.
- A first `git commit` on a feature branch armed a `small-medium` cycle and
  installed the pre-push hook, and the model got the arming notice in the
  tool's output.
- `gh pr create` was not run, and the model got the missing gates as the
  tool's result.
- `record-gate.py --record grumpy-review` was blocked the same way.
- `capabilities.opencode.json` was written, with `x-recording: automatic`.
- `session.idle` fired at the end of the run.
- `opencode debug skill` listed the plugins' skills from the paths the config
  hook added.

Not verified yet:

- A real model following `/sdlc:gate` and the grumpy passes end to end.
  The mock only proves the plumbing. `scripts/prove-chain.py --host opencode`
  runs that check; see [Proving the chain](hosts.md#proving-the-chain).
- The worktree guard (`sharpen.requireWorktree`). The tool and argument names
  come from OpenCode 1.19.6's source.
- An MCP PR tool's name in a live session. The test assumes OpenCode's
  `<server>_<tool>` naming.
- OpenCode versions other than 1.19.6, and its newer plugin API
  (`Plugin.define`), which these files don't use.

The benchmark runs on OpenCode too: `scripts/bench-grumpy.py run --host
opencode --model <provider/model>` sends each pass's SKILL.md to `opencode run
--format json --auto` on stdin and reads tokens and cost from its JSON events.
That command line ran against the mock model above; no real pass has been
benchmarked on OpenCode yet, so results record `flags_verified: false`.

`scripts/tests/opencode/plugins.test.mjs` replays the same cases against the
real python hooks with no OpenCode installed. `scripts/tests/test_ts_adapters.py`
runs it, along with the pi test.

## Ramp Inspect

Inspect is Ramp's background coding agent. Its public write-ups
([Modal](https://modal.com/blog/how-ramp-built-a-full-context-background-coding-agent-on-modal),
[The Pragmatic Engineer](https://newsletter.pragmaticengineer.com/p/why-ramp-built-inspect))
say that it runs OpenCode in Modal sandboxes, and that the sandboxes are built
from repository snapshots refreshed every 30 minutes. They say nothing about
skills, plugins or per-repo configuration. Open-Inspect
([ColeMurray/background-agents](https://github.com/ColeMurray/background-agents))
is an open-source rebuild of it, and it runs `.openinspect/setup.sh` at image
build. Ramp's own product may differ.

What OpenCode itself guarantees covers the repo side. The repo's `AGENTS.md`
(the managed SDLC block) comes with the checkout, and so does a committed
`opencode.json`. What's left is getting sharpen itself into the sandbox, in
whatever setup step Inspect offers (the image build, or a per-repo script like
Open-Inspect's `.openinspect/setup.sh`):

```sh
# Pin a release: Inspect rebuilds images on a schedule, and an unpinned clone
# would change the gate rules under a running team. Each plugin version is
# tagged <plugin>-v<version>; both plugins come from the one checkout.
git clone https://github.com/buritica/sharpen /opt/sharpen
git -C /opt/sharpen checkout sdlc-v4.30.0
python3 /opt/sharpen/plugins/sdlc/scripts/install-opencode.py
git config --global sharpen.prePush block
```

The last line makes the git pre-push hook refuse a push whose gates are
missing or stale, instead of warning. That matters if Inspect's control plane,
rather than the agent, opens the PR (see the open questions below): then no
tool hook sees the PR, and the push is the last point sharpen can stop it.
Auto-init installs the hook in the repo on the first commit to a branch.

The global install lands in the home directory of whoever runs the setup step.
If that isn't the user OpenCode runs as (an image built as root, an agent that
runs unprivileged), or the step can't write the home directory, install into
the repo instead and commit the result:

```sh
python3 /opt/sharpen/plugins/sdlc/scripts/install-opencode.py --project .
```

The committed paths then point at `/opt/sharpen`, so every sandbox needs
sharpen at that path.

Open questions that need an Inspect account to answer:

- **Setup.** Can a repo run its own setup step (like Open-Inspect's
  `.openinspect/setup.sh`), or change the image? If it can't, there is
  nowhere to clone sharpen and run the installer.
- **Config.** Does Inspect read the repo's `opencode.json`, or replace it with
  its own? Does it set `OPENCODE_DISABLE_PROJECT_CONFIG` or
  `OPENCODE_DISABLE_CLAUDE_CODE`?
- **PRs.** Does the agent open the PR with `gh` or a GitHub MCP tool, which
  the sdlc plugin gates, or does Inspect's control plane open it, which no
  tool hook sees? In the second case the git pre-push hook is the only check,
  and it blocks unfinished gates only with `git config sharpen.prePush
  block` (`sharpen.protectDefaultBranch` refuses pushes to the default branch
  either way; see [sdlc's README](../plugins/sdlc/README.md#protecting-the-default-branch)).
- **Version.** Which OpenCode version does Inspect run?
