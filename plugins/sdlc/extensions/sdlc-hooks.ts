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
 *   PreToolUse Bash  -> pi `tool_call` (bash)       -> enforce-sdlc-gates.py
 *   PreToolUse MCP   -> pi `tool_call` (*create_pull_request,
 *                       *create_merge_request)     -> enforce-sdlc-gates.py
 *                                                    -> block-direct-gate-record.py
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
import { PLUGIN_ROOT, notChecked, runHook } from "./lib/run-hook";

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

/** Append `[sharpen]` notes to a tool result's content, for the model to read. */
function withNotes(content: unknown, notes: string[]) {
  const text = notes.map((n) => `[sharpen] ${n}`).join("\n\n");
  return { content: [...(Array.isArray(content) ? content : []), { type: "text", text }] };
}

export default function (pi: ExtensionAPI) {
  // Not-checked notices waiting for their call's tool_result, by toolCallId.
  // ponytail: an entry leaks when a later extension blocks the call, so tool_result never fires; bound the map if one session's blocked calls reach the thousands
  const held = new Map<string, string[]>();

  // SessionStart: write the capability manifest the gate store reads.
  pi.on("session_start", async (_event, ctx) => {
    await runHook("session-start.py", {}, ctx.cwd);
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
    if (!bash && !MCP_PR_TOOL.test(event.toolName)) return;
    const payload = {
      hook_event_name: "PreToolUse",
      tool_name: bash ? "Bash" : event.toolName,
      tool_input: bash ? { command: bash.input.command } : event.input,
      cwd: ctx.cwd,
    };

    const notes: string[] = [];
    // enforce-sdlc-gates.py: block an ungated PR on any path.
    const enforce = await runHook("enforce-sdlc-gates.py", payload, ctx.cwd);
    if (enforce.denied) {
      return gateConfirmation(
        enforce.stderr,
        "SDLC gate incomplete — block PR?",
        "Run /sdlc:gate to finish the chain, then retry.",
        ctx,
      );
    }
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
    if (notes.length) held.set(event.toolCallId, notes);
    if (enforce.systemMessage) ctx.ui.notify(enforce.systemMessage, "info");
    return;
  });

  // Stop (Claude) -> agent_end (pi): record skill gates whose grumpy receipts
  // are already on disk, in case a pass's final `record-gate.py --verify` was
  // skipped. Never blocks; a notice only when something recorded.
  pi.on("agent_end", async (_event, ctx) => {
    const out = await runHook(
      "sweep-skill-receipts.py",
      { hook_event_name: "Stop", host: "pi", cwd: ctx.cwd },
      ctx.cwd,
    );
    if (out.systemMessage) ctx.ui.notify(out.systemMessage, "info");
  });

  // PostToolUse Bash: auto-init a gate cycle on the first commit to a branch.
  // Also hands the model the not-checked notices tool_call held for this call.
  pi.on("tool_result", async (event, ctx) => {
    const notes = held.get(event.toolCallId) ?? [];
    held.delete(event.toolCallId);
    const done = () => (notes.length ? withNotes(event.content, notes) : undefined);
    if (!isBashToolResult(event)) return done();
    const command = event.input.command as string;
    // Conservative pre-filter: never skip a real commit. `git -C <wt> commit`,
    // `git commit`, aliases (`ci`), all match; over-matching only costs a
    // wasted python spawn on a near-commit, under-matching would ship an
    // ungated branch.
    if (!/\bgit\b/.test(command) || !/commit|\bci\b/.test(command)) return done();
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
    if (out.failure) {
      const note = `auto-init-gate-cycle.py could not run (${out.failure}), so no gate cycle was armed.`;
      ctx.ui.notify(note, "warning");
      notes.push(note);
    } else if (out.stderr.trim()) {
      ctx.ui.notify(out.stderr.trim(), "warning");
    }
    return done();
  });
}
