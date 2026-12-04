/**
 * Register a plugin's skills and slash commands with OpenCode.
 *
 * OpenCode discovers SKILL.md files from `skills.paths` in its config, and the
 * `config` plugin hook may add to that list. Skill names are flat, so no two
 * plugins may ship a skill of the same name (`scripts/check-marketplace.py`
 * fails on a duplicate). Each skill also gets a
 * `/<prefix>:<name>` command, the spelling Claude Code users type, that loads
 * the skill; a command the user defined under that name wins.
 *
 * This file is copied, byte for byte, into each plugin's `opencode/lib/`:
 * a plugin may not import from another plugin's directory, and
 * `scripts/tests/opencode/plugins.test.mjs` fails when the copies differ.
 *
 * Node stdlib only.
 */

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

/** Skills under `<root>/skills/`, as [name, description] pairs. */
export function skillsIn(root: string): [string, string][] {
  const dir = join(root, "skills");
  return readdirSync(dir)
    .filter((n) => existsSync(join(dir, n, "SKILL.md")))
    .sort()
    .map((n) => {
      const text = readFileSync(join(dir, n, "SKILL.md"), "utf8");
      const m = /^description:\s*"?(.*?)"?\s*$/m.exec(text);
      return [n, m ? m[1] : `${n} skill`];
    });
}

/** The part of OpenCode's config this file reads and writes. */
export interface SkillsConfig {
  skills?: { paths?: string[] };
  command?: Record<string, { description?: string; template: string }>;
}

/** Add `root`'s skills to `cfg.skills.paths`, and a `/<prefix>:<name>` command per skill. */
export function registerSkills(cfg: SkillsConfig, root: string, prefix: string): void {
  const skills = skillsIn(root);
  cfg.skills ??= {};
  cfg.skills.paths = [
    ...(cfg.skills.paths ?? []),
    ...skills.map(([n]) => join(root, "skills", n)),
  ];
  cfg.command ??= {};
  for (const [name, description] of skills) {
    cfg.command[`${prefix}:${name}`] ??= {
      description,
      template: `Load the "${name}" skill with the skill tool and follow it exactly. Arguments: $ARGUMENTS`,
    };
  }
}
