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
 *   PreToolUse Bash   -> `tool.execute.before` bash  -> enforce-sdlc-gates.py
 *   PreToolUse MCP    -> `tool.execute.before` on    -> block-direct-gate-record.py
 *                        `<server>_create_pull_request` / `_create_merge_request`
 *   PostToolUse Bash  -> `tool.execute.after` bash   -> auto-init-gate-cycle.py
 *   Stop              -> `session.idle` event        -> sweep-skill-receipts.py
 *   PostToolUse Skill -> none: OpenCode's `skill` tool fires when a skill
 *                        loads, not when its pass finishes. Gates 2-6 record
 *                        from grumpy receipts, through `--verify` and the
 *                        idle sweep, as on pi.
 *
 * A denial throws from `tool.execute.before`: OpenCode then skips the call and
 * hands the error text to the model as the tool's result. There is no human
 * override prompt, because OpenCode's tool hooks can't ask one and a
 * background agent has nobody to ask: the gate fails closed.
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
import { PLUGIN_ROOT, runHook } from "../extensions/lib/run-hook";
import { registerSkills } from "./lib/skills";

const HOST = "opencode";
const ENV = { SDLC_PLUGIN_ROOT: PLUGIN_ROOT, SHARPEN_HOST: HOST };
Object.assign(process.env, ENV);

// Same suffix rule as pr_paths._MCP_PR_TOOL (python stays the source of truth).
// OpenCode names an MCP tool `<server>_<tool>`.
const MCP_PR_TOOL = /(?:^|_)create_(?:pull|merge)_request$/;

export const SharpenSdlc: Plugin = async ({ directory }) => {
  await runHook("session-start.py", { hook_event_name: "SessionStart", cwd: directory }, directory);
  // Notices to append to a call's output, keyed by callID.
  const notices = new Map<string, string>();

  return {
    config: async (cfg) => registerSkills(cfg, PLUGIN_ROOT, "sdlc"),

    "shell.env": async (_input, output) => {
      Object.assign(output.env, ENV);
    },

    "tool.execute.before": async (input, output) => {
      const isBash = input.tool === "bash";
      if (!isBash && !MCP_PR_TOOL.test(input.tool)) return;
      const command = isBash ? String(output.args?.command ?? "") : "";
      const payload = {
        hook_event_name: "PreToolUse",
        tool_name: isBash ? "Bash" : input.tool,
        tool_input: isBash ? { command } : output.args,
        cwd: directory,
      };

      const enforce = await runHook("enforce-sdlc-gates.py", payload, directory);
      if (enforce.exitCode !== 0) {
        // The script's own message already says how to finish the chain.
        throw new Error(enforce.stderr.trim() || "SDLC gate incomplete. Run /sdlc:gate, then retry.");
      }

      // Mirror block-direct-gate-record.py's own cheap pre-filter.
      if (isBash && /record-gate|auto-record-skill-gate/.test(command)) {
        const direct = await runHook("block-direct-gate-record.py", payload, directory);
        if (direct.exitCode !== 0) {
          throw new Error(direct.stderr.trim() || "Direct gate recording blocked: run the skill itself.");
        }
      }

      if (enforce.systemMessage) notices.set(input.callID, enforce.systemMessage);
    },

    "tool.execute.after": async (input, output) => {
      const notes: string[] = [];
      const held = notices.get(input.callID);
      if (held) notes.push(held);
      notices.delete(input.callID);

      const command = String(input.args?.command ?? "");
      // Conservative pre-filter, as on pi: over-matching costs one spawn,
      // under-matching would leave a branch without a gate cycle.
      if (input.tool === "bash" && /\bgit\b/.test(command) && /commit|\bci\b/.test(command)) {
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
        if (out.stderr.trim()) notes.push(out.stderr.trim());
      }

      if (notes.length) output.output = `${output.output ?? ""}\n\n[sharpen] ${notes.join("\n\n[sharpen] ")}`;
    },

    event: async ({ event }) => {
      if (event.type !== "session.idle") return;
      await runHook("sweep-skill-receipts.py", { hook_event_name: "Stop", host: HOST, cwd: directory }, directory);
    },
  };
};
