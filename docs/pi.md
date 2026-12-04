# sharpen under pi

This repo's three plugins — `sdlc`, `grumpy`, `sdlc-guardrails` — also install
into the [pi coding agent](https://github.com/earendil-works/pi-coding-agent).
pi has no Claude Code `PreToolUse`/`PostToolUse`/`SessionStart` hook events and
no `Skill` tool, so the hooks are ported as pi **extensions** that translate pi
lifecycle events into the Claude hook payloads the existing pure-stdlib
`scripts/*.py` already read on stdin.

**The gate logic stays in Python.** Nothing here reimplements enforcement in
TypeScript. Each extension is a thin adapter: build the payload, spawn the
existing script, map its exit code / stderr / stdout back to a pi decision. The
repo's "pure stdlib" constraint holds — the adapters use only Node's built-in
`node:child_process`/`node:path`/`node:url`.

## Install

```sh
# the whole marketplace as one pi package
pi install git:https://github.com/buritica/sharpen

# or one plugin at a time
pi install git:https://github.com/buritica/sharpen --dir plugins/sdlc
pi install git:https://github.com/buritica/sharpen --dir plugins/grumpy
pi install git:https://github.com/buritica/sharpen --dir plugins/sdlc-guardrails
```

Each plugin has its own `package.json` with a `pi` manifest (skills +
extensions); the top-level `package.json` is pi's analog of the
`.claude-plugin/marketplace.json` listing, bundling all three for a single
install. The bundle's version is sdlc's version, so it moves whenever sdlc does.
`scripts/check-marketplace.py` keeps both registries consistent, versions included.

## Event mapping

| Claude hook | pi event | adapter action |
|---|---|---|
| `SessionStart` | `session_start` | run `session-start.py` (writes `capabilities.pi.json`; the extension exports `SHARPEN_HOST=pi`) |
| `PreToolUse` Bash | `tool_call` (bash) | run `enforce-sdlc-gates.py` then `block-direct-gate-record.py`; block on exit 2 |
| `PreToolUse` MCP PR tools | `tool_call` (any tool named `*create_pull_request` / `*create_merge_request`; pi has no built-in MCP, so this sees an MCP tool only when an extension registers it as its own pi tool, e.g. pi-mcp-extension's `mcp_<server>_create_pull_request` in direct mode. An adapter that routes every call through one proxy tool is not seen; the git pre-push floor covers it) | run `enforce-sdlc-gates.py` with the real tool name and input; block on exit 2 |
| `PostToolUse` Bash | `tool_result` (bash) | run `auto-init-gate-cycle.py`; append its exit-2 stderr and any `systemMessage` to the tool result and `ctx.ui.notify` them; drop exit-0 stderr (Claude Code's debug log) |
| `PreToolUse` Bash (guardrails) | `tool_call` (bash) | run `hooks/_block-main-commits.py`; block on exit 2 |
| `PostToolUse` Skill | — | **no pi equivalent** (pi has no `Skill` tool); not needed, gates record from receipts |
| `Stop` | `agent_end` | run `sweep-skill-receipts.py`: record every skill gate whose grumpy receipt is on disk; never blocks |

## Replicating the gate confirmations

Claude shows an interactive modal when a `PreToolUse` hook denies a tool, and
only a human can override. pi replicates this with `ctx.ui.confirm`:

- **TUI mode**: the denial reason is shown in a confirmation dialog with an
  explicit human "proceed anyway" override. This is the pi analog of the
  `SDLC_ALLOW_MAIN=1` escape hatch surfacing as a prompt — a human decision,
  never a model decision.
- **Headless (print/rpc/json) mode**: there is no human to ask, so the gate
  **fails closed** — the tool call is blocked with the reason, `terminate: true`.
  The model can never self-bypass, matching the fail-closed posture the scripts
  enforce.

The deny contract is unchanged from Claude: exit code `2` = deny, reason on
stderr, a `{"permissionDecision":"deny",...}` envelope on stdout. The adapter
maps exit 2 → block, and surfaces an allow-time `{"systemMessage":...}` caveat
via `ctx.ui.notify` and on the tool result, since a headless session has no
user to show it to.

**A script that can't run doesn't block.** If `python3` is missing, or a
script crashes or runs past its `hooks.json` timeout, the call goes ahead. The
user gets a `ctx.ui.notify` warning that it was not checked, and the same
notice, prefixed `[sharpen]`, is appended to the tool's result, where a
headless session's model reads it. When the tool returned `structuredContent`
(an MCP PR tool's URL and number), the patch carries it through, since pi
drops it from a patch that replaces `content` without it. pi hands a
programmatic caller (a code-mode script) `structuredContent` instead of the
text when both are present, so such a caller never sees the `[sharpen]` note;
only the model and the user do. `session_start` and
`agent_end` have no tool result, so a script there that can't run gets the
`ctx.ui.notify` warning only. This is the contract on every host; see
[When a hook can't run](hosts.md#when-a-hook-cant-run), which also covers what
failing open costs.

**Headless deny is intentionally quiet.** In print/rpc/json mode a blocked
tool call returns `{block:true, reason, terminate:true}` and the turn ends
with empty model output — the deny reason lives in the block result, so a
headless consumer that doesn't render it sees a silent end-of-turn. That is
the fail-closed posture working as designed, not a bug.

## Plugin roots in the shared SKILL.md bodies

Every plugin path in a `SKILL.md` is spelled
`${<PLUGIN>_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}`, with `SDLC`, `GRUMPY` or
`GUARDRAILS` as the prefix. pi has no text substitution and runs every plugin in one
process, so each extension exports its own variable (`SDLC_PLUGIN_ROOT`,
`GRUMPY_PLUGIN_ROOT`, `GUARDRAILS_PLUGIN_ROOT`) at load, and none of them sets
the shared `CLAUDE_PLUGIN_ROOT`: one shared value would point every plugin at
whichever extension loaded last. pi's bash tool spawns shells inheriting
`process.env`, so the skill bodies run verbatim. The sdlc extension also
exports `SHARPEN_HOST=pi` for host detection. `scripts/check-marketplace.py`
rejects any plugin path that isn't spelled this way. See
[`hosts.md`](hosts.md) for how each host resolves it.

## Known pi limitations

- **No `Skill` tool, and it doesn't matter.** Skill gates record from the
  receipt each grumpy pass writes as its last step, on every host. The gate
  chain runs `python3 "${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/record-gate.py" --verify
  <pass>` after each pass, and the extension's `agent_end` sweep records any
  receipt whose `--verify` was skipped (including a review receipt a later
  fix commit has moved past). grumpy's own extension exports
  `GRUMPY_PLUGIN_ROOT` so the passes find `receipt.py`. `--attest` remains the reason-required
  fallback for a pass that genuinely couldn't leave a receipt.
- **Flat skill names.** pi skills are flat-named, so two plugins in one
  package can't ship a skill of the same name. grumpy renamed its `audit` to
  `survey` in 2.23.0 so it no longer collides with sdlc's `audit`, and the
  top-level bundle now carries every skill. `scripts/check-marketplace.py`
  fails when two plugins ship a skill of the same name. If you installed
  grumpy on its own next to the bundle for the old `audit` skill, remove that
  separate install: the bundle now loads grumpy too, and two copies load
  every grumpy skill twice.
- **`$ARGUMENTS` in SKILL.md bodies** is a documented cross-host limitation (no
  shared arg convention); pi appends args as `User: <args>` text. Left as-is.

## Guardrails under pi

`sdlc-guardrails` is opt-in per repo (config at
`${CLAUDE_CONFIG_DIR:-~/.claude}/sdlc-guardrails.json`, or `/guard on`). The pi
extension shells out to the same `hooks/_block-main-commits.py`; a denied
main-branch commit shows the interactive override (TUI) or fails closed
(headless). `SDLC_ALLOW_MAIN=1` on the command itself still bypasses, as on
Claude Code.

## Testing

`scripts/tests/pi/extensions.test.mjs` exercises the adapters against a real
repo: an incomplete gate cycle, a
`gh pr create` tool call (blocked headless; in the TUI the human can override
or uphold), a hand-stamped skill gate (blocked), and a first commit (arms a
cycle), plus the guardrails extension on protected and unprotected branches.
It also pins the shared runner's contract: only exit 2 denies, while no
`python3`, a missing script, a crash and a timeout each let the call through
with a notice on the tool result (keeping its `structuredContent`), each
script's timeout matches `hooks/hooks.json`, and auto-init's output follows
Claude Code's PostToolUse rules (the cycle-armed notice reaches the tool
result).
Each extension loads against a stub pi API (`scripts/tests/pi/pi-stub.mjs`,
the two runtime type guards the extensions call) and spawns the real python
hooks, so a payload the scripts can't read fails as a wrong decision.

It needs Node 22.6+ and nothing from npm. One wrapper runs it together with
the OpenCode plugin test (see [`opencode.md`](opencode.md)):

```sh
python3 scripts/tests/test_ts_adapters.py --require-node
```

`scripts/run-tests.py` runs the same wrapper without `--require-node`, so it
prints SKIP when Node is missing; CI's `adapters` job passes the flag, so it
can't skip there. The stub covers only what the extensions call at
runtime, so a change in pi's real event shape is not caught here; that still
needs a live pi session.

### Checked live on pi 1.8.0

On 2026-12-04, pi 1.8.0 (npm `@earendil-works/pi-coding-agent`; the older
`@mariozechner/pi-coding-agent` is deprecated, and the extensions don't load
under it because they import the new name) ran headless (`--print --mode
json`) in a throwaway repo, with sharpen installed by `pi install <checkout>`
and again loaded per run with `-e` and `--skill`. A local mock
OpenAI-compatible server scripted the model's bash calls, so this proves the
event wiring, not a model following the skills:

- The bash tool saw `SDLC_PLUGIN_ROOT`, `GRUMPY_PLUGIN_ROOT`,
  `GUARDRAILS_PLUGIN_ROOT` and `SHARPEN_HOST`, and `session_start` wrote
  `capabilities.pi.json` with `x-recording: automatic`.
- A first commit on a feature branch armed a `small-medium` cycle and
  installed the pre-push hook.
- `gh pr create` was blocked headless with the missing gates as the tool's
  result and `terminate: true`; the stub `gh` never ran.
- `record-gate.py --record grumpy-review` was blocked the same way.
- A review receipt written by `receipt.py`, with no `--verify` after it, was
  recorded as `grumpy-review` by the `agent_end` sweep.

One gap showed up: the "gate cycle armed" notice went to `ctx.ui.notify`
only, so in headless mode the model never read it. sdlc 4.27.0 and later
(PR 79) append it to the bash tool's result, as the OpenCode plugin already
did; a copy of the plugins older than that, such as a checkout forked
before PR 79, still only notifies. A real model then followed `/sdlc:gate` and
every grumpy pass on pi 1.5.0 (a local `deepseek-v4-flash`), through
`scripts/prove-chain.py --host pi`: all four steps passed and every gate
recorded from its own evidence (see [`hosts.md`](hosts.md#proving-the-chain)).
