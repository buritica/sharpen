/**
 * sdlc-guardrails under OpenCode — the PreToolUse main-branch guard.
 *
 * The deny logic lives in `hooks/_block-main-commits.py` (opt-in per repo with
 * `/guard on`, bypassed per command with `SDLC_ALLOW_MAIN=1`, which the script
 * itself honors). This plugin runs it from `tool.execute.before` on bash and
 * throws on a deny, which skips the call and gives the model the reason.
 * There is no interactive override, as with sdlc's OpenCode gate: a
 * background agent has nobody to ask.
 *
 * Exports `GUARDRAILS_PLUGIN_ROOT` to the bash tool so the guard skill's
 * `_guardrails_config.py` calls resolve, and registers the `guard` skill and
 * `/sdlc-guardrails:guard`.
 *
 * Node stdlib only. Export nothing but the plugin.
 */

import type { Plugin } from "@opencode-ai/plugin";
import { PLUGIN_ROOT, runGuard } from "../extensions/lib/run-hook";
import { registerSkills } from "./lib/skills";

process.env.GUARDRAILS_PLUGIN_ROOT = PLUGIN_ROOT;

export const SharpenGuardrails: Plugin = async ({ directory }) => ({
  config: async (cfg) => registerSkills(cfg, PLUGIN_ROOT, "sdlc-guardrails"),
  "shell.env": async (_input, output) => {
    output.env.GUARDRAILS_PLUGIN_ROOT = PLUGIN_ROOT;
  },
  "tool.execute.before": async (input, output) => {
    if (input.tool !== "bash") return;
    const command = String(output.args?.command ?? "");
    // Only git commit/push can touch a protected branch; over-matching costs a spawn.
    if (!/\bgit\b/.test(command) || !/(commit|push)\b/.test(command)) return;
    const { exitCode, reason } = await runGuard(command, directory);
    if (exitCode !== 0) throw new Error(reason.trim() || "Protected-branch commit blocked.");
  },
});
