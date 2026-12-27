/**
 * sdlc under OpenCode — the Claude Code hook layer as an OpenCode plugin.
 *
 * OpenCode (the agent Ramp's Inspect runs) has no Claude hooks and no plugin
 * marketplace, but its plugins get the same lifecycle points. Every gate
 * decision still lives in the stdlib python scripts in `plugins/sdlc/scripts/`;
 * this file only turns OpenCode events into the Claude hook payloads those
 * scripts read on stdin, and their exit codes back into OpenCode decisions.
 * It reuses the pi adapter's `runHook`, so both adapters spawn the scripts the
 * same way.
 *
 * Event mapping (see docs/opencode.md; confirmed live on OpenCode 1.19.6):
 *   SessionStart      -> plugin init                 -> session-start.py
 *   PreToolUse Bash   -> `tool.execute.before` bash  -> enforce-sdlc-gates.py,
 *                                                      block-direct-gate-record.py
 *   PreToolUse MCP    -> `tool.execute.before` on    -> enforce-sdlc-gates.py
 *                        `<server>_create_pull_request` / `_create_merge_request`
 *   PreToolUse edits  -> `tool.execute.before` on    -> worktree-guard.py
 *                        edit, write, apply_patch, and bash that mentions a commit
 *   PostToolUse Bash  -> `tool.execute.after` bash   -> auto-init-gate-cycle.py
 *   Stop              -> `session.idle` event        -> sweep-skill-receipts.py
 *   PostToolUse Skill -> none: OpenCode's `skill` tool fires when a skill
 *                        loads, not when its pass finishes. Gates 2-6 record
 *                        from grumpy receipts, through `--verify` and the
 *                        idle sweep, as on pi.
 *
 * A denial (exit 2, the scripts' deny contract) throws from
 * `tool.execute.before`: OpenCode then skips the call and hands the error text
 * to the model as the tool's result. There is no human override prompt,
 * because OpenCode's tool hooks can't ask one and a background agent has
 * nobody to ask: the gate fails closed. A script that can't give a verdict
 * (no `python3`, a crash, a timeout) does not block, on any host: the call
 * goes ahead with a notice that it was not checked. `runHook` owns that
 * contract and the timeouts (docs/hosts.md, "When a hook can't run").
 *
 * Messages that Claude Code shows the user (an allow-time caveat, the
 * cycle-armed notice) are appended to the tool's output instead, the only
 * place a headless OpenCode session reads them.
 *
 * Skills and commands: the `config` hook adds each skill directory to
 * `skills.paths`, and registers `/sdlc:<name>` commands that load the skill,
 * so nothing has to be copied into the repo. `SDLC_PLUGIN_ROOT` and
 * `SHARPEN_HOST=opencode` reach the bash tool through `shell.env` (and
 * `process.env`, for the scripts this file spawns).
 *
 * Node stdlib only (OpenCode runs plugins on Bun, which provides it). Export
 * nothing but the plugin: OpenCode calls every exported function as one.
 */

import type { Plugin } from "@opencode-ai/plugin";
import { type HookResult, PLUGIN_ROOT, notChecked, runHook } from "../extensions/lib/run-hook";
import { registerSkills } from "./lib/skills";

const HOST = "opencode";
const ENV = { SDLC_PLUGIN_ROOT: PLUGIN_ROOT, SHARPEN_HOST: HOST };
Object.assign(process.env, ENV);

// Same suffix rule as pr_paths._MCP_PR_TOOL (python stays the source of truth).
// OpenCode names an MCP tool `<server>_<tool>`.
const MCP_PR_TOOL = /(?:^|_)create_(?:pull|merge)_request$/;

const EDIT_TOOL = /^(?:edit|write|apply_patch)$/;

// Conservative pre-filter, as on pi: over-matching costs one spawn,
// under-matching would leave a branch without a gate cycle.
const maybeCommit = (command: string) => /\bgit\b/.test(command) && /commit|\bci\b/.test(command);

/**
 * A hook with no tool output to carry its notice (plugin init, session.idle)
 * still says when it could not run: on stderr, where OpenCode's log keeps it.
 */
function logFailure(script: string, r: HookResult, outcome: string): void {
  if (r.failure) console.error(`[sharpen] ${notChecked(script, r, outcome)}`);
}

export const SharpenSdlc: Plugin = async ({ directory }) => {
  logFailure(
    "session-start.py",
    await runHook("session-start.py", { hook_event_name: "SessionStart", cwd: directory }, directory),
    "the capability manifest was not written",
  );
  // Notices to append to a call's output, keyed by callID.
  // ponytail: an entry leaks when a later plugin denies the call, so `after` never runs; bound the map if one session's denied calls reach the thousands
  const notices = new Map<string, string>();

  return {
    config: async (cfg) => registerSkills(cfg, PLUGIN_ROOT, "sdlc"),

    "shell.env": async (_input, output) => {
      Object.assign(output.env, ENV);
    },

    "tool.execute.before": async (input, output) => {
      const isBash = input.tool === "bash";
      const isEdit = EDIT_TOOL.test(input.tool);
      if (!isBash && !isEdit && !MCP_PR_TOOL.test(input.tool)) return;
      const command = isBash ? String(output.args?.command ?? "") : "";
      const payload = {
        hook_event_name: "PreToolUse",
        tool_name: isBash ? "Bash" : input.tool,
        tool_input: isBash ? { command } : output.args,
        cwd: directory,
      };

      const held: string[] = [];
      const hold = () => {
        if (held.length) notices.set(input.callID, held.join("\n\n[sharpen] "));
      };
      if (isEdit || maybeCommit(command)) {
        const guard = await runHook("worktree-guard.py", payload, directory);
        if (guard.denied) throw new Error(guard.stderr.trim() || "Work in a linked worktree, not the main checkout.");
        if (guard.failure) held.push(notChecked("worktree-guard.py", guard));
        if (guard.systemMessage) held.push(guard.systemMessage);
      }
      if (isEdit) return hold();

      const enforce = await runHook("enforce-sdlc-gates.py", payload, directory);
      // The script's own message already says how to finish the chain.
      if (enforce.denied) {
        throw new Error(enforce.stderr.trim() || "SDLC gate incomplete. Run /sdlc:gate, then retry.");
      }
      // ponytail: the not-checked notice lives only in this tool output; persist it under .sharpen/data if an ungated PR is ever traced to a gate that couldn't run
      if (enforce.failure) held.push(notChecked("enforce-sdlc-gates.py", enforce));

      // Mirror block-direct-gate-record.py's own cheap pre-filter.
      if (isBash && /record-gate|auto-record-skill-gate/.test(command)) {
        const direct = await runHook("block-direct-gate-record.py", payload, directory);
        if (direct.denied) {
          throw new Error(direct.stderr.trim() || "Direct gate recording blocked: run the skill itself.");
        }
        if (direct.failure) held.push(notChecked("block-direct-gate-record.py", direct));
      }

      if (enforce.systemMessage) held.push(enforce.systemMessage);
      hold();
    },

    "tool.execute.after": async (input, output) => {
      const notes: string[] = [];
      const held = notices.get(input.callID);
      if (held) notes.push(held);
      notices.delete(input.callID);

      const command = String(input.args?.command ?? "");
      if (input.tool === "bash" && maybeCommit(command)) {
        const exit = output.metadata?.exit;
        const out = await runHook(
          "auto-init-gate-cycle.py",
          {
            hook_event_name: "PostToolUse",
            tool_name: "Bash",
            tool_input: { command },
            tool_response: { is_error: typeof exit === "number" && exit !== 0 },
            cwd: directory,
          },
          directory,
        );
        // As Claude Code's PostToolUse: exit 2's stderr and a stdout
        // systemMessage are shown; exit 0's stderr is debug-log only.
        if (out.failure) notes.push(notChecked("auto-init-gate-cycle.py", out, "a gate cycle may not have been armed (check the gate status)"));
        else if (out.denied && out.stderr.trim()) notes.push(out.stderr.trim());
        if (out.systemMessage) notes.push(out.systemMessage);
      }

      if (notes.length) output.output = `${output.output ?? ""}\n\n[sharpen] ${notes.join("\n\n[sharpen] ")}`;
    },

    event: async ({ event }) => {
      if (event.type !== "session.idle") return;
      logFailure(
        "sweep-skill-receipts.py",
        await runHook("sweep-skill-receipts.py", { hook_event_name: "Stop", host: HOST, cwd: directory }, directory),
        "gates may not have been recorded from receipts (check the gate status)",
      );
    },
  };
};
