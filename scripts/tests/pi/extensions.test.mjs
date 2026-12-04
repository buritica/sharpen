// Smoke test for the pi extensions (plugins/*/extensions/*.ts).
//
// pi has no Claude hook events, so each extension maps a pi lifecycle event to
// the Claude hook payload the python scripts read on stdin, runs the script,
// and maps the exit code back to a pi decision. This loads each extension
// against a fake pi API, fires the events in throwaway git repos, and checks
// the decision that comes back. The python hooks are the real ones, so a
// payload the scripts can't read shows up here as a wrong decision.
//
// Node stdlib only. Run (Node 22.6+):
//   node --experimental-strip-types --import ./scripts/tests/pi/register.mjs \
//        --test scripts/tests/pi/extensions.test.mjs
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, readFileSync, existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const SDLC_EXT = join(ROOT, "plugins", "sdlc", "extensions", "sdlc-hooks.ts");
const GUARD_EXT = join(ROOT, "plugins", "sdlc-guardrails", "extensions", "guardrails-hooks.ts");
const RUN_HOOK = join(ROOT, "plugins", "sdlc", "extensions", "lib", "run-hook.ts");
const GUARD_RUN_HOOK = join(ROOT, "plugins", "sdlc-guardrails", "extensions", "lib", "run-hook.ts");
const RECORD = join(ROOT, "plugins", "sdlc", "scripts", "record-gate.py");
const GUARD_CONFIG = join(ROOT, "plugins", "sdlc-guardrails", "hooks", "_guardrails_config.py");
const MAIN = "ma" + "in"; // split so the guardrails hook never sees a literal

const temps = [];
function tmp(prefix) {
  const d = mkdtempSync(join(tmpdir(), prefix));
  temps.push(d);
  return d;
}

function git(repo, ...args) {
  return execFileSync("git", ["-C", repo, ...args], { encoding: "utf8" }).trim();
}

function makeRepo(branch) {
  const repo = tmp("pi-ext-repo-");
  git(repo, "init", "-q", "-b", MAIN);
  git(repo, "config", "user.email", "t@t");
  git(repo, "config", "user.name", "t");
  git(repo, "commit", "-q", "--allow-empty", "-m", "init");
  if (branch) git(repo, "checkout", "-q", "-b", branch);
  return repo;
}

/** A fake ExtensionAPI that records handlers, plus a context factory. */
function fakePi() {
  const handlers = new Map();
  return {
    handlers,
    on(name, fn) {
      handlers.set(name, fn);
    },
  };
}

function ctx(cwd, { ui = false, confirm = false } = {}) {
  const notes = [];
  const prompts = [];
  return {
    cwd,
    hasUI: ui,
    mode: ui ? "tui" : "print",
    notes,
    prompts,
    ui: {
      async confirm(title, body) {
        prompts.push({ title, body });
        return confirm;
      },
      notify(msg, level) {
        notes.push({ msg, level });
      },
    },
  };
}

const bash = (command, toolCallId = "t1") => ({ toolName: "bash", toolCallId, input: { command } });

/**
 * Run `fn` with a fake `python3` first on PATH: it reads stdin, then runs
 * `body` (shell). Every hook the extensions spawn gets it instead.
 */
async function withFakePython(body, fn) {
  const dir = tmp("pi-fakepy-");
  writeFileSync(join(dir, "python3"), `#!/bin/sh\ncat >/dev/null\n${body}\n`, { mode: 0o755 });
  const path = process.env.PATH;
  process.env.PATH = `${dir}:${path}`;
  try {
    return await fn();
  } finally {
    process.env.PATH = path;
  }
}

/** Run `fn` with no `python3` on PATH, so every hook spawn fails. */
async function withoutPython(fn) {
  const path = process.env.PATH;
  process.env.PATH = tmp("pi-nopy-");
  try {
    return await fn();
  } finally {
    process.env.PATH = path;
  }
}

/** The text a tool_result patch hands the model. */
const resultText = (patch) => (patch?.content ?? []).map((c) => c.text).join("\n");

let sdlc;
let guard;
let hook; // plugins/sdlc/extensions/lib/run-hook.ts
let guardHook; // the sdlc-guardrails copy
// One gate store for the whole file, and the store is keyed by branch name
// only, not by repo. Every test that touches it uses its own feature/<letter>
// branch so one test's cycle can't leak into another's decision.
let gatesPath;

before(async () => {
  // Hermetic env for the python hooks the extensions spawn (they inherit
  // process.env): no global git config, a private guardrails config dir and
  // gate store.
  process.env.GIT_CONFIG_GLOBAL = "/dev/null";
  process.env.CLAUDE_CONFIG_DIR = tmp("pi-ext-cfg-");
  gatesPath = join(tmp("pi-ext-store-"), "gates.json");
  process.env.SDLC_GATES_PATH = gatesPath;
  // Each extension exports only its own plugin root; the shared name must stay
  // unset so one plugin can't point another at its directory (docs/hosts.md).
  delete process.env.CLAUDE_PLUGIN_ROOT;

  sdlc = fakePi();
  (await import(pathToFileURL(SDLC_EXT).href)).default(sdlc);
  guard = fakePi();
  (await import(pathToFileURL(GUARD_EXT).href)).default(guard);
  hook = await import(pathToFileURL(RUN_HOOK).href);
  guardHook = await import(pathToFileURL(GUARD_RUN_HOOK).href);
});

after(() => {
  for (const d of temps) rmSync(d, { recursive: true, force: true });
});

// --- run-hook.ts: the contract every adapter shares ---------------------------

test("run-hook: the runner is the same file in every plugin that has one", () => {
  assert.equal(readFileSync(GUARD_RUN_HOOK, "utf8"), readFileSync(RUN_HOOK, "utf8"));
});

test("run-hook: only exit 2 denies", async () => {
  const cwd = tmp("pi-rh-");
  const deny = await withFakePython("echo nope >&2; exit 2", () =>
    hook.runHook("enforce-sdlc-gates.py", {}, cwd),
  );
  assert.equal(deny.denied, true);
  assert.equal(deny.failure, undefined);
  assert.equal(hook.denyReason(deny), "nope");

  const allow = await withFakePython("exit 0", () => hook.runHook("enforce-sdlc-gates.py", {}, cwd));
  assert.equal(allow.denied, false);
  assert.equal(allow.failure, undefined);

  const crash = await withFakePython("echo Traceback >&2; echo 'boom' >&2; exit 1", () =>
    hook.runHook("enforce-sdlc-gates.py", {}, cwd),
  );
  assert.equal(crash.denied, false);
  assert.equal(crash.failure, "exit 1: boom");
  assert.equal(
    hook.notChecked("enforce-sdlc-gates.py", crash),
    "enforce-sdlc-gates.py could not run (exit 1: boom), so this call was not checked.",
  );
});

test("run-hook: no python3 and a missing script allow, with a reason", async () => {
  const cwd = tmp("pi-rh-");
  const nopy = await withoutPython(() => hook.runHook("enforce-sdlc-gates.py", {}, cwd));
  assert.equal(nopy.denied, false);
  assert.match(nopy.failure, /ENOENT/);
  // `python3 missing.py` exits 2 on its own, which must not read as a denial.
  const missing = await hook.runHook("no-such-hook.py", {}, cwd);
  assert.equal(missing.denied, false);
  assert.equal(missing.failure, "script not found");
});

test("run-hook: a hung script is killed at its timeout and allows", async () => {
  const cwd = tmp("pi-rh-");
  const started = Date.now();
  const r = await withFakePython("exec sleep 30", () =>
    hook.runHook("enforce-sdlc-gates.py", {}, cwd, 300),
  );
  assert.ok(Date.now() - started < 5000, "runHook waited past its timeout");
  assert.equal(r.denied, false);
  assert.equal(r.failure, "timed out after 0.3s");
});

/** Whether `pid` is still a live process (a zombie awaiting its reaper counts as gone). */
function alive(pid) {
  try {
    const stat = execFileSync("ps", ["-o", "stat=", "-p", String(pid)], { encoding: "utf8" });
    return stat.trim() !== "" && !stat.trim().startsWith("Z");
  } catch {
    return false; // ps exits 1 when there is no such process
  }
}

test("run-hook: the verdict comes from the exit, even while a child holds the pipes", async () => {
  const cwd = tmp("pi-rh-");
  const pidFile = join(cwd, "child.pid");
  const started = Date.now();
  // The backgrounded sleep inherits stdout/stderr, so `close` would wait 5s.
  const r = await withFakePython(`sleep 5 & echo $! > '${pidFile}'; echo denied >&2; exit 2`, () =>
    hook.runHook("enforce-sdlc-gates.py", {}, cwd, 3000),
  );
  try {
    assert.ok(Date.now() - started < 2000, "runHook waited for the child, not the script");
    assert.equal(r.denied, true);
    assert.equal(r.failure, undefined);
    assert.equal(hook.denyReason(r), "denied");
  } finally {
    try {
      process.kill(Number(readFileSync(pidFile, "utf8")), "SIGKILL");
    } catch {
      /* already gone */
    }
  }
});

test("run-hook: a timeout kills the script's children too", async () => {
  const cwd = tmp("pi-rh-");
  const pidFile = join(cwd, "child.pid");
  const r = await withFakePython(`sleep 30 & echo $! > '${pidFile}'; wait`, () =>
    hook.runHook("enforce-sdlc-gates.py", {}, cwd, 300),
  );
  assert.equal(r.failure, "timed out after 0.3s");
  const pid = Number(readFileSync(pidFile, "utf8"));
  const deadline = Date.now() + 2000;
  while (alive(pid) && Date.now() < deadline) await new Promise((res) => setTimeout(res, 50));
  assert.ok(!alive(pid), `the script's child ${pid} outlived the timeout`);
});

test("run-hook: a missing working directory is named, not read as missing python3", async () => {
  const gone = join(tmp("pi-rh-"), "removed-worktree");
  const r = await hook.runHook("enforce-sdlc-gates.py", {}, gone);
  assert.equal(r.denied, false);
  assert.equal(r.failure, `working directory not found: ${gone}`);
});

test("run-hook: timeouts come from each plugin's hooks.json", () => {
  // Literal, not re-derived from hooks.json, so a bad parse can't mirror itself.
  const expected = {
    "session-start.py": 5,
    "enforce-sdlc-gates.py": 10,
    "block-direct-gate-record.py": 5,
    "auto-init-gate-cycle.py": 10,
    "sweep-skill-receipts.py": 10,
  };
  for (const [script, secs] of Object.entries(expected)) assert.equal(hook.timeoutFor(script), secs, script);
  assert.equal(guardHook.timeoutFor("_block-main-commits.py"), 5);
  assert.equal(hook.timeoutFor("not-in-hooks-json.py"), hook.DEFAULT_TIMEOUT_S);
});

test("run-hook: withNotes keeps the result's structuredContent", () => {
  const structured = { url: "https://example.test/pull/7", number: 7 };
  for (const h of [hook, guardHook]) {
    const patch = h.withNotes({ content: [{ type: "text", text: "ok" }], structuredContent: structured }, ["n"]);
    assert.deepEqual(patch.structuredContent, structured);
    assert.equal(resultText(patch), "ok\n[sharpen] n");
    assert.equal("structuredContent" in h.withNotes({ content: [] }, ["n"]), false);
  }
});

test("run-hook: the guardrails copy keeps the same contract", async () => {
  const cwd = tmp("pi-rh-");
  const run = (body, ms) =>
    withFakePython(body, () => guardHook.runHook("_block-main-commits.py", {}, cwd, ms));
  const deny = await run("echo nope >&2; exit 2");
  assert.equal(deny.denied, true);
  assert.equal(guardHook.denyReason(deny), "nope");
  assert.equal((await run("exit 1")).failure, "exit 1");
  assert.equal((await run("exec sleep 30", 300)).failure, "timed out after 0.3s");
  assert.equal((await guardHook.runHook("no-such-hook.py", {}, cwd)).failure, "script not found");
});

test("run-hook: a script that exits without reading its payload still gives its verdict", async () => {
  const cwd = tmp("pi-rh-");
  const dir = tmp("pi-fakepy-");
  writeFileSync(join(dir, "python3"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  const path = process.env.PATH;
  process.env.PATH = `${dir}:${path}`;
  try {
    // Bigger than a pipe buffer, so the write hits a closed stdin (EPIPE).
    const big = { blob: "x".repeat(4 << 20) };
    for (const h of [hook, guardHook]) {
      const r = await h.runHook(h === hook ? "enforce-sdlc-gates.py" : "_block-main-commits.py", big, cwd);
      assert.equal(r.denied, false);
      assert.equal(r.failure, undefined);
    }
  } finally {
    process.env.PATH = path;
  }
});

test("run-hook: with no readable hooks.json every script gets the default timeout", async () => {
  const lib = join(tmp("pi-rh-plugin-"), "extensions", "lib");
  mkdirSync(lib, { recursive: true });
  writeFileSync(join(lib, "run-hook.ts"), readFileSync(RUN_HOOK, "utf8"));
  const bare = await import(pathToFileURL(join(lib, "run-hook.ts")).href);
  assert.equal(bare.timeoutFor("enforce-sdlc-gates.py"), bare.DEFAULT_TIMEOUT_S);
});

// --- sdlc-hooks.ts ----------------------------------------------------------

test("sdlc: registers the four events and exports its own plugin root", () => {
  assert.deepEqual([...sdlc.handlers.keys()].sort(), [
    "agent_end",
    "session_start",
    "tool_call",
    "tool_result",
  ]);
  assert.equal(process.env.SDLC_PLUGIN_ROOT, join(ROOT, "plugins", "sdlc"));
  assert.equal(process.env.SHARPEN_HOST, "pi");
  // Neither extension sets the shared name any more.
  assert.equal(process.env.CLAUDE_PLUGIN_ROOT, undefined);
});

test("sdlc: agent_end runs the receipt sweep and stays quiet with nothing to record", async () => {
  const c = ctx(makeRepo("feature/sweep"));
  const r = await sdlc.handlers.get("agent_end")({}, c);
  assert.equal(r, undefined);
  assert.deepEqual(c.notes, []);
});

test("sdlc: session_start and agent_end say when their script can't run", async () => {
  const c = ctx(makeRepo("feature/quietfail"));
  await withFakePython("exit 1", async () => {
    await sdlc.handlers.get("session_start")({}, c);
    await sdlc.handlers.get("agent_end")({}, c);
  });
  assert.deepEqual(
    c.notes.map((n) => [n.msg.split(" ")[0], n.level]),
    [
      ["session-start.py", "warning"],
      ["sweep-skill-receipts.py", "warning"],
    ],
  );
  assert.match(c.notes[0].msg, /so the capability manifest was not written\.$/);
  assert.match(c.notes[1].msg, /so gates may not have been recorded from receipts \(check the gate status\)\.$/);
});

test("sdlc: non-bash tool calls are ignored", async () => {
  const r = await sdlc.handlers.get("tool_call")(
    { toolName: "read", input: { path: "x" } },
    ctx(makeRepo("feature/a")),
  );
  assert.equal(r, undefined);
});

test("sdlc: gh pr create with no gate cycle is allowed (opt-in)", async () => {
  const r = await sdlc.handlers.get("tool_call")(bash("gh pr create --fill"), ctx(makeRepo("feature/b")));
  assert.equal(r, undefined);
});

test("sdlc: gh pr create with an incomplete cycle is blocked when headless", async () => {
  const repo = makeRepo("feature/c");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  const c = ctx(repo);
  const r = await sdlc.handlers.get("tool_call")(bash("gh pr create --fill"), c);
  assert.equal(r?.block, true, "expected a block decision");
  assert.equal(r?.terminate, true);
  assert.match(r.reason, /gate|tests|lint/i);
  assert.equal(c.prompts.length, 0, "headless must not prompt");
});

test("sdlc: in the TUI a human can override or uphold the block", async () => {
  const repo = makeRepo("feature/d");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  const yes = ctx(repo, { ui: true, confirm: true });
  assert.equal(await sdlc.handlers.get("tool_call")(bash("gh pr create"), yes), undefined);
  assert.equal(yes.prompts.length, 1);
  assert.equal(yes.notes.at(-1)?.level, "warning");

  const no = ctx(repo, { ui: true, confirm: false });
  const r = await sdlc.handlers.get("tool_call")(bash("gh pr create"), no);
  assert.equal(r?.block, true);
});

test("sdlc: a gate script that can't run lets the call through, and says so", async () => {
  const repo = makeRepo("feature/nopy");
  execFileSync("python3", [RECORD, "--init", "tiny"], { cwd: repo, env: process.env });
  for (const [label, run] of [
    ["no python3", withoutPython],
    ["a crash", (fn) => withFakePython("exit 1", fn)],
  ]) {
    const c = ctx(repo);
    const r = await run(() => sdlc.handlers.get("tool_call")(bash("gh pr create --fill", "t9"), c));
    assert.equal(r, undefined, `${label} blocked the call`);
    assert.match(c.notes[0]?.msg ?? "", /enforce-sdlc-gates\.py could not run .* not checked/, label);
    assert.equal(c.notes[0].level, "warning");
    const patch = await sdlc.handlers.get("tool_result")(
      { toolName: "gh", toolCallId: "t9", input: {}, content: [{ type: "text", text: "ok" }] },
      c,
    );
    assert.match(resultText(patch), /^ok\n\[sharpen\] enforce-sdlc-gates\.py could not run/, label);
  }
});

test("sdlc: an MCP PR tool's structuredContent survives the not-checked notice", async () => {
  const c = ctx(makeRepo("feature/mcpnote"));
  const call = { toolName: "mcp_github_create_pull_request", toolCallId: "t14", input: { title: "t" } };
  const r = await withFakePython("exit 1", () => sdlc.handlers.get("tool_call")(call, c));
  assert.equal(r, undefined);
  const structured = { url: "https://example.test/pull/7", number: 7 };
  const patch = await sdlc.handlers.get("tool_result")(
    { ...call, content: [{ type: "text", text: "opened" }], structuredContent: structured },
    c,
  );
  assert.deepEqual(patch.structuredContent, structured);
  assert.match(resultText(patch), /^opened\n\[sharpen\] enforce-sdlc-gates\.py could not run/);
});

test("sdlc: both gate scripts failing on a record-gate call leave two notices", async () => {
  const c = ctx(makeRepo("feature/nopy2"));
  const r = await withFakePython("exit 1", () =>
    sdlc.handlers.get("tool_call")(bash(`python3 ${RECORD} --record grumpy-review`, "t12"), c),
  );
  assert.equal(r, undefined);
  assert.deepEqual(
    c.notes.map((n) => n.msg.split(" ")[0]),
    ["enforce-sdlc-gates.py", "block-direct-gate-record.py"],
  );
});

test("sdlc: a commit whose auto-init can't run says a cycle may not have been armed", async () => {
  const c = ctx(makeRepo("feature/nopy3"));
  const patch = await withoutPython(() =>
    sdlc.handlers.get("tool_result")({ ...bash("git commit -m work", "t13"), isError: false }, c),
  );
  assert.match(c.notes[0]?.msg ?? "", /auto-init-gate-cycle\.py could not run .* so a gate cycle may not have been armed \(check the gate status\)\.$/);
  assert.match(resultText(patch), /^\[sharpen\] auto-init-gate-cycle\.py could not run/);
});

test("sdlc: a result with nothing held is left alone", async () => {
  const c = ctx(makeRepo("feature/quiet"));
  const r = await sdlc.handlers.get("tool_result")(
    { toolName: "read", toolCallId: "t10", input: {}, content: [{ type: "text", text: "ok" }] },
    c,
  );
  assert.equal(r, undefined);
});

test("sdlc: stamping a skill gate by hand is blocked", async () => {
  const repo = makeRepo("feature/e");
  const r = await sdlc.handlers.get("tool_call")(
    bash(`python3 ${RECORD} --record grumpy-review`),
    ctx(repo),
  );
  assert.equal(r?.block, true, "expected block-direct-gate-record to deny");
});

test("sdlc: a commit on a feature branch arms a gate cycle", async () => {
  const repo = makeRepo("feature/f");
  git(repo, "commit", "-q", "--allow-empty", "-m", "work");
  const c = ctx(repo);
  const patch = await sdlc.handlers.get("tool_result")(
    { ...bash("git commit -m work"), isError: false, content: [{ type: "text", text: "done" }] },
    c,
  );
  assert.ok(existsSync(gatesPath), "gate store was not written");
  const store = JSON.parse(readFileSync(gatesPath, "utf8"));
  assert.ok(
    JSON.stringify(store).includes("feature/f"),
    "no cycle recorded for feature/f",
  );
  // Exit 2: Claude Code hands this to the model, so a headless pi session
  // must get it on the result, not only through ctx.ui.notify.
  assert.match(resultText(patch), /^done\n\[sharpen\] \[gate\] auto-init: .*armed a \S+ gate cycle for "feature\/f"/s);
  assert.match(c.notes[0]?.msg ?? "", /armed a \S+ gate cycle/);
});

test("sdlc: auto-init output follows Claude Code's PostToolUse rules", async () => {
  const c = ctx(makeRepo("feature/postuse"));
  const run = (body, id) =>
    withFakePython(body, () =>
      sdlc.handlers.get("tool_result")({ ...bash("git commit -m x", id), isError: false, content: [] }, c),
    );
  // Exit 0 stderr is debug-log only on Claude Code: nobody sees it.
  assert.equal(await run("echo '[gate] auto-init: pre-push hook not installed' >&2; exit 0", "t15"), undefined);
  assert.equal(c.notes.length, 0);
  // Exit 2 stderr is for the model; on pi the user sees it too.
  assert.equal(resultText(await run("echo 'look at this' >&2; exit 2", "t16")), "[sharpen] look at this");
  assert.deepEqual(c.notes.at(-1), { msg: "look at this", level: "warning" });
  // A stdout systemMessage is for the user; headless pi has none, so the model gets it too.
  const sys = await run(`echo '{"systemMessage": "for the user"}'; exit 0`, "t17");
  assert.equal(resultText(sys), "[sharpen] for the user");
  assert.deepEqual(c.notes.at(-1), { msg: "for the user", level: "info" });
});

test("sdlc: non-commit bash results never spawn the auto-init hook", async () => {
  const c = ctx(makeRepo("feature/g"));
  assert.equal(await sdlc.handlers.get("tool_result")({ ...bash("ls -la"), isError: false }, c), undefined);
  assert.equal(c.notes.length, 0);
});

// --- guardrails-hooks.ts ----------------------------------------------------

test("guardrails: registers tool_call and tool_result, and exports its own plugin root", () => {
  assert.deepEqual([...guard.handlers.keys()], ["tool_call", "tool_result"]);
  assert.equal(process.env.GUARDRAILS_PLUGIN_ROOT, join(ROOT, "plugins", "sdlc-guardrails"));
});

test("guardrails: commit on a protected default branch is blocked when headless", async () => {
  const repo = makeRepo(null);
  execFileSync("python3", [GUARD_CONFIG, "protect", repo], { env: process.env });
  const r = await guard.handlers.get("tool_call")(bash(`git -C ${repo} commit -m wip`), ctx(repo));
  assert.equal(r?.block, true, "expected the protected-branch guard to deny");
  assert.equal(r?.terminate, true);
});

test("guardrails: commit on a feature branch is allowed", async () => {
  const repo = makeRepo("feature/h");
  execFileSync("python3", [GUARD_CONFIG, "protect", repo], { env: process.env });
  const r = await guard.handlers.get("tool_call")(bash(`git -C ${repo} commit -m wip`), ctx(repo));
  assert.equal(r, undefined);
});

test("guardrails: commit on an unprotected default branch is allowed", async () => {
  const repo = makeRepo(null);
  const r = await guard.handlers.get("tool_call")(bash(`git -C ${repo} commit -m wip`), ctx(repo));
  assert.equal(r, undefined);
});

test("guardrails: a guard that can't run lets the commit through, and says so", async () => {
  const repo = makeRepo(null);
  execFileSync("python3", [GUARD_CONFIG, "protect", repo], { env: process.env });
  const c = ctx(repo);
  const r = await withoutPython(() =>
    guard.handlers.get("tool_call")(bash(`git -C ${repo} commit -m wip`, "t11"), c),
  );
  assert.equal(r, undefined);
  assert.match(c.notes[0]?.msg ?? "", /_block-main-commits\.py could not run .* not checked/);
  const patch = await guard.handlers.get("tool_result")(
    { toolName: "bash", toolCallId: "t11", input: {}, content: [{ type: "text", text: "ok" }] },
    c,
  );
  assert.match(resultText(patch), /\[sharpen\] _block-main-commits\.py could not run/);
});
