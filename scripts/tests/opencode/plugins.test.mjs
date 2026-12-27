// Smoke test for the OpenCode plugins (plugins/*/opencode/*.ts).
//
// OpenCode has no Claude hook events, so each plugin maps an OpenCode hook to
// the Claude hook payload the python scripts read on stdin, runs the script,
// and maps the exit code back (a throw from `tool.execute.before` is a
// denial). This calls each plugin the way OpenCode does, with a fake
// PluginInput, fires its hooks in throwaway git repos, and checks what comes
// back. The python hooks are the real ones. docs/opencode.md lists what was
// also confirmed against a live OpenCode.
//
// Node stdlib only. Runs with the pi tests (scripts/tests/test_ts_adapters.py
// has the command), sharing their extensionless-import loader.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, readFileSync, existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const PLUGINS = join(ROOT, "plugins");
const RECORD = join(PLUGINS, "sdlc", "scripts", "record-gate.py");
const RECEIPT = join(PLUGINS, "grumpy", "scripts", "receipt.py");
const MAIN = "main";

const temps = [];
function tmp(prefix) {
  const d = mkdtempSync(join(tmpdir(), prefix));
  temps.push(d);
  return d;
}

function git(repo, ...args) {
  return execFileSync("git", ["-C", repo, ...args], { encoding: "utf8" }).trim();
}

/** Run `fn` with no `python3` on PATH, so every hook spawn fails. */
async function withoutPython(fn) {
  const path = process.env.PATH;
  process.env.PATH = tmp("oc-nopy-");
  try {
    return await fn();
  } finally {
    process.env.PATH = path;
  }
}

/** Run `fn` with a fake `python3` first on PATH that reads stdin, then runs `body` (shell). */
async function withFakePython(body, fn) {
  const dir = tmp("oc-fakepy-");
  writeFileSync(join(dir, "python3"), `#!/bin/sh\ncat >/dev/null\n${body}\n`, { mode: 0o755 });
  const path = process.env.PATH;
  process.env.PATH = `${dir}:${path}`;
  try {
    return await fn();
  } finally {
    process.env.PATH = path;
  }
}

/** Run `fn` and return what it wrote through console.error. */
async function stderrOf(fn) {
  const lines = [];
  const orig = console.error;
  console.error = (...a) => lines.push(a.join(" "));
  try {
    await fn();
  } finally {
    console.error = orig;
  }
  return lines;
}

/** The gates recorded for `branch` in the test's store. */
function gatesOf(branch) {
  if (!existsSync(gatesPath)) return {};
  return JSON.parse(readFileSync(gatesPath, "utf8"))[branch]?.gates ?? {};
}

function makeRepo(branch) {
  const repo = tmp("oc-repo-");
  git(repo, "init", "-q", "-b", MAIN);
  git(repo, "config", "user.email", "t@t");
  git(repo, "config", "user.name", "t");
  git(repo, "commit", "-q", "--allow-empty", "-m", "init");
  if (branch) git(repo, "checkout", "-q", "-b", branch);
  return repo;
}

let mods;
let gatesPath;

/** The hooks a plugin returns for a session in `repo`. */
async function hooks(name, repo) {
  return mods[name]({ directory: repo, worktree: repo });
}

const call = (tool, callID = "c1") => ({ tool, sessionID: "s1", callID });
const bashArgs = (command) => ({ args: { command, description: "test" } });

before(async () => {
  // Hermetic env for the python hooks the plugins spawn (they inherit
  // process.env): no global git config, a private config dir and store.
  process.env.GIT_CONFIG_GLOBAL = "/dev/null";
  process.env.CLAUDE_CONFIG_DIR = tmp("oc-cfg-");
  gatesPath = join(tmp("oc-store-"), "gates.json");
  process.env.SDLC_GATES_PATH = gatesPath;
  delete process.env.CLAUDE_PLUGIN_ROOT;

  const load = async (rel) => import(pathToFileURL(join(PLUGINS, rel)).href);
  const sdlc = await load("sdlc/opencode/sdlc.ts");
  const grumpy = await load("grumpy/opencode/grumpy.ts");
  // OpenCode calls every exported function as a plugin: one export each.
  assert.deepEqual(Object.keys(sdlc), ["SharpenSdlc"]);
  assert.deepEqual(Object.keys(grumpy), ["SharpenGrumpy"]);
  mods = { sdlc: sdlc.SharpenSdlc, grumpy: grumpy.SharpenGrumpy };
});

after(() => {
  for (const d of temps) rmSync(d, { recursive: true, force: true });
});

// --- shared ------------------------------------------------------------------

test("the skills helper is the same file in every plugin", () => {
  const copies = ["sdlc", "grumpy"].map((p) =>
    readFileSync(join(PLUGINS, p, "opencode", "lib", "skills.ts"), "utf8"),
  );
  assert.equal(copies[1], copies[0], "grumpy's copy differs from sdlc's");
});

test("each plugin puts only its own root, and the host, into bash's env", async () => {
  const repo = makeRepo("feature/env");
  const env = {};
  for (const name of ["sdlc", "grumpy"]) {
    await (await hooks(name, repo))["shell.env"]({ cwd: repo }, { env });
  }
  assert.deepEqual(env, {
    SDLC_PLUGIN_ROOT: join(PLUGINS, "sdlc"),
    SHARPEN_HOST: "opencode",
    GRUMPY_PLUGIN_ROOT: join(PLUGINS, "grumpy"),
  });
  assert.equal(process.env.CLAUDE_PLUGIN_ROOT, undefined);
});

test("config adds skill paths and /plugin:skill commands, keeping the user's own", async () => {
  const repo = makeRepo("feature/cfg");
  const cfg = { command: { "sdlc:gate": { template: "mine" } } };
  for (const name of ["sdlc", "grumpy"]) await (await hooks(name, repo)).config(cfg);

  const names = cfg.skills.paths.map((p) => p.split("/").slice(-3).join("/"));
  assert.ok(names.includes("sdlc/skills/gate"));
  assert.ok(names.includes("grumpy/skills/review"));
  // Skill names are flat in OpenCode, so grumpy's whole-project pass is `survey`.
  assert.ok(names.includes("grumpy/skills/survey"));
  for (const p of cfg.skills.paths) assert.ok(existsSync(join(p, "SKILL.md")), p);

  assert.equal(cfg.command["sdlc:gate"].template, "mine");
  assert.match(cfg.command["grumpy:review"].template, /"review" skill/);
  assert.ok(cfg.command["grumpy:review"].description.length > 0);
  assert.ok(cfg.command["grumpy:survey"]);
  assert.equal(cfg.command["grumpy:audit"], undefined);
});

// --- sdlc --------------------------------------------------------------------

test("sdlc: plugin init writes the opencode capability manifest", async () => {
  const repo = makeRepo("feature/start");
  await hooks("sdlc", repo);
  const manifest = join(repo, ".sharpen", "data", "capabilities.opencode.json");
  assert.ok(existsSync(manifest), "session-start.py did not write the manifest");
  assert.equal(JSON.parse(readFileSync(manifest, "utf8"))["x-recording"], "automatic");
});

test("sdlc: tools other than bash and MCP PR tools are ignored", async () => {
  // An incomplete cycle, so a gated call would throw: `read` must not be gated.
  const repo = makeRepo("feature/a");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  const h = await hooks("sdlc", repo);
  await h["tool.execute.before"](call("read"), { args: { filePath: "x", command: "gh pr create" } });
});

test("sdlc: with sharpen.requireWorktree, edits and commits in the main checkout throw", async () => {
  const repo = makeRepo("feature/wt");
  const wt = join(tmp("oc-wt-"), "wt");
  git(repo, "worktree", "add", "-q", "-b", "feature/wt2", wt);
  const patchText = "*** Begin Patch\n*** Update File: a.py\n*** End Patch";
  const calls = (dir) => [
    ["edit", { args: { filePath: join(dir, "a.py") } }],
    ["write", { args: { filePath: join(dir, "a.py") } }],
    ["apply_patch", { args: { patchText } }],
    ["bash", bashArgs("git commit -m x")],
  ];
  const main = await hooks("sdlc", repo);
  const linked = await hooks("sdlc", wt);
  for (const [tool, out] of calls(repo)) await main["tool.execute.before"](call(tool), out);
  git(repo, "config", "sharpen.requireWorktree", "true");
  for (const [tool, out] of calls(repo)) {
    await assert.rejects(main["tool.execute.before"](call(tool), out), /git worktree add/, tool);
  }
  for (const [tool, out] of calls(wt)) await linked["tool.execute.before"](call(tool), out);
  // OpenCode's bash takes the directory as an argument instead of a `cd`.
  await main["tool.execute.before"](call("bash"), { args: { command: "git commit -m x", workdir: wt } });
});

test("sdlc: an edit the worktree guard couldn't check goes through, and says so", async () => {
  const h = await hooks("sdlc", makeRepo());
  const args = { filePath: "a.py" };
  const out = { title: "", output: "ok", metadata: {} };
  await withoutPython(() => h["tool.execute.before"](call("edit", "w9"), { args }));
  await h["tool.execute.after"]({ ...call("edit", "w9"), args }, out);
  assert.match(out.output, /^ok\n\n\[sharpen\] worktree-guard\.py could not run/);
});

test("sdlc: gh pr create with no gate cycle is allowed (opt-in)", async () => {
  const h = await hooks("sdlc", makeRepo("feature/b"));
  await h["tool.execute.before"](call("bash"), bashArgs("gh pr create --fill"));
});

test("sdlc: gh pr create with an incomplete cycle throws the gate's reason", async () => {
  const repo = makeRepo("feature/c");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  const h = await hooks("sdlc", repo);
  await assert.rejects(
    h["tool.execute.before"](call("bash"), bashArgs("gh pr create --fill")),
    /gates incomplete/i,
  );
});

test("sdlc: an MCP create_pull_request tool is gated too", async () => {
  const repo = makeRepo("feature/mcp");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  const h = await hooks("sdlc", repo);
  await assert.rejects(
    h["tool.execute.before"](call("github_create_pull_request"), {
      args: { owner: "o", repo: "r", title: "t", head: "feature/mcp", base: MAIN },
    }),
    /gates incomplete/i,
  );
});

test("sdlc: stamping a skill gate by hand is blocked", async () => {
  const h = await hooks("sdlc", makeRepo("feature/e"));
  await assert.rejects(
    h["tool.execute.before"](call("bash"), bashArgs(`python3 ${RECORD} --record grumpy-review`)),
    /skill-gated/i,
  );
});

test("sdlc: a commit arms a gate cycle and the notice reaches the tool output", async () => {
  const repo = makeRepo("feature/f");
  git(repo, "commit", "-q", "--allow-empty", "-m", "work");
  const h = await hooks("sdlc", repo);
  const out = { title: "", output: "done", metadata: { exit: 0 } };
  await h["tool.execute.after"]({ ...call("bash"), args: { command: "git commit -m work" } }, out);
  const store = JSON.parse(readFileSync(gatesPath, "utf8"));
  assert.ok(JSON.stringify(store).includes("feature/f"), "no cycle recorded for feature/f");
  assert.match(out.output, /^done\n\n\[sharpen\] .*auto-init/s);
});

test("sdlc: a failed commit arms nothing, and says so", async () => {
  const repo = makeRepo("feature/failed");
  const h = await hooks("sdlc", repo);
  const out = { title: "", output: "nothing to commit", metadata: { exit: 1 } };
  await h["tool.execute.after"]({ ...call("bash"), args: { command: "git commit -m x" } }, out);
  assert.match(out.output, /^nothing to commit\n\n\[sharpen\] .*no gate cycle was stamped/s);
  const store = existsSync(gatesPath) ? readFileSync(gatesPath, "utf8") : "";
  assert.ok(!store.includes("feature/failed"));
});

test("sdlc: auto-init output follows Claude Code's PostToolUse rules", async () => {
  const h = await hooks("sdlc", makeRepo("feature/postuse"));
  const run = async (body) => {
    const out = { title: "", output: "done", metadata: { exit: 0 } };
    await withFakePython(body, () =>
      h["tool.execute.after"]({ ...call("bash"), args: { command: "git commit -m x" } }, out),
    );
    return out.output;
  };
  // Exit 0 stderr is debug-log only on Claude Code: dropped here.
  assert.equal(await run("echo '[gate] auto-init: pre-push hook not installed' >&2; exit 0"), "done");
  // Exit 2 stderr is shown to the model, and so is a stdout systemMessage.
  assert.equal(await run("echo 'look at this' >&2; exit 2"), "done\n\n[sharpen] look at this");
  assert.equal(await run(`echo '{"systemMessage": "for the user"}'; exit 0`), "done\n\n[sharpen] for the user");
});

test("sdlc: plugin init and session.idle log when their script can't run", async () => {
  const repo = makeRepo("feature/quietfail");
  const lines = await stderrOf(() =>
    withFakePython("exit 1", async () => {
      const h = await hooks("sdlc", repo);
      await h.event({ event: { type: "session.idle", properties: { sessionID: "s1" } } });
    }),
  );
  assert.equal(lines.length, 2);
  assert.match(lines[0], /^\[sharpen\] session-start\.py could not run \(.+\), so the capability manifest was not written\.$/);
  assert.match(lines[1], /^\[sharpen\] sweep-skill-receipts\.py could not run \(.+\), so gates may not have been recorded from receipts \(check the gate status\)\.$/);
});

test("sdlc: non-commit bash output is left alone", async () => {
  const h = await hooks("sdlc", makeRepo("feature/g"));
  const out = { title: "", output: "x", metadata: { exit: 0 } };
  await h["tool.execute.after"]({ ...call("bash"), args: { command: "ls -la" } }, out);
  assert.equal(out.output, "x");
});

test("sdlc: session.idle runs the receipt sweep; other events don't", async () => {
  const branch = "feature/sweep";
  const repo = makeRepo(branch);
  execFileSync("python3", [RECORD, "--init", "small-medium"], { cwd: repo, env: process.env });
  // A simplify receipt on HEAD, the way a finished pass leaves one.
  const dir = join(repo, ".sharpen", "grumpy", ...branch.split("/"));
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(repo, ".sharpen", "grumpy", ".gitignore"), "*\n");
  writeFileSync(join(dir, "simplify.md"), "# Simplify\n");
  execFileSync("python3", [RECEIPT, "simplify", "--worktree", repo], { env: process.env });

  const h = await hooks("sdlc", repo);
  await h.event({ event: { type: "message.updated", properties: {} } });
  assert.equal(gatesOf(branch).simplify, undefined, "a non-idle event ran the sweep");
  await h.event({ event: { type: "session.idle", properties: { sessionID: "s1" } } });
  assert.ok(gatesOf(branch).simplify, "session.idle did not record the receipt's gate");
});

test("sdlc: a gate script that can't run lets bash through, and says so", async () => {
  const repo = makeRepo("feature/nopy");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  const h = await hooks("sdlc", repo);
  const out = { title: "", output: "ok", metadata: { exit: 0 } };
  await withoutPython(async () => {
    await h["tool.execute.before"](call("bash", "c9"), bashArgs("gh pr create --fill"));
    await h["tool.execute.after"]({ ...call("bash", "c9"), args: { command: "gh pr create --fill" } }, out);
  });
  assert.match(out.output, /^ok\n\n\[sharpen\] enforce-sdlc-gates\.py could not run \(.+\), so this call was not checked\.$/);
});

test("sdlc: a record-gate call neither gate script could check says so twice", async () => {
  const h = await hooks("sdlc", makeRepo("feature/nopy2"));
  const command = `python3 ${RECORD} --record grumpy-review`;
  const out = { title: "", output: "ok", metadata: { exit: 0 } };
  await withoutPython(async () => {
    await h["tool.execute.before"](call("bash", "c10"), bashArgs(command));
  });
  await h["tool.execute.after"]({ ...call("bash", "c10"), args: { command } }, out);
  assert.match(out.output, /enforce-sdlc-gates\.py could not run .*\n\n\[sharpen\] block-direct-gate-record\.py could not run/s);
});
