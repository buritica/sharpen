/**
 * sdlc-guardrails under OpenCode — the PreToolUse main-branch guard.
 *
 * The deny logic lives in `hooks/_block-main-commits.py` (opt-in per repo with
 * `/guard on`, bypassed per command with `SDLC_ALLOW_MAIN=1`, which the script
 * itself honors). This plugin runs it from `tool.execute.before` on bash and
 * throws on a deny (exit 2), which skips the call and gives the model the
 * reason. There is no interactive override, as with sdlc's OpenCode gate: a
 * background agent has nobody to ask. A guard that can't give a verdict (no
 * `python3`, a crash, a timeout) doesn't block, on any host:
 * `tool.execute.after` appends a notice that the command was not checked.
 *
 * Exports `GUARDRAILS_PLUGIN_ROOT` to the bash tool so the guard skill's
 * `_guardrails_config.py` calls resolve, and registers the `guard` skill and
 * `/sdlc-guardrails:guard`.
 *
 * Node stdlib only. Export nothing but the plugin.
 */

import type { Plugin } from "@opencode-ai/plugin";
import { PLUGIN_ROOT, denyReason, notChecked, runHook } from "../extensions/lib/run-hook";
import { registerSkills } from "./lib/skills";

process.env.GUARDRAILS_PLUGIN_ROOT = PLUGIN_ROOT;

const GUARD = "_block-main-commits.py";
const guardPayload = (command: string, cwd: string) => ({
  hook_event_name: "PreToolUse",
  tool_name: "Bash",
  tool_input: { command },
  cwd,
});

export const SharpenGuardrails: Plugin = async ({ directory }) => {
  // Calls the guard could not check, keyed by callID, with why.
  // ponytail: an entry leaks when a later plugin denies the call, so `after` never runs; bound the map if one session's denied calls reach the thousands
  const unchecked = new Map<string, string>();
  return {
    config: async (cfg) => registerSkills(cfg, PLUGIN_ROOT, "sdlc-guardrails"),
    "shell.env": async (_input, output) => {
      output.env.GUARDRAILS_PLUGIN_ROOT = PLUGIN_ROOT;
    },
    "tool.execute.before": async (input, output) => {
      if (input.tool !== "bash") return;
      const command = String(output.args?.command ?? "");
      // Only git commit/push can touch a protected branch; over-matching costs a spawn.
      if (!/\bgit\b/.test(command) || !/(commit|push)\b/.test(command)) return;
      const r = await runHook(GUARD, guardPayload(command, directory), directory);
      if (r.denied) throw new Error(denyReason(r) || "Protected-branch commit blocked.");
      if (r.failure) unchecked.set(input.callID, notChecked(GUARD, r));
    },
    "tool.execute.after": async (input, output) => {
      const note = unchecked.get(input.callID);
      if (!note) return;
      unchecked.delete(input.callID);
      output.output = `${output.output ?? ""}\n\n[sharpen] ${note}`;
    },
  };
};
