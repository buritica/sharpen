#!/usr/bin/env python3
"""Scoring grumpy's fix pass for scripts/bench-grumpy.py.

A fix case seeds a review report and is scored on the repo the run leaves:
its `checks` must pass, its `guards` must keep passing, and it may change only
the files `allowed` names. Validating a fix case's key and running its scripts
live here; running the host stays in bench-grumpy.py. Pure stdlib.
"""

import contextlib
import fnmatch
import os
import shutil
import signal
import site
import subprocess
import sys
import tempfile

from bench_hosts import GRUMPY

CASES_DIR = os.path.join(GRUMPY, "tests", "bench")
FIX_TIMEOUT = 120


def _validate_fix(key, case):
    """A fix case needs a review to start from and checks to score with; a
    finding case must not carry a `fix` block it would never use."""
    spec = key.get("fix")
    if "fix" not in key["passes"]:
        if spec is not None:
            raise ValueError(f'{case}: a `fix` block needs "fix" in passes')
        return
    if set(key["passes"]) != {"fix"}:
        raise ValueError(f"{case}: a fix case runs the fix pass only")
    if not isinstance(spec, dict) or not spec.get("checks"):
        raise ValueError(f"{case}: a fix case needs `fix.checks`")
    if not key.get("artifacts"):
        raise ValueError(f"{case}: a fix case needs a report under `artifacts`")
    ids = []
    for group in ("checks", "guards"):
        for t in spec.get(group, []):
            if not t.get("id") or not t.get("script"):
                raise ValueError(f"{case}: every fix.{group} entry needs id and script")
            ids.append(t["id"])
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"{case}: duplicate fix ids {dupes}")
    for field in ("allowed", "requires"):
        if not isinstance(spec.get(field, []), list):
            raise ValueError(f"{case}: fix.{field} must be a list")


def _check_fix_scripts(key, case, cases_dir):
    """Every check and guard script a fix case names exists in its folder: a
    typo would otherwise exit 2 on every run and read as unfixed or broken."""
    spec = key.get("fix") or {}
    for group in ("checks", "guards"):
        for t in spec.get(group, []):
            if not os.path.isfile(os.path.join(cases_dir, case, t["script"])):
                raise ValueError(f"{case}: fix.{group} script {t['script']} not found")


def _git_out(repo, *args):
    """Run git in a fixture repo and return its stdout. Isolated from the
    user's global and system git config (hooksPath, templates, signing), so a
    personal pre-commit hook never runs here."""
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    proc = subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, env=env
    )
    if proc.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}"
        )
    return proc.stdout


@contextlib.contextmanager
def script_env():
    """The environment every check, guard and the `requires` preflight run
    in, so the preflight sees the modules the scripts will. PYTHON* variables
    that change how the interpreter behaves are dropped (PYTHONPATH is kept,
    and PYTHONUSERBASE pinned to the bench's, so a --user install stays
    visible). HOME and XDG_CONFIG_HOME point at a scratch dir removed on exit:
    agent-edited code never writes the runner's real config."""
    home = tempfile.mkdtemp(prefix="fix-bench-home-")
    try:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("PYTHON") or k == "PYTHONPATH"
        }
        env["PYTHONUSERBASE"] = os.environ.get("PYTHONUSERBASE") or site.getuserbase()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["HOME"] = home
        env["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
        yield env
    finally:
        shutil.rmtree(home, ignore_errors=True)


def missing_modules(modules):
    """The modules in `modules` a check script could not import: find_spec
    run in a child with the scripts' own environment."""
    if not modules:
        return []
    code = (
        "import importlib.util, sys\n"
        "for m in sys.argv[1:]:\n"
        "    if importlib.util.find_spec(m) is None:\n"
        "        print(m)\n"
    )
    with script_env() as env:
        proc = subprocess.run(
            [sys.executable, "-c", code, *sorted(modules)],
            capture_output=True,
            text=True,
            env=env,
            cwd=env["HOME"],
        )
    if proc.returncode:
        return sorted(modules)
    return sorted(proc.stdout.split())


def run_script(script, repo, timeout=FIX_TIMEOUT):
    """Run one check or guard script from the case folder with the fixture
    repo as its working directory, in `script_env`. Returns (passed, last
    lines of output). The script is never copied into the repo. It runs in
    its own session, so a timeout kills what it spawned (pytest) too."""
    with script_env() as env:
        proc = subprocess.Popen(
            [sys.executable, script],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            try:
                proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                pass
            return False, f"timed out after {timeout}s"
    tail = "\n".join((stdout + stderr).strip().splitlines()[-5:])
    return proc.returncode == 0, tail


def changed_files(repo, start):
    """Files the run changed since `start`, committed or not, new ones
    included. .sharpen/ is ignored in the fixture, so reports don't count."""
    tracked = _git_out(repo, "diff", "--name-only", "-z", start).split("\0")
    new = _git_out(repo, "ls-files", "-z", "--others", "--exclude-standard")
    return sorted((set(tracked) | set(new.split("\0"))) - {""})


def score_fix(key, case, repo, start, cases_dir=CASES_DIR):
    """Score a fix run by running the case's scripts against what it left.

    recall is the share of `checks` that pass (each fails on `after/` and
    passes once its finding is fixed); `noise_blocking` counts `guards` that
    broke (behavior the fix must keep); `collateral` lists changed files
    outside `allowed` (glob patterns; default: the files the branch already
    changed). The
    other fields mirror a findings score so summaries and compare read it."""
    spec = key["fix"]
    base = os.path.join(cases_dir, case)
    # Before the scripts run, so a file a check or guard leaves in the repo
    # is never charged to the fix as collateral.
    changed = changed_files(repo, start)
    out = {}
    fixed, unfixed = [], []
    for t in spec["checks"]:
        ok, tail = run_script(os.path.join(base, t["script"]), repo)
        (fixed if ok else unfixed).append(t["id"])
        out[t["id"]] = tail
    broken = []
    for t in spec.get("guards", []):
        ok, tail = run_script(os.path.join(base, t["script"]), repo)
        if not ok:
            broken.append(t["id"])
        out[t["id"]] = tail
    allowed = spec.get("allowed") or [
        f
        for f in _git_out(repo, "diff", "--name-only", "-z", "main", start).split("\0")
        if f
    ]
    collateral = [
        f for f in changed if not any(fnmatch.fnmatchcase(f, a) for a in allowed)
    ]
    total = len(spec["checks"])
    return {
        "recall": len(fixed) / total,
        "precision": None,
        "findings": total,
        "blocking": 0,
        "noise": len(collateral),
        "duplicates": 0,
        "unlocated": 0,
        "noise_blocking": len(broken),
        "overrated": [],
        "underrated": [],
        "hits": fixed,
        "misses": unfixed,
        "present": [],
        "noise_text": collateral,
        "assigned": [],
        "broken": broken,
        "collateral": collateral,
        "changed": changed,
        "outputs": out,
        "clean": not unfixed and not broken and not collateral,
    }
