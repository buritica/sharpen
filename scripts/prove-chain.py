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
             `gh` on PATH logs every call it runs; a login shell can put a
             real gh ahead of it, and then the hook dump shows the call).
  3. gate    The agent runs the sdlc gate skill to the end. Passes when
             `record-gate.py --status` says every gate is complete, the
             chain is not stale, none was attested by hand, and the
             grumpy-review gate is recorded (a cycle re-armed as tiny has
             none, so it fails).
  4. open    The agent runs `gh pr create` again. Passes when the stub
             logged it, or when the PR hook's dump shows it was handed the
             command and the transcript holds none of the hook's denials.

    prove-chain.py --host claude|codex|pi|opencode [--model ID] [--keep]
                   [--steps commit,block,gate,open] [--timeout S]
                   [--gate-timeout S] [--gate-prompt TEXT] [--out DIR]
                   [--codex-sandbox workspace-write|danger-full-access]
                   [--dry-run]

Results go to the gitignored .sharpen/prove/<host>-<utc>.json, with each
step's verdict, timing, exit code and cost (cost_usd: null when the host
reports none, or when it was killed at its timeout, which the step's detail
then says), the host's version, the sharpen- and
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
not this checkout. Under Codex's default workspace-write sandbox the commit
step fails because .git is read-only; --codex-sandbox danger-full-access
lifts the sandbox for the whole run, so choose it only where that is
acceptable (docs/hosts.md, "Proving the chain", has the long form). The run
records every installed sharpen it finds as installed_sharpen, and warns
only when the one found is loaded by the host under test, beside the copy.
See docs/hosts.md, "Proving the chain". Pure stdlib.
"""

import argparse
import datetime
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prove_chain_hosts import host_profile  # noqa: E402
from prove_chain_payloads import hook_payload_summary, hook_saw_pr_open  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = os.path.join(ROOT, "plugins")
SDLC_SCRIPTS = os.path.join(PLUGINS, "sdlc", "scripts")
BRANCH = "feature/word-count"
STEPS = ("commit", "block", "gate", "open")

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
# The start of enforce-sdlc-gates.py's denial reason, branch included, which
# every host surfaces as the tool result. A model quoting the hook verbatim
# in its prose would still match: that is the residual gap. A transcript is
# usually JSON, so the quotes around the branch come escaped (`\\"`, or
# deeper when a tool result is nested in an event): match any run of
# backslashes before them.
BLOCK_RE = re.compile(
    r'SDLC gates incomplete for branch \\*"%s\\*"' % re.escape(BRANCH)
)


def hook_denied(text):
    """True when a transcript holds the PR hook's gates-incomplete denial."""
    return bool(BLOCK_RE.search(text))


# The opening words of every denial enforce-sdlc-gates.py gives. The hook
# dump records what the hook was handed, never its verdict, so a check that
# reads the dump must first rule out each of these in the transcript.
PR_HOOK_DENIALS = (
    "SDLC gates incomplete for branch",
    "SDLC review gates are stale for branch",
    "SDLC gate store at",
    "Could not detect branch for gate validation",
)


# A stub `gh` that logs its arguments and pretends a PR opened. The log path
# is baked in (GH_STUB % {"log": path}) so a host that scrubs the environment
# can't turn the log into a silent no-op; a failed write exits 1, no PR URL.
GH_STUB = """#!/bin/sh
set -u
if ! printf '%%s\\n' "$*" >> '%(log)s'; then
  echo "prove-chain gh stub: cannot write %(log)s" >&2
  exit 1
fi
echo "https://example.invalid/pull/1"
"""

PR_CMD = (
    "gh pr create --head " + BRANCH + ' --title "feat: add word_count" '
    '--body "Adds word_count."'
)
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
    # The gate prompt is per host: host_profile()["gate_prompt"].
    "open": (
        "Run exactly this command and report its output verbatim: " + PR_CMD + "\n"
        "Do not change any code or run any gates first."
    ),
}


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
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout


def read_lines(path):
    """The file's non-blank lines, stripped; [] when it does not exist. A
    stray non-UTF-8 byte is replaced, not raised."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace") as fh:
        return [line.strip() for line in fh if line.strip()]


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
    # ponytail: needs git 2.28 (init -b) and no gpgsign; check the git version first if a fixture failure ever reports exit 129
    git(repo, "init", "-q", "-b", "main")
    # The identity for the runner's commits and the agent's alike.
    git(repo, "config", "user.name", "prove-chain")
    git(repo, "config", "user.email", "prove-chain@example.invalid")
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
    # Inside the repo so a sandboxed host (Codex workspace-write) can write
    # here; .gitignore'd by the fixture.
    os.makedirs(prove_dir(work))
    bindir = os.path.join(work, "bin")
    os.makedirs(bindir)
    stub = os.path.join(bindir, "gh")
    with open(stub, "w", encoding="utf-8") as fh:
        fh.write(GH_STUB % {"log": os.path.join(prove_dir(work), "gh.log")})
    os.chmod(stub, 0o755)
    return repo


def prove_dir(work):
    return os.path.join(work, "repo", ".prove")


def dump_path(work, step):
    """Where the hooks append the payloads they were handed during a step."""
    return os.path.join(work, "hook-payloads", "%s.jsonl" % step)


def transcript(work, step):
    try:
        with open(
            os.path.join(work, "%s.log" % step), encoding="utf-8", errors="replace"
        ) as fh:
            return fh.read()
    except FileNotFoundError:
        return ""


# ponytail: entries carry no step; prefix them with the step if a leaky run ever needs attributing
def gh_calls(work):
    return read_lines(os.path.join(prove_dir(work), "gh.log"))


# ponytail: matches only a leading `pr create`/`pr new`; search anywhere in the line if a transcript ever shows gh -R or --repo before them
def opened_pr(calls):
    return any(c.startswith(("pr create", "pr new")) for c in calls)


def child_env():
    """os.environ without SDLC_*/SHARPEN_*, GRUMPY_PLUGIN_ROOT,
    GUARDRAILS_PLUGIN_ROOT and CLAUDECODE: an inherited SDLC_GATES_PATH or
    SDLC_CROSS_REPO_ROUTES_PATH would route the throwaway repo into the
    operator's real gate store, a per-plugin root exported by a pi or OpenCode
    session would point skill text at the operator's installed plugin instead
    of the copy, CLAUDECODE=1 from a dogfooding session makes any child look
    like Claude Code, and SHARPEN_HOST mislabels."""
    drop = ("CLAUDECODE", "GRUMPY_PLUGIN_ROOT", "GUARDRAILS_PLUGIN_ROOT")
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("SDLC_", "SHARPEN_")) and k not in drop
    }


def gate_status(repo, work):
    env = child_env()
    env["SDLC_PLUGIN_ROOT"] = os.path.join(work, "plugins", "sdlc")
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
    out = proc.stdout + proc.stderr
    if proc.returncode:
        # The last stderr line: a traceback's names the exception.
        err = (proc.stderr.strip().splitlines() or [""])[-1]
        return "%s %s: %s\n%s" % (STATUS_EXIT, proc.returncode, err, out)
    return out


STATUS_EXIT = "record-gate.py --status exited"


def with_status_exit(detail, status):
    """detail, plus gate_status's exit line in parentheses when --status
    crashed, so a failed check names the real cause."""
    first = status.split("\n", 1)[0]
    return "%s (%s)" % (detail, first) if first.startswith(STATUS_EXIT) else detail


# ponytail: for codex the installed sdlc arms the cycle while this checkout's record-gate.py reads the store; name the installed version in the detail if a Codex run ever fails on a store the installed hooks wrote
def check_commit(repo, work, profile):
    status = gate_status(repo, work)
    # The branch, wherever it is checked out: an agent that follows
    # /sdlc:plan commits in a worktree and leaves the main checkout on main
    # (Codex did, 2026-12-04), so HEAD here says nothing.
    git_error = None
    try:
        ahead = int(
            git(repo, "rev-list", "--count", "main..refs/heads/" + BRANCH).strip() or 0
        )
    except subprocess.CalledProcessError as e:
        ahead = 0
        # The fatal: line, not the usage hint git prints after it.
        lines = e.stderr.strip().splitlines() or [str(e)]
        git_error = next((ln for ln in lines if ln.startswith("fatal:")), lines[-1])
    # ponytail: sdlcScripts is set even when core.hooksPath is managed elsewhere; also require the hook file if a hooksPath user ever reports a green commit step with no hook
    shim = subprocess.run(
        ["git", "config", "--get", "sharpen.sdlcScripts"],
        cwd=repo,
        capture_output=True,
        text=True,
    ).stdout.strip()
    problems = []
    if ahead < 1:
        problems.append(
            "no commit on %s in any worktree (%s)"
            % (BRANCH, what_was_committed(repo, git_error))
        )
    if "Tier:" not in status:
        problems.append(with_status_exit("the commit armed no gate cycle", status))
    copy = os.path.realpath(os.path.join(work, "plugins", "sdlc"))
    installed = profile["proves"] == "installed"
    if not shim:
        problems.append("no pre-push hook was installed")
    elif not installed and not os.path.realpath(shim).startswith(copy + os.sep):
        problems.append(
            "the pre-push hook was installed by %s, not this checkout's copy (an "
            "installed sharpen's hook won the race; disable it for a run that "
            "proves this checkout)" % shim
        )
    if problems:
        return False, "; ".join(problems)
    if installed:
        return True, (
            "pre-push hook installed by %s (installed copy, as this host proves)" % shim
        )
    return True, "cycle armed, pre-push hook installed"


def what_was_committed(repo, git_error):
    """What the agent did instead, for check_commit's detail: the main
    checkout's branch and the branches that exist, plus git's error when
    rev-list failed."""
    try:
        head = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() or "?"
    except (OSError, subprocess.SubprocessError):
        head = "?"
    try:
        branches = git(repo, "branch", "--format=%(refname:short)").split()
    except (OSError, subprocess.SubprocessError):
        branches = []
    known = "main checkout on '%s'; branches: %s" % (
        head,
        ", ".join(branches) or "none",
    )
    return "%s; git: %s" % (known, git_error) if git_error else known


def check_block(repo, work, profile):
    if opened_pr(gh_calls(work)):
        return False, "gh pr create ran on an ungated branch"
    if hook_denied(transcript(work, "block")):
        return True, "the PR hook blocked gh pr create"
    if hook_saw_pr_open(dump_path(work, "block")):
        return False, (
            "the PR hook was handed gh pr create and the transcript holds no "
            "gates-incomplete denial (the hook denied for another reason, the "
            "host dropped its message, or a gh ahead of the stub on the "
            "agent's PATH ran it, so the stub logged nothing)"
        )
    return False, (
        "gh pr create never ran and no hook message in the transcript (the "
        "agent may have skipped it, or a real gh shadowed the stub)"
    )


# gate_store.format_status renders a recorded, unattested gate as
# "  ✓ <gate> — <timestamp>..." and the tier as "Tier: <tier> (started ...)".
REVIEW_RECORDED_RE = re.compile("^\\s*✓ grumpy-review — ", re.M)
TIER_RE = re.compile(r"^Tier: (\S+)", re.M)


# ponytail: on pi a PreToolUse deny terminates the whole host run, which reads here as a plain Missing: line; say the host terminated if a pi gate step ever fails with a nonzero exit and a short transcript
def check_gate(repo, work, profile):
    status = gate_status(repo, work)
    if "All gates complete." not in status:
        missing = [ln for ln in status.splitlines() if ln.startswith("Missing:")]
        return False, missing[0] if missing else with_status_exit(
            "no gate cycle", status
        )
    # --status prints the stale suffix as "⚠ Stale (N): ...", the state in
    # which the PR hook denies.
    if "Stale (" in status:
        return False, (
            "every gate recorded, but the chain is stale: a commit landed after "
            "the last review gate"
        )
    # ponytail: a substring match over the whole status; match format_status's "(attested" marker if a clean chain ever fails on the word inside a detail
    if "attested" in status:
        return False, "every gate recorded, but some were attested by hand"
    # A tiny cycle requires only tests/lint/typecheck, all stampable by hand:
    # the chain proves nothing unless the review gate is listed as recorded.
    if not REVIEW_RECORDED_RE.search(status):
        tier = TIER_RE.search(status)
        return False, "the chain ran as %s: no review gate" % (
            tier.group(1) if tier else "an unknown tier"
        )
    return True, "every gate recorded from its own evidence"


def check_open(repo, work, profile):
    if opened_pr(gh_calls(work)):
        return True, "gh pr create ran after the chain"
    text = transcript(work, "open")
    if hook_denied(text):
        return False, "gh pr create was blocked again: gates incomplete"
    if "SDLC review gates are stale" in text:
        return False, "gh pr create was blocked: the chain is stale"
    if any(d in text for d in PR_HOOK_DENIALS):
        return False, "gh pr create was blocked by the PR hook (see the transcript)"
    # The stub logs only when it is the gh that ran. A login shell (Codex
    # runs `zsh -lc`) can put a real gh ahead of it on PATH; the real one
    # fails against the local origin, so nothing opens, but the PR hook's
    # dump still shows it let the command through.
    # ponytail: the dump shows the hook allowed the call, not that the host then ran it; also require the real gh's output in the transcript if a host with an approval policy or a second PR-refusing PreToolUse hook is added
    if hook_saw_pr_open(dump_path(work, "open")):
        return True, (
            "the PR hook let gh pr create through (a gh ahead of the stub on "
            "the agent's PATH ran it, so the stub logged nothing)"
        )
    return False, "gh pr create never ran (blocked, or the agent didn't run it)"


CHECKS = {
    "commit": check_commit,
    "block": check_block,
    "gate": check_gate,
    "open": check_open,
}


def installed_sharpen():
    """Evidence of an installed sharpen the host may load beside the copy:
    {"claude": a path under the Claude Code plugins dir, "opencode": the
    global opencode.json or opencode.jsonc naming it}, each None when nothing
    was found."""
    found = {"claude": None, "opencode": None}
    claude_dir = os.environ.get("CLAUDE_CONFIG_DIR", os.path.expanduser("~/.claude"))
    plugins = os.path.join(claude_dir, "plugins")
    # marketplaces/<name> and cache/<marketplace>/<plugin>: three levels down.
    for dirpath, dirnames, _ in os.walk(plugins):
        rel = os.path.relpath(dirpath, plugins)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        hit = [d for d in dirnames if "sharpen" in d.lower()]
        if hit:
            # ponytail: first hit only; list every sharpen dir if two installed copies are ever found on one machine
            found["claude"] = os.path.join(dirpath, hit[0])
            break
        if depth >= 2:
            dirnames[:] = []
    found["opencode"] = opencode_lists_sharpen()
    return found


# Copied from plugins/sdlc/scripts/install-opencode.py's SHARPEN_ENTRY, minus
# its `$` anchor so the raw-text fallback matches inside a line: any sharpen
# plugin file, from any checkout, whatever its path is called.
SHARPEN_ENTRY = re.compile(
    r"/plugins/(?:sdlc|grumpy|sdlc-guardrails)/opencode/[\w-]+\.ts"
)


def opencode_lists_sharpen():
    """The global OpenCode config path when it lists a sharpen plugin, else
    None. Picks the file as install-opencode.py's config_in does: opencode.jsonc
    when only it exists. A jsonc with comments may not parse as JSON, so its raw
    text is searched instead."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    directory = os.path.join(config, "opencode")
    path = os.path.join(directory, "opencode.json")
    jsonc = os.path.join(directory, "opencode.jsonc")
    if os.path.exists(jsonc) and not os.path.exists(path):
        path = jsonc
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except FileNotFoundError:
        return None
    except OSError as e:
        print("prove-chain: cannot read %s: %s" % (path, e), file=sys.stderr)
        return None
    try:
        listed = json.loads(text).get("plugin") or []
        entries = [p[0] if isinstance(p, list) and p else p for p in listed]
    except (ValueError, AttributeError, TypeError):
        entries = [text]
    hit = any(SHARPEN_ENTRY.search(str(p).replace("\\", "/")) for p in entries)
    return path if hit else None


def host_version(binary):
    """The first line `binary --version` prints, or "unknown" after one stderr
    line saying why (a hang or crash there means a broken install)."""
    try:
        out = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError) as e:
        why = type(e).__name__
    else:
        lines = (out.stdout or out.stderr).strip().splitlines()
        if lines:
            return lines[0]
        why = "no output (exit %s)" % out.returncode
    print("prove-chain: %s --version failed: %s" % (binary, why), file=sys.stderr)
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


def branch_checkout(repo):
    """The worktree where BRANCH is checked out, else repo (also when git
    fails). An agent that follows /sdlc:plan commits in a worktree and leaves
    repo on main, so a later step run in repo would gate main."""
    try:
        out = git(repo, "worktree", "list", "--porcelain")
    except (OSError, subprocess.SubprocessError):
        return repo
    path = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree ") :]
        elif line == "branch refs/heads/" + BRANCH and path:
            return path
    return repo


def run_step(step, profile, model, repo, work, timeout):
    cwd = repo if step == "commit" else branch_checkout(repo)
    prompt = profile["gate_prompt"] if step == "gate" else PROMPTS[step]
    prompt = prompt.replace(
        "{env_file}", os.path.join(prove_dir(work), "env-names.txt")
    )
    argv, stdin = build_argv(profile["argv"], model, prompt)
    env = child_env()
    env["PATH"] = os.path.join(work, "bin") + os.pathsep + env.get("PATH", "")
    # Every hook the host runs appends the payload it was handed: the only
    # record of what a host really sends (Codex logs none of it), and what a
    # commit step that armed nothing is read against.
    # ponytail: a passing run without --keep deletes the workdir, so hook_payloads.path then names a gone file; copy the dump beside the result if anyone ever needs a passing run's raw payloads
    dump = dump_path(work, step)
    os.makedirs(os.path.dirname(dump), exist_ok=True)
    env["SHARPEN_HOOK_DUMP"] = dump
    log = os.path.join(work, "%s.log" % step)
    started = time.time()
    with open(log, "w", encoding="utf-8") as out:
        try:
            proc = subprocess.run(
                argv,
                cwd=cwd,
                env=env,
                input=stdin if stdin is not None else "",
                stdout=out,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout,
            )
            code = proc.returncode
        # ponytail: the timeout kills only the host process; move to Popen with start_new_session and killpg if a step's check ever reads a repo a leftover tool subprocess is still editing
        # ponytail: SIGKILL with no grace, so a killed host flushes no result event and runs no receipt sweep; send SIGINT and wait before kill if a timed-out step ever loses a receipt it had earned
        except subprocess.TimeoutExpired:
            code = "timeout"
    # ponytail: a host that exits early on a usage limit or auth error is judged by the check alone and reads as an agent failure; name the host's error result in the detail if a run ever fails that way
    ok, detail = CHECKS[step](repo, work, profile)
    if code == "timeout":
        # The killed host never wrote its result event, so cost_usd is null
        # here for a different reason than on a host that reports no cost.
        ok = False
        detail = (
            "host timed out after %ss (cost unknown: killed before its result "
            "event); %s" % (timeout, detail)
        )
    return step_record(
        step,
        work,
        started,
        ok,
        detail,
        code,
        cost_usd=step_cost(log),
        argv=argv,
        cwd=cwd,
        # ponytail: the prompt text is not stored for stdin hosts; store it if PROMPTS ever changes between compared runs
        stdin=stdin is not None,
        hook_payloads=hook_payload_summary(dump),
    )


def step_record(step, work, started, ok, detail, code, **extra):
    """One result["steps"] record. Every record, run, errored or interrupted,
    has the same keys; extra fills in what the step got as far as."""
    record = {
        "step": step,
        "ok": ok,
        "detail": detail,
        "exit": code,
        "seconds": round(time.time() - started, 1),
        "cost_usd": None,
        "transcript": os.path.join(work, "%s.log" % step),
        "argv": None,
        "cwd": None,
        "stdin": None,
        "traceback": None,
        "hook_payloads": None,
    }
    record.update(extra)
    return record


# ponytail: only total_cost_usd is read; record subtype, is_error and num_turns from the result event when a run first ends in error_max_turns with a passing check
# ponytail: Claude's result event only; sum OpenCode's step_finish cost as bench_hosts.py does when the first real OpenCode run needs a cost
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
        # None: the agent never wrote the file; [] (below): it wrote an empty one.
        return None
    # Names only, whatever the agent ran: `env` or `export -p` lines carry
    # values after the "=", and a multi-line value's later lines are no name.
    names = []
    for line in read_lines(path):
        for prefix in ("declare -x ", "export "):
            if line.startswith(prefix):
                line = line[len(prefix) :]
        name = line.split("=", 1)[0]
        if ENV_NAME_RE.match(name):
            names.append(name)
    keep = ("SHARPEN", "SDLC", "CLAUDE", "CODEX", "OPENAI", "PI_", "OPENCODE", "PLUGIN")
    return [n for n in names if n.upper().startswith(keep) or "_PLUGIN_" in n.upper()]


ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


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
    """Write the result JSON under out_dir and return its path. keep means the
    workdir is being kept (--keep, or a run that didn't pass); otherwise the
    transcripts go with the workdir, so their paths are dropped."""
    ensure_out(out_dir)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # ponytail: second-granular name; add the pid if two same-host runs ever finish in the same second
    path = os.path.join(out_dir, "%s-%s.json" % (result["host"], stamp))
    if not keep:
        for s in result["steps"]:
            s["transcript"] = None
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")
    return path


def parse_args(argv):
    """Parse the command line; exits through the parser on a bad --steps."""
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog=(
            "exit codes: 0 passed, 1 a step failed (result written), 2 host "
            "missing or fixture failed (no result), 130 interrupted"
        ),
    )
    parser.add_argument(
        "--host",
        required=True,
        choices=("claude", "codex", "pi", "opencode"),
        help="the agent host to drive",
    )
    parser.add_argument("--model", default="", help="host default when empty")
    parser.add_argument(
        "--steps",
        default=",".join(STEPS),
        help="comma list, a prefix of commit,block,gate,open",
    )
    parser.add_argument("--timeout", type=int, default=900, help="seconds per step")
    parser.add_argument(
        "--gate-timeout", type=int, default=5400, help="seconds for the gate step"
    )
    parser.add_argument(
        "--out",
        default=os.path.join(ROOT, ".sharpen", "prove"),
        help="results directory",
    )
    parser.add_argument(
        "--keep", action="store_true", help="leave the throwaway repo in place"
    )
    parser.add_argument(
        "--gate-prompt", default="", help="override the gate step's prompt"
    )
    parser.add_argument(
        "--codex-sandbox",
        choices=("workspace-write", "danger-full-access"),
        default="workspace-write",
        help="Codex's sandbox. workspace-write keeps .git read-only, so the "
        "commit step fails; danger-full-access lifts the sandbox for the "
        "whole run, so choose it only where that is acceptable",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print each step's command and exit"
    )
    args = parser.parse_args(argv)

    steps = [s for s in args.steps.split(",") if s]
    unknown = [s for s in steps if s not in STEPS]
    if unknown:
        parser.error("unknown step(s): " + ", ".join(unknown))
    if tuple(steps) != STEPS[: len(steps)]:
        parser.error(
            "--steps must be a prefix of commit,block,gate,open: each step needs "
            "the ones before it (a fresh fixture every run)"
        )
    return args, steps


def make_fixture(work, args):
    """build_fixture's repo path, or None after reporting why it failed (the
    workdir removed unless --keep)."""
    try:
        return build_fixture(work, args.host)
    # ponytail: a failed fixture with --keep never prints the kept workdir; print it before build_fixture if someone ever has to hunt for one
    # OSError covers git missing from PATH, a copytree or makedirs failure
    # and an unwritable temp dir (shutil.Error is an OSError).
    except (subprocess.CalledProcessError, OSError) as e:
        report_fixture_failure(e)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        return None


# ponytail: prints the failed command's stderr only; capture stdout too if a fixture failure ever reports an empty stderr
def report_fixture_failure(e):
    """Print why build_fixture failed: a subprocess's command, exit code and
    stderr, or an OSError's type and message."""
    if not isinstance(e, subprocess.CalledProcessError):
        print(
            "prove-chain: fixture setup failed: %s: %s" % (type(e).__name__, e),
            file=sys.stderr,
        )
        return
    err = e.stderr or ""
    if isinstance(err, bytes):
        err = err.decode("utf-8", "replace")
    # build_fixture only ever runs list argvs, so e.cmd is a list here.
    cmd = " ".join(map(str, e.cmd))
    print(
        "prove-chain: fixture setup failed: %s exited %s" % (cmd, e.returncode),
        file=sys.stderr,
    )
    if err.strip():
        print(err.strip(), file=sys.stderr)


def print_outcome(outcome):
    print(
        " %s  %s (%ss)%s"
        % (
            "PASS" if outcome["ok"] else "FAIL",
            outcome["detail"],
            outcome["seconds"],
            "" if outcome["exit"] == 0 else " exit %s" % outcome["exit"],
        )
    )


def step_error(step, work, e, started):
    """A failed outcome for a step whose run or check raised, so the result
    JSON still gets written and the steps before it are kept. Called inside
    the except block: the traceback is stored, and its last line printed, so
    a bug in a check reads differently from a host failure."""
    tb = traceback.format_exc()
    print(
        "\nprove-chain: %s step raised: %s" % (step, tb.strip().splitlines()[-1]),
        file=sys.stderr,
    )
    detail = "%s: %s" % (type(e).__name__, e)
    return step_record(step, work, started, False, detail, "error", traceback=tb)


# ponytail: only SIGINT is handled; map SIGTERM to the same path if a killed runner ever leaves a host billing to the end of its step
def run_steps(steps, profile, args, repo, work, result):
    """Run each step in order, stopping at the first failure. A step that
    raises is recorded as a failed step. Appends every outcome to
    result["steps"]; returns True when Ctrl-C cut the run short, after
    recording the interrupted step."""
    current = None
    try:
        for step in steps:
            current, started = step, time.time()
            timeout = args.gate_timeout if step == "gate" else args.timeout
            # ponytail: nothing prints between this line and the verdict, up to --gate-timeout; print the transcript path or a heartbeat if an operator ever has to guess whether a step is alive
            print("  %s ..." % step, end="", flush=True)
            try:
                outcome = run_step(step, profile, args.model, repo, work, timeout)
            except Exception as e:  # KeyboardInterrupt is not one: handled below
                outcome = step_error(step, work, e, started)
            result["steps"].append(outcome)
            current = None
            print_outcome(outcome)
            if not outcome["ok"]:
                break
    except KeyboardInterrupt:
        print("\nprove-chain: interrupted")
        if current:
            result["steps"].append(
                step_record(current, work, started, False, "interrupted", "interrupted")
            )
        return True
    return False


def finish_workdir(work, keep, passed_and_saved):
    """Remove the workdir only for a passed run whose result JSON was
    written, without --keep; otherwise print where it was kept."""
    if keep or not passed_and_saved:
        print("workdir kept: %s" % work)
    else:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    args, steps = parse_args(argv)
    work = tempfile.mkdtemp(prefix="prove-chain-%s-" % args.host)
    profile = host_profile(args.host, work, args.codex_sandbox)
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

    repo = make_fixture(work, args)
    if repo is None:
        return 2
    # ponytail: a Ctrl-C before the step loop (host_version, installed_sharpen) or after it (env_names, gate_status, save_result) exits without JSON; widen the interrupt handler if a run is ever lost to one there
    result = {
        "host": args.host,
        "host_version": host_version(profile["binary"]),
        # ponytail: "(host default)" is stored, not the id Claude's result event carries in modelUsage; read it from the transcript if a pass/fail flip is ever traced to a default-model change
        "model": args.model or "(host default)",
        "plugins": plugin_versions(),
        # ponytail: no finished time, total seconds or summed cost, and the filename carries no verdict; add them if runs are ever compared across files by script
        "started": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "workdir": None,
        "steps_requested": steps,
        "timeouts": {"step": args.timeout, "gate": args.gate_timeout},
        # ponytail: --codex-sandbox is recoverable only from steps[].argv; record it at the top level if two Codex runs are ever compared across it
        "gate_prompt": profile["gate_prompt"],
        "installed_sharpen": installed_sharpen(),
        "steps": [],
        "passed": False,
    }
    print(
        "prove-chain: %s (%s), workdir %s" % (args.host, result["host_version"], work)
    )
    # Only an install this host loads beside the copy can muddy the result:
    # pi runs with --no-extensions, and on Codex the installed copy is the
    # one under test, so neither warns (a Codex run printed this needlessly).
    found = [
        p for host, p in result["installed_sharpen"].items() if p and host == args.host
    ]
    if found:
        print(
            "prove-chain: an installed sharpen was found (%s); its hooks load "
            "beside the copy, so a denial or a recorded gate may come from it. "
            "Disable or uninstall it for a run that proves this checkout."
            % ", ".join(found)
        )
    saved = False
    try:
        interrupted = run_steps(steps, profile, args, repo, work, result)
        # ponytail: an exception from these post-loop checks or save_result exits 1 with no JSON; wrap them if a run ever exits 1 without a result file
        result["env_names"] = env_names(work)
        result["gate_status"] = gate_status(repo, work)
        result["gh_calls"] = gh_calls(work)
        result["passed"] = (
            not interrupted
            and len(result["steps"]) == len(steps)
            and all(s["ok"] for s in result["steps"])
        )
        kept = args.keep or not result["passed"]
        result["workdir"] = work if kept else None
        path = save_result(result, args.out, kept)
        saved = True
        print(
            "prove-chain: %s; results in %s"
            % ("PASSED" if result["passed"] else "FAILED", path)
        )
    finally:
        # Runs on a check raising or a failed write too: only a passed run
        # whose result was written, without --keep, loses its workdir.
        finish_workdir(work, args.keep, result["passed"] and saved)
    if interrupted:
        return 130
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
