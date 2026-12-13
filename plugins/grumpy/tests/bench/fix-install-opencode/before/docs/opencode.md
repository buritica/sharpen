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
| sdlc-guardrails | `plugins/sdlc-guardrails/opencode/guardrails.ts` | The main-branch guard, the `guard` skill and `/sdlc-guardrails:guard` |

As on pi, these files contain no gate logic. They turn OpenCode events into
the Claude hook payloads that the stdlib `scripts/*.py` read on stdin, and
turn the scripts' exit codes back into OpenCode decisions.

## Install

Clone sharpen somewhere stable, then list the plugin files in an
`opencode.json`: the project's own file, or `~/.config/opencode/opencode.json`
for every project on the machine.

```sh
git clone https://github.com/buritica/sharpen ~/.local/share/sharpen
```

```json
{
  "plugin": [
    "/home/you/.local/share/sharpen/plugins/sdlc/opencode/sdlc.ts",
    "/home/you/.local/share/sharpen/plugins/grumpy/opencode/grumpy.ts"
  ]
}
```

Add `plugins/sdlc-guardrails/opencode/guardrails.ts` too if you want the
main-branch guard. The paths must be absolute: OpenCode 1.19.6 does not expand
`~` in a `plugin` entry, and a path it can't load is skipped without an error.
Nothing needs to be copied into the repo. The plugins add their own skill
directories to OpenCode's `skills.paths`, and register the commands, when
OpenCode loads its config. `opencode debug skill` lists what loaded.

To update, run `git pull` in the clone and restart OpenCode. OpenCode reads no
version manifest, so there is no version for it to check.

## Event mapping

Confirmed live on OpenCode 1.19.6 (see [What was verified](#what-was-verified)):

| Claude hook | OpenCode hook | What the sdlc plugin does |
|---|---|---|
| `SessionStart` | plugin init (once per project directory) | Runs `session-start.py`, which writes `.sharpen/data/capabilities.opencode.json` |
| `PreToolUse` Bash | `tool.execute.before`, tool `bash` | Runs `enforce-sdlc-gates.py` and `block-direct-gate-record.py`, and throws on a deny |
| `PreToolUse` MCP | `tool.execute.before`, tool `<server>_create_pull_request` or `_create_merge_request` | Runs `enforce-sdlc-gates.py`, and throws on a deny |
| `PostToolUse` Bash | `tool.execute.after`, tool `bash` | Runs `auto-init-gate-cycle.py`, and appends its notice to the tool output |
| `Stop` | `event`, type `session.idle` | Runs `sweep-skill-receipts.py` |
| `PostToolUse` Skill | none | Not needed: gates 2 to 6 record from grumpy receipts |

**A denial fails closed.** When `tool.execute.before` throws, OpenCode skips the
call and gives the model the error text as the tool's result. The text is the
script's own message, so the model reads which gates are missing and how to
finish them. Unlike pi, there is no human override prompt. OpenCode's tool
hooks can't ask for one, and a background agent like Inspect's has nobody to
ask. A person who wants to skip the gate runs the command themselves.

**A script that can't run doesn't block.** Only exit 2 is a denial, the same
contract as on Claude Code. If `python3` is missing or a script crashes, the
call goes ahead and its output gets a `[sharpen]` notice that it was not
checked. The gate runs on every bash call, so treating a crash as a denial
would stop the session's shell entirely.

**Notices go into the tool output.** Claude Code shows a hook's allow-time
caveat or the "gate cycle armed" notice to the user. A headless OpenCode
session has no user to show them to, so the sdlc plugin appends them to the
bash tool's output, prefixed `[sharpen]`, where the model reads them.

**Plugin roots.** Each plugin sets its own variable (`SDLC_PLUGIN_ROOT`,
`GRUMPY_PLUGIN_ROOT`, `GUARDRAILS_PLUGIN_ROOT`) through OpenCode's `shell.env`
hook, which reaches every shell the bash tool starts. The sdlc plugin also
sets `SHARPEN_HOST=opencode`. None sets the shared `CLAUDE_PLUGIN_ROOT`:
OpenCode runs every plugin in one process, so one shared value would be wrong
for all but one plugin ([`hosts.md`](hosts.md#plugin-roots-in-skill-text)).

**Skills and commands.** Each skill is added to `skills.paths` one directory at
a time, and gets a `/<plugin>:<skill>` command (`/sdlc:gate`,
`/grumpy:review`) that loads it. A command you define under the same name
wins. OpenCode's skill names are flat, so grumpy's `audit` is left out because
sdlc's `audit` has the same name. pi's top-level bundle does the same.

**grumpy's models.** OpenCode's `task` tool runs subagents, but its
parameters (`description`, `prompt`, `subagent_type`, `task_id`, `command`)
don't include a model, so grumpy's passes run on the session's model, as on Codex and
pi. `.sharpen/models.yaml` has no effect there.

## What was verified

These were checked live on 2026-12-03. OpenCode 1.19.6 was installed from npm
and pointed at a local mock OpenAI-compatible server that scripted the model's
tool calls. In a throwaway repo, with the three plugins listed in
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
  The mock only proves the plumbing.
- An MCP PR tool's name in a live session. The test assumes OpenCode's
  `<server>_<tool>` naming.
- OpenCode versions other than 1.19.6, and its newer plugin API
  (`Plugin.define`), which these files don't use.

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

What OpenCode itself guarantees is enough for the repo-level part. The repo's
`AGENTS.md` (the managed SDLC block) and its `opencode.json` both come with
the checkout. Getting sharpen itself into the sandbox needs one of these:

1. An image or setup step that clones sharpen to a fixed path, plus a
   committed `opencode.json` whose `plugin` entries point there.
2. A machine-wide `~/.config/opencode/opencode.json` in Inspect's image, if
   Ramp lets you change the image.

Open questions that need an Inspect account to answer:

- **Setup.** Can a repo run its own setup step (like Open-Inspect's
  `.openinspect/setup.sh`), or change the image? If it can't, option 1 has
  nowhere to clone sharpen.
- **Config.** Does Inspect read the repo's `opencode.json`, or replace it with
  its own? Does it set `OPENCODE_DISABLE_PROJECT_CONFIG` or
  `OPENCODE_DISABLE_CLAUDE_CODE`?
- **PRs.** Does the agent open the PR with `gh` or a GitHub MCP tool, which
  the sdlc plugin gates, or does Inspect's control plane open it, which no
  tool hook sees? In the second case the git pre-push hook is the only check,
  and it blocks only with `git config sharpen.prePush block`.
- **Version.** Which OpenCode version does Inspect run?
