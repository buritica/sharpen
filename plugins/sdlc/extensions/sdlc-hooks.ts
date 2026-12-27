/**
 * sdlc under pi — replicates the Claude Code hook layer and its interactive
 * gate confirmations.
 *
 * pi has no PreToolUse/PostToolUse/SessionStart hook events and no `Skill`
 * tool. Every gate decision still lives in the pure-stdlib python scripts in
 * `plugins/sdlc/scripts/`; this adapter only translates pi lifecycle events
 * into the Claude hook payloads those scripts read on stdin, and turns their
 * exit codes back into pi tool-call decisions.
 *
 * Event mapping (see docs/pi.md for the full contract):
 *   SessionStart     -> pi `session_start`          -> session-start.py
 *                      (reason `startup`)         -> worktree-note.py
 *   PreToolUse Bash  -> pi `tool_call` (bash)       -> enforce-sdlc-gates.py
 *   PreToolUse MCP   -> pi `tool_call` (*create_pull_request,
 *                       *create_merge_request)     -> enforce-sdlc-gates.py
 *                                                    -> block-direct-gate-record.py
 *   PreToolUse edits -> pi `tool_call` (edit, write, and bash that mentions a
 *                       commit)                    -> worktree-guard.py
 *   PostToolUse Bash -> pi `tool_result` (bash)     -> auto-init-gate-cycle.py
 *   Stop             -> pi `agent_end`              -> sweep-skill-receipts.py
 *   PostToolUse Skill -> no pi equivalent (no Skill tool). Skill-gated gates
 *                        record from grumpy receipts: the gate chain runs
 *                        `record-gate.py --verify <skill>` after each pass,
 *                        and the agent_end sweep records any receipt on HEAD
 *                        or an ancestor of it.
 *
 * Only exit 2 denies. A script that can't give a verdict (no `python3`, a
 * crash, a timeout) lets the call through with a notice that it was not
 * checked, the same on every host; `runHook` owns that contract and the
 * timeouts (docs/hosts.md, "When a hook can't run"). The notice goes to the
 * user through `ctx.ui.notify` and to the model on the tool's result, since a
 * headless session has no user to show it to.
 *
 * The gate confirmation: when a PreToolUse hook denies, Claude shows an
 * interactive modal with the reason and lets a human confirm. pi replicates
 * this with `ctx.ui.confirm`. Only an interactive human in the TUI can
 * override — in headless (print/rpc) mode there is no human to ask, so the
 * gate FAILS CLOSED. The model can never self-bypass; that matches the
 * fail-closed posture the scripts enforce.
 *
 * Also exports `SDLC_PLUGIN_ROOT` into the process env, so the SKILL.md
 * references spelled `${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}` resolve under
 * pi's bash tool, whose spawned shells inherit `process.env`. Each plugin
 * exports its OWN variable; none sets the shared `CLAUDE_PLUGIN_ROOT`, because
 * pi runs every plugin in one process and one shared value is wrong for all but
 * one of them (see docs/hosts.md). `SHARPEN_HOST=pi` is exported too, so the
 * session-start adapter and any script the agent runs know which host this is.
 *
 * Node stdlib only — the repo's "pure stdlib" constraint, in TS.
 */

import type {
  ExtensionAPI,
  ExtensionContext,
  ToolCallEventResult,
} from "@earendil-works/pi-coding-agent";
import { isBashToolResult, isToolCallEventType } from "@earendil-works/pi-coding-agent";
import { PLUGIN_ROOT, maybeCommit, notChecked, runHook, withNotes } from "./lib/run-hook";

// Let SKILL.md `${SDLC_PLUGIN_ROOT:-...}/scripts/...` references run under
// pi's bash tool (its spawned shells inherit process.env), and declare the host.
process.env.SDLC_PLUGIN_ROOT = PLUGIN_ROOT;
process.env.SHARPEN_HOST = "pi";

/**
 * Replicate a Claude PreToolUse denial's interactive confirmation.
 *
 * Returns a `tool_call` result: `{ block: true, reason }` to deny, or
 * `undefined` to allow (human override). Headless -> always deny.
 */
async function gateConfirmation(
  reason: string,
  title: string,
  fixHint: string,
  ctx: ExtensionContext,
): Promise<ToolCallEventResult | undefined> {
  const clean = reason.trim() || title;
  if (ctx.hasUI && ctx.mode === "tui") {
    const proceed = await ctx.ui.confirm(
      title,
      `${clean}\n\n${fixHint}\n\nProceed anyway? Only an interactive human can override this gate.`,
    );
    if (proceed) {
      ctx.ui.notify(`SDLC gate overridden by human — continuing.\n\n${clean}`, "warning");
      return undefined;
    }
  }
  return { block: true, reason: clean, terminate: true };
}

// Same suffix rule as pr_paths._MCP_PR_TOOL (python stays the source of truth).
const MCP_PR_TOOL = /(?:^|_)create_(?:pull|merge)_request$/;

// pi's file tools, under the names hooks.json matches.
const EDIT_TOOLS: Record<string, string> = { edit: "Edit", write: "Write" };

/**
 * worktree-guard.py: with sharpen.requireWorktree on, no edit or commit in the
 * main checkout. No confirm prompt and no `terminate`, unlike the gates: the
 * reason tells the model how to carry on in a worktree, so the turn goes on.
 */
async function worktreeGuard(
  toolName: string,
  toolInput: object,
  ctx: ExtensionContext,
): Promise<{ block?: ToolCallEventResult; notes: string[] }> {
  const payload = { hook_event_name: "PreToolUse", tool_name: toolName, tool_input: toolInput, cwd: ctx.cwd };
  const out = await runHook("worktree-guard.py", payload, ctx.cwd);
  if (out.denied) return { block: { block: true, reason: out.stderr.trim() }, notes: [] };
  const notes: string[] = [];
  if (out.failure) notes.push(notChecked("worktree-guard.py", out));
  if (out.systemMessage) notes.push(out.systemMessage);
  for (const n of notes) ctx.ui.notify(n, "warning");
  return { notes };
}

export default function (pi: ExtensionAPI) {
  // Not-checked notices waiting for their call's tool_result, by toolCallId.
  // ponytail: an entry leaks when a later extension blocks the call, so tool_result never fires; bound the map if one session's blocked calls reach the thousands
  const held = new Map<string, string[]>();

  // SessionStart: write the capability manifest the gate store reads.
  pi.on("session_start", async (event, ctx) => {
    const out = await runHook("session-start.py", {}, ctx.cwd);
    if (out.failure) {
      ctx.ui.notify(notChecked("session-start.py", out, "the capability manifest was not written"), "warning");
    }
    // As the `startup` matcher in hooks.json: not on a reload, resume or fork.
    // Nobody is there to read it in a headless run.
    if (event.reason === "startup" && ctx.hasUI) {
      const note = await runHook("worktree-note.py", {}, ctx.cwd);
      if (note.systemMessage) ctx.ui.notify(note.systemMessage, "info");
    }
  });

  // PreToolUse: block every PR path (see pr_paths.py) until gates pass, and block direct
  // `record-gate.py --record` for skill-gated gates.
  pi.on("tool_call", async (event, ctx) => {
    // An MCP PR tool that pi sees as its own tool (an MCP extension that
    // registers each server tool directly, e.g. pi-mcp-extension's
    // `mcp_<server>_create_pull_request` in direct mode) goes through the same
    // script under its own name; pr_paths.py decides whether it is a PR. pi
    // ships no MCP of its own, and an adapter that routes every call through
    // one proxy tool hides the real tool name from this filter: the git
    // pre-push floor covers that case. Name-only filter here so python isn't
    // spawned on every tool call.
    const bash = isToolCallEventType("bash", event) ? event : null;
    const edit = EDIT_TOOLS[event.toolName];
    if (edit || (bash && maybeCommit(bash.input.command))) {
      const guard = await worktreeGuard(edit ?? "Bash", event.input, ctx);
      if (guard.block) return guard.block;
      if (guard.notes.length) held.set(event.toolCallId, guard.notes);
    }
    if (!bash && !MCP_PR_TOOL.test(event.toolName)) return;
    const payload = {
      hook_event_name: "PreToolUse",
      tool_name: bash ? "Bash" : event.toolName,
      tool_input: bash ? { command: bash.input.command } : event.input,
      cwd: ctx.cwd,
    };

    const notes: string[] = [];
    // enforce-sdlc-gates.py: block an ungated PR on any path.
    // ponytail: pi preflights parallel tool calls one at a time, so a hung gate script stalls a batch by its timeout per call; skip the rest of the batch after one timeout if a batch is ever seen waiting more than 30s
    const enforce = await runHook("enforce-sdlc-gates.py", payload, ctx.cwd);
    if (enforce.denied) {
      return gateConfirmation(
        enforce.stderr,
        "SDLC gate incomplete — block PR?",
        "Run /sdlc:gate to finish the chain, then retry.",
        ctx,
      );
    }
    // ponytail: the not-checked notice lives only in this session's notify and tool result; persist it under .sharpen/data if an ungated PR is ever traced to a gate that couldn't run
    if (enforce.failure) notes.push(notChecked("enforce-sdlc-gates.py", enforce));

    // block-direct-gate-record.py: block manual stamping of skill-gated gates.
    // Mirror its own cheap pre-filter so we don't spawn python on every Bash call.
    if (bash && /record-gate|auto-record-skill-gate/.test(bash.input.command)) {
      const direct = await runHook("block-direct-gate-record.py", payload, ctx.cwd);
      if (direct.denied) {
        return gateConfirmation(
          direct.stderr,
          "Direct gate recording blocked",
          "Run the skill itself; the gate records when it finishes.",
          ctx,
        );
      }
      if (direct.failure) notes.push(notChecked("block-direct-gate-record.py", direct));
    }

    for (const n of notes) ctx.ui.notify(n, "warning");
    // Claude Code shows a systemMessage to the user; a headless session has
    // none, so the model gets it on the result too.
    if (enforce.systemMessage) {
      ctx.ui.notify(enforce.systemMessage, "info");
      notes.push(enforce.systemMessage);
    }
    if (notes.length) held.set(event.toolCallId, [...(held.get(event.toolCallId) ?? []), ...notes]);
    return;
  });

  // Stop (Claude) -> agent_end (pi): record skill gates whose grumpy receipts
  // are already on disk, in case a pass's final `record-gate.py --verify` was
  // skipped. Never blocks; a notice only when something recorded, or when the
  // sweep could not run (then a gate that should have recorded may not have).
  pi.on("agent_end", async (_event, ctx) => {
    const out = await runHook(
      "sweep-skill-receipts.py",
      { hook_event_name: "Stop", host: "pi", cwd: ctx.cwd },
      ctx.cwd,
    );
    if (out.failure) {
      ctx.ui.notify(notChecked("sweep-skill-receipts.py", out, "gates may not have been recorded from receipts (check the gate status)"), "warning");
    }
    if (out.systemMessage) ctx.ui.notify(out.systemMessage, "info");
  });

  // PostToolUse Bash: auto-init a gate cycle on the first commit to a branch.
  // Also hands the model the not-checked notices tool_call held for this call.
  pi.on("tool_result", async (event, ctx) => {
    const notes = held.get(event.toolCallId) ?? [];
    held.delete(event.toolCallId);
    const done = () => (notes.length ? withNotes(event, notes) : undefined);
    if (!isBashToolResult(event)) return done();
    const command = event.input.command as string;
    if (!maybeCommit(command)) return done();
    // ponytail: runHook ignores ctx.signal, so Esc during a slow auto-init waits out its hooks.json timeout; pass the signal through if Esc is ever reported not cancelling a commit's result
    const out = await runHook(
      "auto-init-gate-cycle.py",
      {
        hook_event_name: "PostToolUse",
        tool_name: "Bash",
        tool_input: { command },
        tool_response: { is_error: event.isError },
        cwd: ctx.cwd,
      },
      ctx.cwd,
    );
    // As Claude Code's PostToolUse: exit 2's stderr is for the model (here also
    // the user), exit 0's stderr is debug-log only and dropped, and a stdout
    // systemMessage is for the user (here also the model, for headless runs).
    const surfaced = out.failure
      ? notChecked("auto-init-gate-cycle.py", out, "a gate cycle may not have been armed (check the gate status)")
      : out.denied
        ? out.stderr.trim()
        : "";
    const shown: [string, "warning" | "info"][] = [
      [surfaced, "warning"],
      [out.systemMessage ?? "", "info"],
    ];
    for (const [msg, level] of shown) {
      if (!msg) continue;
      ctx.ui.notify(msg, level);
      notes.push(msg);
    }
    return done();
  });
}
