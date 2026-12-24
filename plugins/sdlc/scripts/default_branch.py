#!/usr/bin/env python3
"""The opt-in default-branch guard's setting, and which branches it covers.

Shared by pre-push.py, which refuses the push, and install-pre-push.py, which
turns the guard on and names what it covers, so the two can't disagree.

Pure stdlib.
"""

import subprocess

import gate_store as gs

KEY = "sharpen.protectDefaultBranch"
COMMON = ("main", "master")


def protected(cwd=None):
    """Whether this repo opted in. An unset key is False; a value git can't
    read as a boolean raises ValueError, so callers can say so."""
    try:
        return gs._git("config", "--bool", "--get", KEY, cwd=cwd) == "true"
    except subprocess.CalledProcessError as e:
        if e.returncode == 1:  # not set
            return False
        raise ValueError(f"{KEY} is not true or false") from e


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
