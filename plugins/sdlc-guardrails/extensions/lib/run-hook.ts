/**
 * Run one of this plugin's hook scripts the way Claude Code would, for the
 * pi extensions and the OpenCode plugins.
 *
 * Neither pi nor OpenCode has Claude Code's hook events. All gate logic stays
 * in the stdlib python scripts; an adapter only turns a host event into the
 * Claude hook payload the script reads on stdin, runs it here, and turns the
 * result back into a host decision.
 *
 * One contract, the same on every host (docs/hosts.md, "When a hook can't
 * run"):
 *   - exit 2 is a denial, and nothing else is;
 *   - exit 0 allows;
 *   - anything else (python3 missing, the script or cwd missing, a crash, a
 *     timeout)
 *     allows the call with a notice that it was not checked, as Claude Code
 *     does for a hook that errors or times out. Blocking there would stop
 *     every shell call in the session, since the gate runs on all of them.
 *
 * Timeouts are the ones `hooks/hooks.json` gives Claude Code, read from that
 * file, so a hook gets the same time on every host.
 *
 * This file is copied into every plugin that runs hook scripts (sdlc,
 * sdlc-guardrails): a plugin can't import another's directory.
 * scripts/tests/pi/extensions.test.mjs fails when the copies differ.
 *
 * Node stdlib only — the repo's "pure stdlib" constraint, in TS.
 */

import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { basename, dirname, join } from "node:path";

/** `plugins/<name>` — the plugin root, from this file at extensions/lib/. */
export const PLUGIN_ROOT = dirname(dirname(dirname(fileURLToPath(import.meta.url))));

/** Where a plugin keeps its hook scripts: sdlc in scripts/, guardrails in hooks/. */
const SCRIPT_DIRS = ["scripts", "hooks"];

/** Used when hooks.json names no timeout for a script (Claude Code's own default is longer). */
export const DEFAULT_TIMEOUT_S = 10;

/** How long to keep reading output after the script exits, if a child it left holds the pipes. */
const EXIT_GRACE_MS = 250;

export interface HookResult {
  stdout: string;
  stderr: string;
  /** Exit 2, the scripts' deny contract. Only this blocks a call. */
  denied: boolean;
  /**
   * Set when the script gave no verdict: it could not start, was missing,
   * exited with something other than 0 or 2, or timed out. The call goes
   * ahead; the adapter shows this, via `notChecked`.
   */
  failure?: string;
  /**
   * The `systemMessage` from a Claude hook `warn` envelope on stdout — an
   * allow-time caveat meant for the user. Undefined when stdout is not one.
   */
  systemMessage?: string;
}

let timeouts: Map<string, number> | undefined;

/** The parts of `hooks/hooks.json` the timeouts come from. */
interface HooksJson {
  hooks?: Record<string, { hooks?: { command?: string; timeout?: number }[] }[]>;
}

/**
 * The timeout, in seconds, hooks.json gives `script` (a bare filename). The
 * longest one wins when a script appears under several events.
 */
export function timeoutFor(script: string): number {
  if (!timeouts) {
    timeouts = new Map();
    try {
      const cfg: HooksJson = JSON.parse(readFileSync(join(PLUGIN_ROOT, "hooks", "hooks.json"), "utf8"));
      for (const groups of Object.values(cfg.hooks ?? {})) {
        for (const group of groups ?? []) {
          for (const hook of group.hooks ?? []) {
            const name = /([\w-]+\.py)/.exec(String(hook.command ?? ""))?.[1];
            if (name && typeof hook.timeout === "number") {
              timeouts.set(name, Math.max(timeouts.get(name) ?? 0, hook.timeout));
            }
          }
        }
      }
    } catch {
      /* no readable hooks.json: every script gets the default */
    }
  }
  return timeouts.get(script) ?? DEFAULT_TIMEOUT_S;
}

/**
 * Text for a hook that could not run, for the user or the model to read.
 * `outcome` says what went unchecked or undone.
 */
export function notChecked(script: string, r: HookResult, outcome = "this call was not checked"): string {
  return `${script} could not run (${r.failure}), so ${outcome}.`;
}

/**
 * A pi tool_result patch: the result's `content` with `[sharpen]` notes
 * appended, for the model to read. pi drops `structuredContent` from a patch
 * that replaces `content` without it, so the result's own is carried through
 * (an MCP PR tool's URL and number live there).
 */
export function withNotes(
  result: { content?: readonly object[]; structuredContent?: unknown },
  notes: string[],
) {
  const text = notes.map((n) => `[sharpen] ${n}`).join("\n\n");
  const content = [...(result.content ?? []), { type: "text", text }];
  return result.structuredContent === undefined
    ? { content }
    : { content, structuredContent: result.structuredContent };
}

/**
 * The reason a denying script gave: the `reason` of a JSON deny envelope on
 * stderr when that is all stderr holds, else stderr as written.
 */
export function denyReason(r: HookResult): string {
  const text = r.stderr.trim();
  try {
    const parsed = JSON.parse(text);
    if (parsed && typeof parsed.reason === "string") return parsed.reason;
  } catch {
    /* plain text */
  }
  return text;
}

function parseSystemMessage(stdout: string): string | undefined {
  try {
    const parsed = JSON.parse(stdout);
    if (parsed && typeof parsed.systemMessage === "string") return parsed.systemMessage;
  } catch {
    /* stdout is not the warn envelope */
  }
  return undefined;
}

/**
 * Run one hook script, feeding it the Claude hook payload on stdin.
 *
 * @param script a bare filename in this plugin's scripts/ or hooks/ (never a path)
 * @param payload the Claude hook JSON payload (tool_name, tool_input, cwd, ...)
 * @param cwd session working directory for the child
 * @param timeoutMs overrides the hooks.json timeout (tests use it)
 */
export function runHook(
  script: string,
  payload: Record<string, unknown>,
  cwd: string,
  timeoutMs?: number,
): Promise<HookResult> {
  const path = SCRIPT_DIRS.map((d) => join(PLUGIN_ROOT, d, basename(script))).find((p) =>
    existsSync(p),
  );
  // `python3 missing.py` exits 2, which would read as a denial: catch it here.
  if (!path) {
    return Promise.resolve({
      stdout: "",
      stderr: "",
      denied: false,
      failure: "script not found",
    });
  }
  // A missing cwd fails the spawn with the same ENOENT as a missing python3,
  // which would send whoever reads the notice looking for the wrong thing.
  if (!existsSync(cwd)) {
    return Promise.resolve({
      stdout: "",
      stderr: "",
      denied: false,
      failure: `working directory not found: ${cwd}`,
    });
  }
  const limitMs = timeoutMs ?? timeoutFor(basename(script)) * 1000;

  return new Promise((resolve) => {
    let stdout = "";
    let stderr = "";
    let settled = false;
    let grace: ReturnType<typeof setTimeout> | undefined;
    const finish = (r: Omit<HookResult, "stdout" | "stderr">) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      clearTimeout(grace);
      resolve({ stdout, stderr, ...r });
    };

    // Its own process group (not on Windows, where `detached` opens a console),
    // so a timeout can kill the script's children (git, say) along with it.
    const child = spawn("python3", [path], {
      cwd,
      env: process.env,
      detached: process.platform !== "win32",
    });
    // Let go of whatever is left: a child that still holds the pipes must
    // not keep a headless host (pi -p, an OpenCode sandbox) from exiting.
    const release = () => {
      child.stdin.destroy();
      child.stdout.destroy();
      child.stderr.destroy();
      child.unref();
    };
    // The timer covers only the script itself: once it exits, `exit` below
    // clears it, and the verdict is the exit code.
    const timer = setTimeout(() => {
      try {
        process.kill(-(child.pid as number), "SIGKILL");
      } catch {
        child.kill("SIGKILL");
      }
      release();
      finish({ denied: false, failure: `timed out after ${limitMs / 1000}s` });
    }, limitMs);

    child.stdout.on("data", (d: Buffer) => (stdout += d.toString()));
    child.stderr.on("data", (d: Buffer) => (stderr += d.toString()));
    child.on("error", (err) => finish({ denied: false, failure: String(err) }));
    // Settle on `exit`, not `close`: `close` waits for every holder of the
    // pipes, and a child the script started and left running (a git that
    // daemonizes) would hold them past the timeout and turn an exit-2 deny
    // into a "timed out" allow. Output is read until `close` or a short grace
    // after the exit, whichever comes first.
    child.on("exit", (code, signal) => {
      clearTimeout(timer);
      const done = () => {
        release();
        if (code === 0 || code === 2) {
          finish({ denied: code === 2, systemMessage: parseSystemMessage(stdout) });
          return;
        }
        const why = code === null ? `killed by ${signal}` : `exit ${code}`;
        const tail = stderr.trim().split("\n").at(-1);
        finish({ denied: false, failure: tail ? `${why}: ${tail}` : why });
      };
      child.once("close", done);
      grace = setTimeout(done, EXIT_GRACE_MS);
    });
    child.stdin.on("error", () => {
      /* the child may close stdin early */
    });
    child.stdin.write(JSON.stringify(payload));
    child.stdin.end();
  });
}
