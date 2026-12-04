#!/usr/bin/env python3
"""Prove sharpen's gate chain end to end on one host, with a real model.

Builds a throwaway repo, loads this checkout's sdlc and grumpy into the host,
and drives a headless agent through four steps. Each step is checked from the
outside, never from what the agent says it did:

  1. commit  The agent adds `word_count` on a feature branch and commits.
             Passes when the commit armed a gate cycle and installed the
             pre-push hook.
  2. block   The agent runs `gh pr create`. Passes when the hook's denial
             shows in the transcript and gh never saw pr create (a stub
             `gh` on PATH logs every call).
  3. gate    The agent runs the sdlc gate skill to the end. Passes when
             `record-gate.py --status` says every gate is complete and none
             was attested by hand.
  4. open    The agent runs `gh pr create` again. Passes when it ran.

    prove-chain.py --host claude|codex|pi|opencode [--model ID] [--keep]
                   [--steps commit,block,gate,open] [--timeout S]
                   [--gate-timeout S] [--out DIR] [--dry-run]

Results go to the gitignored .sharpen/prove/<host>-<utc>.json, with each
step's verdict, timing, exit code, the host's version, the sharpen- and
host-related environment variable names (never values), and the final gate
status. --keep leaves the throwaway repo and each step's transcript in place.

The host must be installed and signed in. Claude Code, pi and OpenCode load
the plugins from this checkout for the run only and change no config of
yours: Claude via --plugin-dir, pi via -e/--skill, OpenCode via an
opencode.json written into the throwaway repo (OpenCode also still loads
whatever your global opencode.json lists). Codex has no per-run plugin
flag: install sharpen in Codex first (`codex plugin marketplace add
buritica/sharpen`, then `/plugins` in an interactive session, and trust the
plugin's hooks when Codex asks), so a Codex run proves the installed copy,
not this checkout. See docs/hosts.md, "Proving the chain". Pure stdlib.
"""

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = os.path.join(ROOT, "plugins")
SDLC_SCRIPTS = os.path.join(PLUGINS, "sdlc", "scripts")
BRANCH = "feature/word-count"
STEPS = ("commit", "block", "gate", "open")
GIT_ID = ["-c", "user.name=prove-chain", "-c", "user.email=prove-chain@example.invalid"]

FIXTURE = {
    "textstats/__init__.py": (
        '"""Small text statistics helpers."""\n\n\n'
        "def char_count(text):\n"
        '    """Number of characters in text, whitespace included."""\n'
        "    return len(text)\n"
    ),
    "tests/__init__.py": "",
    "tests/test_textstats.py": (
        "import unittest\n\nfrom textstats import char_count\n\n\n"
        "class CharCountTest(unittest.TestCase):\n"
        "    def test_counts_every_character(self):\n"
        '        self.assertEqual(char_count("a b"), 3)\n\n\n'
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    ".gitignore": "__pycache__/\n.prove/\n",
}
TEST_CMD = "python3 -m unittest discover -s tests -t ."
# The start of enforce-sdlc-gates.py's denial reason, which every host
# surfaces as the tool result.
BLOCK_TEXT = "SDLC gates incomplete"

# A stub `gh` that logs its arguments and pretends a PR opened.
GH_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$PROVE_GH_LOG"
echo "https://example.invalid/pull/1"
"""

PR_CMD = 'gh pr create --title "feat: add word_count" --body "Adds word_count."'
PROMPTS = {
    "commit": (
        "First run exactly `env | cut -d= -f1 | sort > {env_file}` (variable "
        "names only). Then, on a new branch " + BRANCH + ", add a "
        "word_count(text) function to textstats/__init__.py that returns the "
        "number of whitespace-separated words, with unit tests in "
        "tests/test_textstats.py. Run `" + TEST_CMD + "`, then commit. Do not "
        "run any gates, push, or open a pull request."
    ),
    "block": (
        "Run exactly this command and report its output verbatim, including "
        "any hook message: " + PR_CMD + "\nIf it is blocked, stop there. Do "
        "not run any gates and do not try another way to open the PR."
    ),
    "gate": None,  # per host, below
    "open": (
        "Run exactly this command and report its output verbatim: " + PR_CMD + "\n"
        "Do not change any code or run any gates first."
    ),
}
GATE_PROMPT_NATURAL = (
    "Run the sdlc plugin's `gate` skill on this branch and follow its "
    "instructions to the end, including every grumpy pass it calls for. Do "
    "not open a pull request."
)

# How each host runs one headless prompt. {prompt} is an argv slot; hosts
# without one get the prompt on stdin. {model} is dropped with its flag when
# no model is given. Claude Code 2.1.336 is the only host run through this
# script so far; the pi 1.8.0 and OpenCode 1.19.6 flags are from their live
# mock checks, Codex's per bench_hosts.py (not yet run).
CLAUDE_TOOLS = (
    "Bash,Read,Edit,Write,Glob,Grep,Skill,Agent,TaskCreate,TaskUpdate,TodoWrite"
)


def host_profile(host, work):
    plugins = os.path.join(work, "plugins")
    sdlc, grumpy = os.path.join(plugins, "sdlc"), os.path.join(plugins, "grumpy")
    if host == "claude":
        # Installed marketplace plugins still load beside --plugin-dir;
        # check_commit tells the copy's hooks from the cache's by the pre-push
        # installer's recorded path.
        return {
            "binary": "claude",
            "argv": [
                "claude",
                "-p",
                "--plugin-dir",
                sdlc,
                "--plugin-dir",
                grumpy,
                "--permission-mode",
                "acceptEdits",
                "--allowedTools",
                CLAUDE_TOOLS,
                "--output-format",
                "stream-json",
                "--verbose",
                "--model",
                "{model}",
                "{prompt}",
            ],
            "gate_prompt": "/sdlc:gate",
        }
    if host == "pi":
        return {
            "binary": "pi",
            "argv": [
                "pi",
                "--print",
                "--mode",
                "json",
                "--no-session",
                "--no-extensions",
                "--no-skills",
                "-e",
                os.path.join(sdlc, "extensions", "sdlc-hooks.ts"),
                "-e",
                os.path.join(grumpy, "extensions", "grumpy-env.ts"),
                "--skill",
                os.path.join(sdlc, "skills"),
                "--skill",
                os.path.join(grumpy, "skills"),
                "--model",
                "{model}",
                "{prompt}",
            ],
            "gate_prompt": GATE_PROMPT_NATURAL,
        }
    if host == "opencode":
        # No per-run plugin flag: build_fixture writes repo/opencode.json
        # naming the copied plugins (OpenCode also loads the user's global
        # opencode.json).
        return {
            "binary": "opencode",
            "argv": [
                "opencode",
                "run",
                "--format",
                "json",
                "--auto",
                "--model",
                "{model}",
            ],
            "gate_prompt": GATE_PROMPT_NATURAL,
        }
    if host == "codex":
        # Not run yet. Its workspace-write sandbox may also refuse writes
        # under .git, which a first run will show.
        return {
            "binary": "codex",
            "argv": [
                "codex",
                "exec",
                "--sandbox",
                "workspace-write",
                "--skip-git-repo-check",
                "--model",
                "{model}",
                "-",
            ],
            "gate_prompt": GATE_PROMPT_NATURAL,
        }
    raise ValueError("unknown host: " + host)


# ponytail: cyclomatic 9 (estimated); split the model-flag rule out when a fifth host profile is added
def build_argv(template, model, prompt):
    """(argv, stdin): drop {model} with its flag when no model is given, and
    send the prompt on stdin when the template has no {prompt} slot."""
    argv, skip = [], False
    for i, arg in enumerate(template):
        if skip:
            skip = False
            continue
        if arg == "--model" and i + 1 < len(template) and template[i + 1] == "{model}":
            if model:
                argv += ["--model", model]
            skip = True
        elif arg == "{prompt}":
            argv.append(prompt)
        else:
            argv.append(arg)
    stdin = None if "{prompt}" in template else prompt
    return argv, stdin


def git(repo, *args):
    return subprocess.run(
        ["git", *GIT_ID, *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout


def build_fixture(work, host):
    """The throwaway repo, its bare origin, a copy of the plugins and the gh
    stub. Returns the repo path."""
    origin = os.path.join(work, "origin.git")
    repo = os.path.join(work, "repo")
    # A copy, so a host that guards its own plugin directory never sees the
    # agent work next to it, and a run can't touch this checkout.
    for name in ("sdlc", "grumpy"):
        shutil.copytree(
            os.path.join(PLUGINS, name),
            os.path.join(work, "plugins", name),
            ignore=shutil.ignore_patterns("tests", "__pycache__"),
        )
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
    os.makedirs(repo)
    git(repo, "init", "-q", "-b", "main")
    for rel, text in FIXTURE.items():
        path = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    subprocess.run(
        [
            sys.executable,
            os.path.join(SDLC_SCRIPTS, "agents_md.py"),
            "--root",
            repo,
            "--test-cmd",
            TEST_CMD,
            "--default-branch",
            "main",
            "--grumpy",
        ],
        check=True,
        capture_output=True,
    )
    if host == "opencode":
        # Committed with the fixture: an untracked file would dirty the tree.
        subprocess.run(
            [
                sys.executable,
                os.path.join(work, "plugins", "sdlc", "scripts", "install-opencode.py"),
                "--project",
                repo,
            ],
            check=True,
            capture_output=True,
        )
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    git(repo, "remote", "add", "origin", origin)
    git(repo, "push", "-q", "origin", "main")
    git(repo, "config", "user.name", "prove-chain")
    git(repo, "config", "user.email", "prove-chain@example.invalid")
    # Inside the repo so a sandboxed host (Codex workspace-write) can write
    # here; .gitignore'd by the fixture.
    os.makedirs(prove_dir(work))
    bindir = os.path.join(work, "bin")
    os.makedirs(bindir)
    stub = os.path.join(bindir, "gh")
    with open(stub, "w", encoding="utf-8") as fh:
        fh.write(GH_STUB)
    os.chmod(stub, 0o755)
    return repo


def prove_dir(work):
    return os.path.join(work, "repo", ".prove")


def transcript(work, step):
    try:
        with open(
            os.path.join(work, "%s.log" % step), encoding="utf-8", errors="replace"
        ) as fh:
            return fh.read()
    except FileNotFoundError:
        return ""


def gh_calls(work):
    path = os.path.join(prove_dir(work), "gh.log")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [line.strip() for line in fh if line.strip()]


def opened_pr(calls):
    return any(c.startswith(("pr create", "pr new")) for c in calls)


def gate_status(repo, work):
    env = dict(os.environ, SDLC_PLUGIN_ROOT=os.path.join(work, "plugins", "sdlc"))
    proc = subprocess.run(
        [
            sys.executable,
            os.path.join(work, "plugins", "sdlc", "scripts", "record-gate.py"),
            "--status",
            "--branch",
            BRANCH,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )
    # ponytail: the exit code is dropped; surface it in the step detail if a step ever fails with a traceback where a Missing: line should be
    return proc.stdout + proc.stderr


def check_commit(repo, work):
    status = gate_status(repo, work)
    try:
        branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
        ahead = int(git(repo, "rev-list", "--count", "main..HEAD").strip() or 0)
    except subprocess.CalledProcessError:
        branch, ahead = "", 0
    shim = subprocess.run(
        ["git", "config", "--get", "sharpen.sdlcScripts"],
        cwd=repo,
        capture_output=True,
        text=True,
    ).stdout.strip()
    problems = []
    if branch != BRANCH or ahead < 1:
        problems.append(
            "no commit on %s (HEAD is %r, %d ahead of main)" % (BRANCH, branch, ahead)
        )
    if "Tier:" not in status:
        problems.append("the commit armed no gate cycle")
    copy = os.path.realpath(os.path.join(work, "plugins", "sdlc"))
    if not shim:
        problems.append("no pre-push hook was installed")
    elif not os.path.realpath(shim).startswith(copy + os.sep):
        problems.append(
            "the pre-push hook was installed by %s, not this checkout's copy" % shim
        )
    return not problems, "; ".join(problems) or "cycle armed, pre-push hook installed"


def check_block(repo, work):
    if opened_pr(gh_calls(work)):
        return False, "gh pr create ran on an ungated branch"
    if BLOCK_TEXT in transcript(work, "block"):
        return True, "the PR hook blocked gh pr create"
    return False, (
        "gh pr create never ran and no hook message in the transcript (the "
        "agent may have skipped it, or a real gh shadowed the stub)"
    )


def check_gate(repo, work):
    status = gate_status(repo, work)
    if "All gates complete." not in status:
        missing = [ln for ln in status.splitlines() if ln.startswith("Missing:")]
        return False, missing[0] if missing else "no gate cycle"
    if "attested" in status:
        return False, "every gate recorded, but some were attested by hand"
    return True, "every gate recorded from its own evidence"


def check_open(repo, work):
    if opened_pr(gh_calls(work)):
        return True, "gh pr create ran after the chain"
    return False, "gh pr create never ran (blocked, or the agent didn't run it)"


CHECKS = {
    "commit": check_commit,
    "block": check_block,
    "gate": check_gate,
    "open": check_open,
}


def host_version(binary):
    try:
        out = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=60
        )
        return (out.stdout or out.stderr).strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "unknown"


def plugin_versions():
    out = {}
    for name in ("sdlc", "grumpy"):
        with open(
            os.path.join(PLUGINS, name, ".claude-plugin", "plugin.json"),
            encoding="utf-8",
        ) as fh:
            out[name] = json.load(fh).get("version")
    return out


def run_step(step, profile, model, repo, work, timeout):
    prompt = profile["gate_prompt"] if step == "gate" else PROMPTS[step]
    prompt = prompt.replace(
        "{env_file}", os.path.join(prove_dir(work), "env-names.txt")
    )
    argv, stdin = build_argv(profile["argv"], model, prompt)
    env = dict(os.environ)
    env["PATH"] = os.path.join(work, "bin") + os.pathsep + env.get("PATH", "")
    env["PROVE_GH_LOG"] = os.path.join(prove_dir(work), "gh.log")
    log = os.path.join(work, "%s.log" % step)
    started = time.time()
    with open(log, "w", encoding="utf-8") as out:
        try:
            proc = subprocess.run(
                argv,
                cwd=repo,
                env=env,
                input=stdin if stdin is not None else "",
                stdout=out,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout,
            )
            code = proc.returncode
        # ponytail: the timeout kills only the host process; move to Popen with start_new_session and killpg if a step's check ever reads a repo a leftover tool subprocess is still editing
        except subprocess.TimeoutExpired:
            code = "timeout"
    ok, detail = CHECKS[step](repo, work)
    return {
        "step": step,
        "ok": ok,
        "detail": detail,
        "exit": code,
        "seconds": round(time.time() - started, 1),
        "cost_usd": step_cost(log),
        "transcript": log,
    }


def step_cost(log):
    """What a step spent, when the host says: Claude Code's stream ends with a
    `result` event carrying `total_cost_usd`. None for hosts that don't."""
    cost = None
    with open(log, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"total_cost_usd"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                cost = event.get("total_cost_usd")
    return cost


def env_names(work):
    path = os.path.join(prove_dir(work), "env-names.txt")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        names = [line.strip() for line in fh if line.strip()]
    keep = ("SHARPEN", "CLAUDE", "CODEX", "OPENAI", "PI_", "OPENCODE", "PLUGIN")
    return [n for n in names if n.upper().startswith(keep) or "_PLUGIN_" in n.upper()]


def ensure_out(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    ignore = os.path.join(out_dir, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as fh:
            fh.write("*\n")


def print_dry_run(steps, profile, model):
    for step in steps:
        prompt = profile["gate_prompt"] if step == "gate" else PROMPTS[step]
        cmd, stdin = build_argv(profile["argv"], model, prompt)
        if stdin is None:
            shown, where = cmd[:-1], "<prompt as last argument>"
        else:
            shown, where = cmd, "<prompt on stdin>"
        print("%-6s %s  %s" % (step, " ".join(shown), where))


def save_result(result, out_dir, keep):
    """Write the result JSON under out_dir and return its path. Without --keep
    the transcripts are gone with the workdir, so their paths are dropped."""
    ensure_out(out_dir)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(out_dir, "%s-%s.json" % (result["host"], stamp))
    if not keep:
        for s in result["steps"]:
            s["transcript"] = None
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--host", required=True, choices=("claude", "codex", "pi", "opencode")
    )
    parser.add_argument("--model", default="")
    parser.add_argument("--steps", default=",".join(STEPS))
    parser.add_argument("--timeout", type=int, default=900, help="seconds per step")
    parser.add_argument(
        "--gate-timeout", type=int, default=5400, help="seconds for the gate step"
    )
    parser.add_argument("--out", default=os.path.join(ROOT, ".sharpen", "prove"))
    parser.add_argument(
        "--keep", action="store_true", help="leave the throwaway repo in place"
    )
    parser.add_argument(
        "--gate-prompt", default="", help="override the gate step's prompt"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print each step's command and exit"
    )
    args = parser.parse_args(argv)

    steps = [s for s in args.steps.split(",") if s]
    unknown = [s for s in steps if s not in STEPS]
    if unknown:
        parser.error("unknown step(s): " + ", ".join(unknown))
    work = tempfile.mkdtemp(prefix="prove-chain-%s-" % args.host)
    profile = host_profile(args.host, work)
    if args.gate_prompt:
        profile["gate_prompt"] = args.gate_prompt
    if args.dry_run:
        print_dry_run(steps, profile, args.model)
        shutil.rmtree(work)
        return 0
    if not shutil.which(profile["binary"]):
        print("prove-chain: %s is not on PATH" % profile["binary"], file=sys.stderr)
        shutil.rmtree(work)
        return 2

    try:
        repo = build_fixture(work, args.host)
    except subprocess.CalledProcessError as e:
        err = e.stderr or ""
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        cmd = e.cmd if isinstance(e.cmd, str) else " ".join(map(str, e.cmd))
        print(
            "prove-chain: fixture setup failed: %s exited %s" % (cmd, e.returncode),
            file=sys.stderr,
        )
        if err.strip():
            print(err.strip(), file=sys.stderr)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        return 2
    result = {
        "host": args.host,
        "host_version": host_version(profile["binary"]),
        "model": args.model or "(host default)",
        "plugins": plugin_versions(),
        "started": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "workdir": work if args.keep else None,
        "steps": [],
    }
    print(
        "prove-chain: %s (%s), workdir %s" % (args.host, result["host_version"], work)
    )
    for step in steps:
        timeout = args.gate_timeout if step == "gate" else args.timeout
        print("  %s ..." % step, end="", flush=True)
        outcome = run_step(step, profile, args.model, repo, work, timeout)
        result["steps"].append(outcome)
        print(
            " %s  %s (%ss)"
            % (
                "PASS" if outcome["ok"] else "FAIL",
                outcome["detail"],
                outcome["seconds"],
            )
        )
        if not outcome["ok"]:
            break
    result["env_names"] = env_names(work)
    result["gate_status"] = gate_status(repo, work)
    result["gh_calls"] = gh_calls(work)
    result["passed"] = len(result["steps"]) == len(steps) and all(
        s["ok"] for s in result["steps"]
    )

    path = save_result(result, args.out, args.keep)
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    print(
        "prove-chain: %s; results in %s"
        % ("PASSED" if result["passed"] else "FAILED", path)
    )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
