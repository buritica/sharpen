/**
 * grumpy under OpenCode — skills, `/grumpy:<pass>` commands and
 * `GRUMPY_PLUGIN_ROOT`, nothing else.
 *
 * grumpy has no hooks to port. Its passes need files of their own
 * (`scripts/receipt.py`, `scripts/diff_base.py`, `models.yaml`) and find them
 * through `${GRUMPY_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}`, so this plugin puts
 * its own root into the bash tool's environment. It never sets the shared
 * `CLAUDE_PLUGIN_ROOT`: OpenCode runs every plugin in one process, so one
 * shared value would be wrong for all but one plugin (see docs/hosts.md).
 *
 * `audit` is left out, as on pi: its name collides with sdlc's `audit`, and
 * OpenCode's skill names are flat.
 *
 * Node stdlib only. Export nothing but the plugin.
 */

import type { Plugin } from "@opencode-ai/plugin";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { registerSkills } from "./lib/skills";

/** `plugins/grumpy`, from this file at opencode/. */
const ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
process.env.GRUMPY_PLUGIN_ROOT = ROOT;

export const SharpenGrumpy: Plugin = async () => ({
  config: async (cfg) => registerSkills(cfg, ROOT, "grumpy", ["audit"]),
  "shell.env": async (_input, output) => {
    output.env.GRUMPY_PLUGIN_ROOT = ROOT;
  },
});
