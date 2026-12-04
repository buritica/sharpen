#!/usr/bin/env python3
"""Generic portable-core adapter.

Runs gate commands for any host that can execute shell commands and produce
JSON. Reads a capability manifest, runs the test, lint and typecheck commands
the repo declares in its AGENTS.md managed block (the same ones `/sdlc:gate`
runs, read through declared_commands.py) for each of those capabilities the
manifest lists, and reports PASS/FAIL. It does not review: a
gate summary is not a review, so `review` and `imagine` are left to grumpy (an
agent host, or `run_with_oneshot` below, which openai_adapter.py and
local_llm_adapter.py use). This is the reference non-Claude adapter: it exercises the portable
core without any host-specific hooks, skills, or lifecycle events.

Pure stdlib. Exits 0 on success, 1 on gate failure, 2 on unrecoverable error.
"""

import os
import re
import subprocess
import sys
import time

import agents_md
import capabilities
import declared_commands
import gate_store as gs

# The grumpy passes the one-shot path runs, in gate order (gates 3 and 5).
ONESHOT_PASSES = ("review", "imagine")

# The capabilities this adapter runs a command for, in gate order (gates 1,
# 7 and 8). Each command comes from the manifest's `x-host-command-map`, else
# from AGENTS.md; there is no built-in default, because a guessed command
# (sdlc 4.28 and earlier ran `compileall` as both lint and typecheck) passes a
# gate the repo never defined.
GATE_CAPABILITIES = ("test", "lint", "typecheck")

# `web: npm test`: a single space-free token before the first colon names the
# area, in a list of two or more (gate.md, "AGENTS.md wins").
_AREA = re.compile(r"^([^\s:]+):\s*(.+)$")

# What resolve_commands maps a capability to when AGENTS.md marks it "not
# configured": skipped, the way /sdlc:gate skips it, never failed.
NOT_CONFIGURED = "not configured in AGENTS.md"


def _log(msg):
    sys.stderr.write(msg + "\n")


def _run(cmd, cwd=None):
    """Run a shell command and return (exit_code, stdout, stderr)."""
    try:
        result = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=300,
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after 300s"
    except OSError as e:
        return 1, "", str(e)


def repo_root(cwd=None):
    """The git toplevel of `cwd`, else `cwd` itself: AGENTS.md commands are
    written relative to the repo root."""
    return gs.git_root(cwd) or os.path.abspath(cwd or ".")


def _split_areas(entries, root):
    """[(command, cwd)] for one capability's declared entries, by gate.md's
    rule: with two or more, an `area:` prefix is stripped and the command
    runs from that directory when it exists, else from the root. One entry is
    a plain command, colons and all."""
    if len(entries) < 2:
        return [(entries[0], root)]
    runs = []
    for entry in entries:
        m = _AREA.match(entry)
        if m:
            area_dir = os.path.join(root, m.group(1))
            runs.append((m.group(2), area_dir if os.path.isdir(area_dir) else root))
        else:
            runs.append((entry, root))
    return runs


def _read_declared(root, wanted, host_map):
    """(declared_commands.read result, None), or (None, reason) when AGENTS.md
    can't be read: broken markers, a decode error, an I/O error. Not read at
    all when the host map covers every wanted capability, since then nothing
    in it is used."""
    if all(cap in host_map for cap in wanted):
        return None, None
    try:
        return declared_commands.read(root), None
    except (agents_md.WireError, OSError, UnicodeDecodeError) as e:
        return None, str(e)


def resolve_commands(manifest, root):
    """{capability: [(command, cwd)] | str} for each gate capability the
    manifest declares. A list is what to run; a string is why nothing runs.

    `x-host-command-map` wins (one shell command, run from the root); then
    the AGENTS.md managed block. A capability the block marks "not
    configured" maps to a "not configured" string and is skipped, the way
    `/sdlc:gate` treats it; one with no command anywhere, an unreadable
    line, or an AGENTS.md that can't be read at all, maps to an error string
    and fails."""
    host_map = manifest.get("x-host-command-map") or {}
    wanted = [c for c in GATE_CAPABILITIES if c in manifest["capabilities"]]
    declared, read_error = _read_declared(root, wanted, host_map)
    commands = {}
    for cap in wanted:
        if cap in host_map:
            commands[cap] = [(host_map[cap], root)]
        elif read_error:
            commands[cap] = (
                f"AGENTS.md can't be read ({read_error}), so `{cap}` has no command"
            )
        elif declared["commands"].get(cap):
            commands[cap] = _split_areas(declared["commands"][cap], root)
        elif cap in declared["unreadable"]:
            commands[cap] = (
                f"AGENTS.md's `{cap}` line can't be read; fix it with "
                "/sdlc:init step 10"
            )
        elif declared["source"]:
            commands[cap] = NOT_CONFIGURED
        else:
            commands[cap] = (
                f"no command for `{cap}`: AGENTS.md has no managed SDLC block "
                "(run /sdlc:init) and x-host-command-map maps none"
            )
    return commands


def _result(cap, command, exit_code, duration, stdout, stderr, skipped=None):
    return {
        "capability": cap,
        "command": command,
        "exit_code": exit_code,
        "duration_s": round(duration, 2),
        "stdout": stdout,
        "stderr": stderr,
        "skipped": skipped,
    }


def run_gates(manifest, cwd=None):
    """Run the declared test, lint and typecheck commands and return results.

    Returns dicts with capability, command, exit_code, duration_s, stdout,
    stderr and skipped (the reason, for a capability AGENTS.md marks "not
    configured"). A gate fails if any of its commands exits non-zero, or if
    the manifest declares it and nothing says what to run."""
    root = repo_root(cwd)
    results = []
    for cap, runs in resolve_commands(manifest, root).items():
        if runs == NOT_CONFIGURED:
            results.append(_result(cap, None, 0, 0, "", "", skipped=runs))
            continue
        if isinstance(runs, str):
            results.append(_result(cap, None, 1, 0, "", runs))
            continue
        for cmd, run_cwd in runs:
            start = time.monotonic()
            exit_code, stdout, stderr = _run(cmd, run_cwd)
            results.append(
                _result(cap, cmd, exit_code, time.monotonic() - start, stdout, stderr)
            )
    return results


def summarize(results, name="generic-adapter", tail=20):
    """Log one PASS/FAIL line per gate command, tagged with the adapter's
    `name`; a FAIL is followed by the command's last `tail` lines of output
    (stderr, else stdout), indented, so the reason is on the screen and not
    only in the result dict. Returns the failures."""
    for r in results:
        if r.get("skipped"):
            _log(f"[{name}] SKIP {r['capability']} ({r['skipped']})")
            continue
        status = "PASS" if r["exit_code"] == 0 else "FAIL"
        # ponytail: per-area PASS lines name only the capability (a FAIL prints its command); name the area once a repo declares two or more areas for one gate
        _log(f"[{name}] {status} {r['capability']} ({r['duration_s']}s)")
        if r["exit_code"] != 0:
            output = (r["stderr"] or r["stdout"] or "").rstrip()
            lines = output.split("\n")[-tail:] if output else ["(no output)"]
            if r["command"] is not None:
                lines.insert(0, f"$ {r['command']} -> exit {r['exit_code']}")
            for line in lines:
                _log(f"[{name}]     {line}")
    return [r for r in results if r["exit_code"] != 0]


def resolve_manifest(argv, name):
    """The validated manifest, or an exit code, shared by every adapter here."""
    manifest_path = argv[0] if argv else os.environ.get("SHARPEN_CAPABILITIES")
    if not manifest_path:
        _log(f"usage: {name} <capabilities.json> [--grumpy <grumpy plugin root>]")
        _log("       or set SHARPEN_CAPABILITIES")
        return 2
    try:
        manifest = capabilities.load_manifest(manifest_path)
    except ValueError as e:
        _log(f"[{name}] error: {e}")
        return 2
    return manifest


def grumpy_oneshot(argv, env=None):
    """Path to grumpy's scripts/oneshot.py: `--grumpy <root>` in argv, else
    GRUMPY_PLUGIN_ROOT. sdlc can't import grumpy (separate plugins, and a
    `../grumpy` path never exists in the version-nested plugin cache), so the
    root is always named explicitly. Returns (path or None, the root that was
    tried or None, remaining argv): the root is kept so the error can name
    the folder that has no oneshot.py (an installed grumpy older than 2.16
    looks exactly like no grumpy at all otherwise)."""
    env = os.environ if env is None else env
    args = list(argv)
    root = env.get("GRUMPY_PLUGIN_ROOT")
    if "--grumpy" in args:
        i = args.index("--grumpy")
        if i + 1 >= len(args):
            raise ValueError("--grumpy needs a path (the grumpy plugin folder)")
        root = args[i + 1]
        del args[i : i + 2]
    path = os.path.join(root, "scripts", "oneshot.py") if root else None
    return (path if path and os.path.isfile(path) else None), (root or None), args


def missing_grumpy_message(name, root):
    if root:
        return (
            f"[{name}] error: {os.path.join(root, 'scripts', 'oneshot.py')} not found. "
            "The review runs grumpy's oneshot.py, which needs grumpy 2.16 or newer "
            "(2.17 for imagine): upgrade grumpy, or point GRUMPY_PLUGIN_ROOT / "
            "--grumpy <path> at one"
        )
    return (
        f"[{name}] error: grumpy not found. Set GRUMPY_PLUGIN_ROOT to the grumpy "
        "plugin folder or pass --grumpy <path>; the review runs grumpy's "
        "oneshot.py (grumpy 2.16 or newer, 2.17 for imagine)"
    )


def declared_passes(manifest):
    """The one-shot passes the manifest declares, in gate order."""
    return [p for p in ONESHOT_PASSES if p in manifest["capabilities"]]


def log_ignored_pass_commands(manifest, name, instead):
    """Say so when `x-host-command-map` maps a command for `review` or
    `imagine`: run_gates runs only test, lint and typecheck, so the mapped
    command doesn't run. `instead` finishes the sentence: what happens in its
    place."""
    host_map = manifest.get("x-host-command-map") or {}
    for cap in ONESHOT_PASSES:
        if cap in host_map:
            _log(
                f"[{name}] x-host-command-map maps `{cap}` "
                f"({host_map[cap]!r}); that command is ignored: {instead}"
            )


def missing_prompts_message(name, oneshot):
    """A grumpy older than 2.17 ships oneshot.py without imagine: its
    oneshot.py exits 2 on `imagine`, after the review was paid for."""
    prompts = os.path.join(os.path.dirname(oneshot), "oneshot_prompts.py")
    return (
        f"[{name}] error: the manifest declares `imagine`, but {prompts} is "
        "missing: that grumpy's oneshot.py can't run imagine. Upgrade to "
        "grumpy 2.17 or newer, or drop `imagine` from the manifest"
    )


def _map_legacy_env(env, legacy_env, name):
    """Copy each deprecated variable to its new name, with a warning, unless
    the new name is already set."""
    for old, new in (legacy_env or {}).items():
        if env.get(old) and not env.get(new):
            _log(f"[{name}] {old} is deprecated; set {new} instead")
            env[new] = env[old]


def _model_flags(manifest, env, name):
    """`--model <provider.model>` unless SHARPEN_LLM_MODEL beats it (said)."""
    model = (manifest.get("provider") or {}).get("model")
    if model and not env.get("SHARPEN_LLM_MODEL"):
        return ["--model", model]
    if model:
        _log(
            f"[{name}] SHARPEN_LLM_MODEL={env['SHARPEN_LLM_MODEL']} overrides the "
            f"manifest's provider.model ({model})"
        )
    return []


def _run_passes(oneshot, passes, flags, env, name):
    """Run `oneshot.py <pass> <flags>` for each pass. A pass that earns
    nothing doesn't skip the next (separate gates); exit 2 (setup) or a
    signal stops the run. Returns the worst exit code, 0/1/2. Every pass
    reviews the same commit: imagine runs straight after review, with no
    fix between them (see run_with_oneshot)."""
    # ponytail: no deadline on the pass subprocesses and no --timeout/--jobs/
    # --aspects pass-through; oneshot's own defaults bound each at two attempts
    # times --timeout per aspect (about thirty minutes when a provider hangs).
    # Add a manifest `provider.timeout` the first time an adapter run is
    # reported hanging past that, or a caller has to kill it.
    worst = 0
    for pass_name in passes:
        code = subprocess.call([sys.executable, oneshot, pass_name, *flags], env=env)
        if code < 0:  # killed by a signal: outside the 0/1/2 contract
            _log(f"[{name}] oneshot.py was killed by signal {-code}; no {pass_name}")
            return 1
        if code == 2:  # the key, the model or the URL: the next pass fails too
            _log(
                f"[{name}] {pass_name} stopped with a setup error (exit 2); "
                "no later pass run (see oneshot.py's message above)"
            )
            return 2
        if code:
            _log(f"[{name}] {pass_name} earned nothing (exit {code})")
        worst = max(worst, code)
    return worst


def run_with_oneshot(argv, name, provider, legacy_env=None, env=None):
    """Gate commands from the manifest, then grumpy's one-shot passes.

    The shared body of openai_adapter.py and local_llm_adapter.py. Each pass
    the manifest declares (`review`, `imagine`, in that order) is grumpy's
    own (`oneshot.py review|imagine`): the same prompts as an agent host, a
    report under .sharpen/grumpy/<branch>/ and a receipt that `record-gate.py
    --verify review|imagine` records gate 3 or 5 from. One pass earning
    nothing doesn't skip the other (they are separate gates); a setup error
    (exit 2) stops both. Imagine runs on the same commit as review, before
    any fix: on this path nobody runs `/grumpy:fix` between them, so its
    report covers the pre-fix code. That is deliberate, not the agent
    chain's review -> fix -> imagine order; once fixes are committed the
    imagine gate sits on an older commit and blocks the PR as stale until
    the adapter runs again on the new HEAD. `legacy_env` maps an old variable name to the one
    oneshot.py reads, honored with a warning. Exit codes: 2 setup error, 1 a
    gate command failed or a pass earned nothing, 0 every gate command passed
    and every declared pass wrote its report and receipt. A manifest with
    neither runs no pass, needs no grumpy: it says so on stderr and exits 0."""
    env = dict(os.environ if env is None else env)
    try:
        oneshot, grumpy_root, argv = grumpy_oneshot(argv, env)
    except ValueError as e:
        _log(f"[{name}] error: {e}")
        return 2
    manifest = resolve_manifest(argv, name)
    if isinstance(manifest, int):
        return manifest
    passes = declared_passes(manifest)
    # Only a declared pass needs grumpy, and then it should fail here, before
    # the gate commands run, not after.
    if passes and oneshot is None:
        _log(missing_grumpy_message(name, grumpy_root))
        return 2
    if "imagine" in passes and not os.path.isfile(
        os.path.join(os.path.dirname(oneshot), "oneshot_prompts.py")
    ):
        _log(missing_prompts_message(name, oneshot))
        return 2
    log_ignored_pass_commands(
        manifest, name, "this adapter runs grumpy's pass (oneshot.py) instead"
    )
    _map_legacy_env(env, legacy_env, name)
    results = run_gates(manifest)
    if summarize(results, name):
        _log(f"[{name}] gate command(s) failed; no grumpy pass run")
        return 1
    if not passes:
        _log(
            f"[{name}] gate commands passed; the manifest declares no `review` "
            "or `imagine` capability, so nothing was reviewed and no receipt "
            "was written"
        )
        return 0
    flags = ["--provider", provider, *_model_flags(manifest, env, name)]
    return _run_passes(oneshot, passes, flags, env, name)


def main(argv):
    """Run the manifest's gate commands and report PASS/FAIL. Nothing is
    reviewed and nothing is recorded: test, lint and typecheck gates record
    through `record-gate.py`, and review and imagine only through a grumpy
    pass (an agent host, or `openai_adapter.py` / `local_llm_adapter.py`)."""
    manifest = resolve_manifest(argv, "generic-adapter")
    if isinstance(manifest, int):
        return manifest
    log_ignored_pass_commands(
        manifest,
        "generic-adapter",
        "it isn't run here either; a grumpy pass runs review and imagine",
    )
    results = run_gates(manifest)
    failures = summarize(results)
    if failures:
        _log(f"[generic-adapter] {len(failures)} gate command(s) failed")
        return 1
    if results:
        _log("[generic-adapter] all gate commands passed")
    else:
        _log(
            "[generic-adapter] the manifest lists no test, lint or typecheck: "
            "no gate command ran"
        )
    declared = declared_passes(manifest)
    if declared:
        _log(
            f"[generic-adapter] {' and '.join(f'`{p}`' for p in declared)} "
            f"{'is' if len(declared) == 1 else 'are'} declared but not run here: "
            "a grumpy pass runs them (an agent host, openai_adapter.py or "
            "local_llm_adapter.py)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
