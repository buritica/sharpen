/**
 * sdlc-guardrails under pi — replicates the PreToolUse main-branch protection
 * hook and its interactive confirmation.
 *
 * The deny logic lives entirely in `hooks/_block-main-commits.py` (opt-in per
 * repo via `_guardrails_config.py` / `/guard on`, bypassable per command with
 * `SDLC_ALLOW_MAIN=1`). This adapter translates pi's `tool_call` (bash) event
 * into the Claude PreToolUse payload that script reads, and turns a deny into
 * an interactive confirmation — the pi analog of Claude's PreToolUse modal.
 *
 * Only an interactive human in the TUI can override (equivalent to the
 * `SDLC_ALLOW_MAIN=1` escape hatch surfacing as a prompt). Headless
 * (print/rpc) mode has no human to ask, so it fails closed and blocks.
 * `SDLC_ALLOW_MAIN=1` on the command itself still allows, exactly as in
 * Claude Code — the script already handles it.
 *
 * Exports `GUARDRAILS_PLUGIN_ROOT` into the process env so the guard
 * SKILL.md's `_guardrails_config.py` calls resolve under pi's bash tool. This
 * is a DEDICATED var, not `CLAUDE_PLUGIN_ROOT`: pi runs every plugin in one
 * process, so a shared value would be wrong for all but one of them. The
 * guard skill resolves `PLUGIN_ROOT="${GUARDRAILS_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}"`;
 * on Claude Code the braced inner name is filled in when the skill loads.
 * See docs/hosts.md.
 *
 * Only exit 2 denies. A guard that can't give a verdict (no `python3`, a
 * crash, a timeout) lets the command through, with a notice to the user and
 * on the tool's result that it was not checked, the same on every host
 * (docs/hosts.md, "When a hook can't run").
 *
 * Node stdlib only.
 */

import type {
  ExtensionAPI,
  ExtensionContext,
  ToolCallEventResult,
} from "@earendil-works/pi-coding-agent";
import { isToolCallEventType } from "@earendil-works/pi-coding-agent";
import { PLUGIN_ROOT, denyReason, notChecked, runHook } from "./lib/run-hook";

process.env.GUARDRAILS_PLUGIN_ROOT = PLUGIN_ROOT;

const GUARD = "_block-main-commits.py";

async function guardConfirmation(
  reason: string,
  ctx: ExtensionContext,
): Promise<ToolCallEventResult | undefined> {
  const clean = reason.trim() || "Protected-branch commit blocked.";
  if (ctx.hasUI && ctx.mode === "tui") {
    const proceed = await ctx.ui.confirm(
      "Protected-branch commit blocked",
      `${clean}\n\nProceed anyway? This is the interactive override for the SDLC_ALLOW_MAIN=1 escape hatch — only a human can grant it.`,
    );
    if (proceed) {
      ctx.ui.notify(`Protected-branch guard overridden by human — continuing.`, "warning");
      return undefined;
    }
  }
  return { block: true, reason: clean, terminate: true };
}

export default function (pi: ExtensionAPI) {
  // Not-checked notices waiting for their call's tool_result, by toolCallId.
  // ponytail: an entry leaks when a later extension blocks the call, so tool_result never fires; bound the map if one session's blocked calls reach the thousands
  const unchecked = new Map<string, string>();

  pi.on("tool_call", async (event, ctx) => {
    if (!isToolCallEventType("bash", event)) return;
    // Cheap pre-filter before spawning python: only git commit/push can touch
    // a protected branch. Over-matching only costs a spawn; never skip a real one.
    const command = event.input.command;
    if (!/\bgit\b/.test(command) || !/(commit|push)\b/.test(command)) return;
    const r = await runHook(
      GUARD,
      { hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command }, cwd: ctx.cwd },
      ctx.cwd,
    );
    if (r.denied) return guardConfirmation(denyReason(r), ctx);
    if (r.failure) {
      const note = notChecked(GUARD, r);
      ctx.ui.notify(note, "warning");
      unchecked.set(event.toolCallId, note);
    }
    return;
  });

  pi.on("tool_result", async (event) => {
    const note = unchecked.get(event.toolCallId);
    if (!note) return;
    unchecked.delete(event.toolCallId);
    return { content: [...(event.content ?? []), { type: "text", text: `[sharpen] ${note}` }] };
  });
}
