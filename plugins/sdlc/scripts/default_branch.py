#!/usr/bin/env python3
"""The opt-in default-branch guard's setting, and which branches it covers.

Shared by pre-push.py, which refuses the push, install-pre-push.py, which turns
the guard on and names what it covers, and the gate scripts, which say when a
repo lost the protection the removed sdlc-guardrails plugin gave it.
worktree-guard.py reads its own setting through `config_flag`, and the default
branch through `recorded`.

Pure stdlib.
"""

import json
import os
import subprocess

import gate_store as gs

KEY = "sharpen.protectDefaultBranch"
COMMON = ("main", "master")


def config_flag(key, cwd=None, default=False):
    """Whether git config `key` is on. An unset key is `default`; a value git
    can't read as a boolean raises ValueError, so callers can say so."""
    try:
        return gs._git("config", "--bool", "--get", key, cwd=cwd) == "true"
    except subprocess.CalledProcessError as e:
        if e.returncode == 1:  # not set
            return default
        raise ValueError(f"git can't read {key} as true or false") from e


def protected(cwd=None):
    """Whether this repo opted in. Raises as `config_flag` does."""
    return config_flag(KEY, cwd)


def recorded(remote, cwd=None):
    """The default branch this clone recorded for `remote` (its
    refs/remotes/<remote>/HEAD), or None. `git clone` records it; `git remote
    add` may not, and a rename on the remote leaves it stale until
    `git remote set-head <remote> -a`."""
    prefix = f"refs/remotes/{remote}/"
    try:
        ref = gs._git("symbolic-ref", "-q", prefix + "HEAD", cwd=cwd)
    except (OSError, subprocess.CalledProcessError):
        return None
    return ref[len(prefix) :] if ref.startswith(prefix) else None


def names(remote=None, cwd=None):
    """Branches the guard covers on `remote`: main and master always, so a
    missing or stale record still leaves the usual names covered, plus the
    recorded default (origin's when `remote` has none, as for a push by URL)."""
    found = recorded(remote or "origin", cwd) or recorded("origin", cwd)
    return COMMON if found in (None, *COMMON) else (*COMMON, found)


def leftover_note(cwd=None):
    """A line for a repo sdlc-guardrails protected and nothing protects now, or
    "". That plugin is gone (sdlc 4.38) and only its config file remains, so
    without this its users would find out from a push that landed. Never
    raises: a note must not break a gate or a hook."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    path = os.path.join(base, "sdlc-guardrails.json")
    try:
        with open(path) as f:
            cfg = json.load(f)
        root = os.path.realpath(gs._git("rev-parse", "--show-toplevel", cwd=cwd))
        listed = {
            key: {os.path.realpath(os.path.expanduser(p)) for p in cfg.get(key) or []}
            for key in ("protectedRepos", "unprotectedRepos")
        }
        was = root not in listed["unprotectedRepos"] and (
            root in listed["protectedRepos"] or cfg.get("protectMainDefault")
        )
        if not was or configured(cwd):
            return ""
    except Exception:  # noqa: BLE001 - no file, no repo, or not ours to judge
        return ""
    script = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "install-pre-push.py"
    )
    return (
        "NOTE sdlc-guardrails protected this repo's default branch, but that plugin "
        "is gone and nothing does now. To refuse pushes to it: python3 "
        f"{script} --protect on (or off, to drop this note)"
    )


def configured(cwd=None):
    """Whether the setting has any value here, on or off."""
    try:
        gs._git("config", "--get", KEY, cwd=cwd)
        return True
    except subprocess.CalledProcessError:
        return False
