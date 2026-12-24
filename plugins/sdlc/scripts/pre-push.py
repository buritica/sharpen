#!/usr/bin/env python3
"""
git pre-push hook: the host-agnostic floor under the PR gate.

The PreToolUse hooks see a PR being opened only when an agent host runs it
through a tool they can read (pr_paths.py). They never see `make pr`, a script,
a user's gh alias, `curl`, or a person who pushes and then opens the PR in the
browser. Instructions-only hosts (Gemini, Cursor, Copilot) have no hooks at
all; this reaches them only where the sdlc scripts are installed on the machine
and the shim is in the repo (say, by a Claude Code, Codex or pi session), since
`npx skills add` ships no scripts. A push is the one step every one of those paths shares, so this checks the
same thing the PR hook checks, for each branch being pushed: every gate the
cycle requires is recorded, and the review gates are not stale for the commit
being pushed (gate_receipts.stale_skill_gates, the same rule enforce uses).

For unfinished gates it warns by default and blocks only when asked, because a
cycle arms on a branch's first commit and the gates finish at the end: a
blocking default would stop nearly every mid-work push. Mode, from `git config sharpen.prePush`:

    warn   (default) print what is missing, let the push through
    block  refuse the push until the gates are done
    off    say nothing

`SDLC_ALLOW_PUSH=1 git push` lets one push through in block mode. That is the
escape hatch, not `--no-verify`, which /sdlc:ship forbids.

Separately, and off by default, `git config sharpen.protectDefaultBranch true`
makes this refuse a push that updates or deletes the remote's default branch,
whatever the mode and whether or not a cycle exists: work committed on the
default branch never arms a cycle, so nothing else here would see it.
`install-pre-push.py --protect on` sets it and installs this hook. It covers
main, master and the default this clone recorded for the remote
(default_branch.py). git names the exact refs being pushed, so `git push`, `git
push origin HEAD` and a linked worktree are all covered, on every host and for
a person at a terminal. Creating the branch on an empty remote is allowed, and
SDLC_ALLOW_PUSH=1 lets one push through.

Opt-in like the PR gate: a branch with no cycle is not checked. Failures in
this script fail open with a message, so a broken hook never wedges a push.
That holds in block mode too: a corrupt gate store, or an unexpected error
here, lets the push through with a message rather than refusing it. That is
deliberate, and unlike enforce-sdlc-gates.py, which fails closed on the same
store; the PR hook is still the gate where a tool hook can see the PR.

Installed by install-pre-push.py as a shim in the repo's common hooks dir.
Pure stdlib. @fires-on git pre-push, @blocking (block mode, or
a push to a protected default branch)
"""

import os
import subprocess
import sys

import default_branch as db
import gate_base as gb
import gate_receipts as rc
import gate_store as gs

MODES = ("warn", "block", "off")


def mode(cwd=None):
    try:
        value = gs._git("config", "--get", "sharpen.prePush", cwd=cwd).lower()
    except (OSError, subprocess.CalledProcessError):
        return "warn"
    return value if value in MODES else "warn"


def protected_push(lines, remote=None, cwd=None):
    """(branch, whether the push deletes it) for the protected branch this push
    would change, or None. A zero remote sha means the branch doesn't exist
    there yet: the first push. A push to `.` moves a local branch and reaches
    no remote."""
    if remote == "." or not db.protected(cwd):
        return None
    names = db.names(remote, cwd)
    for line in lines:
        parts = line.split()
        if len(parts) != 4 or not parts[3].strip("0"):
            continue
        ref = parts[2]
        if ref.startswith("refs/heads/") and ref[len("refs/heads/") :] in names:
            return ref[len("refs/heads/") :], not parts[1].strip("0")
    return None


def unrecorded_note(lines, remote=None, cwd=None):
    """What to say when protection is on, this push changes a branch the remote
    already has, and this clone never recorded which one is the default, so the
    guard can't tell whether that was it. "" otherwise."""
    if remote == "." or not db.protected(cwd):
        return ""
    if db.recorded(remote or "origin", cwd) or db.recorded("origin", cwd):
        return ""
    refs = [p[2] for p in map(str.split, lines) if len(p) == 4 and p[3].strip("0")]
    branches = [r[len("refs/heads/") :] for r in refs if r.startswith("refs/heads/")]
    if not branches:
        return ""
    return (
        f"[sdlc] pre-push: can't tell whether {', '.join(branches)} is the remote's "
        "default branch, so it was not protected. Record the default once: git "
        "remote set-head <remote> -a\n"
    )


def protected_message(branch, deletes=False):
    what = f'to delete "{branch}"' if deletes else f'to push to "{branch}"'
    advice = (
        ""
        if deletes
        else "Move the work to a feature branch and open a PR: git switch -c "
        "feature/<name>, then git push -u origin HEAD.\n"
    )
    return (
        f"[sdlc] pre-push: refusing {what}, a protected branch in this repo.\n"
        f"{advice}"
        "To push anyway, once: SDLC_ALLOW_PUSH=1 git push. To stop protecting "
        f"it: git config {db.KEY} false"
    )


def pushed_branches(lines, cwd=None):
    """(branch, local sha) for each branch update on stdin. Deletes (a zero
    local sha) and non-branch refs (tags) are not PRs.

    `git push origin HEAD` (how /sdlc:ship pushes), `HEAD:x` and a sha
    refspec report the local ref as the literal `HEAD` or the sha, not
    `refs/heads/*`. Those resolve to the checked-out branch when it is at the
    pushed sha, else to the branch name of the remote ref, which is the
    branch a PR would be opened from."""
    out = []
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref = parts[0], parts[1], parts[2]
        if local_sha.strip("0") == "":
            continue
        if local_ref.startswith("refs/heads/"):
            out.append((local_ref[len("refs/heads/") :], local_sha))
        elif not local_ref.startswith("refs/"):
            branch = _branch_for_head(local_sha, cwd)
            if not branch and remote_ref.startswith("refs/heads/"):
                branch = remote_ref[len("refs/heads/") :]
            if branch:
                out.append((branch, local_sha))
    return out


def _branch_for_head(sha, cwd=None):
    """The checked-out branch, when it points at `sha`; else None."""
    try:
        branch = gs._git("symbolic-ref", "--short", "-q", "HEAD", cwd=cwd)
        at = gs._git("rev-parse", f"refs/heads/{branch}", cwd=cwd)
    except (OSError, subprocess.CalledProcessError):
        return None
    return branch if branch and at == sha else None


def problems(data, branch, sha):
    """Why `branch` at `sha` isn't ready for a PR, or None. Same checks, same
    order, as enforce-sdlc-gates: missing gates first, then stale ones."""
    bd = data.get(branch)
    if not bd:
        return None
    missing = gs.missing_gates(bd)
    if missing:
        return (
            f'gates incomplete for "{branch}" (tier "{bd.get("tier")}"): '
            f"missing {', '.join(missing)}."
        )
    stale = rc.stale_skill_gates(bd, sha)
    if stale:
        return rc.stale_message(bd, branch, stale)
    return None


def check(lines, cwd=None):
    """-> (exit code, message or None)."""
    m = mode(cwd)
    if m == "off":
        return 0, None
    branches = pushed_branches(lines, cwd)
    if not branches:
        return 0, None
    path = gs.default_store_path(cwd=cwd)
    for b, _ in branches:  # a docs-only tiny cycle owes a review (sharpen#110)
        gb.require_docs_review(path, b, cwd=cwd)
    data = gs.load_store(path)
    found = [p for b, sha in branches if (p := problems(data, b, sha))]
    if not found:
        return 0, None
    body = "\n".join(f"  - {p}" for p in found)
    if m == "block" and os.environ.get("SDLC_ALLOW_PUSH") != "1":
        return 1, (
            "[sdlc] pre-push: refusing the push.\n"
            f"{body}\n"
            "Run /sdlc:gate to finish the chain. To push anyway (a backup, "
            "not a PR): SDLC_ALLOW_PUSH=1 git push. To warn instead of "
            "block: git config sharpen.prePush warn"
        )
    return 0, (
        "[sdlc] pre-push: pushing, but this branch is not ready for a PR.\n"
        f"{body}\n"
        "Run /sdlc:gate before opening one. (git config sharpen.prePush block "
        "makes this refuse the push; off silences it.)"
    )


def main():
    # Bytes, decoded leniently: a ref name that isn't UTF-8 must not crash the
    # hook, which would refuse the push.
    lines = sys.stdin.buffer.read().decode("utf-8", "replace").splitlines()
    remote = sys.argv[1] if len(sys.argv) > 1 else None
    # Its own try, before the gate check: a gate store that can't be read, or
    # sharpen.prePush off, must not turn the default-branch guard off.
    try:
        found = protected_push(lines, remote)
        if found and os.environ.get("SDLC_ALLOW_PUSH") != "1":
            sys.stderr.write(protected_message(*found) + "\n")
            return 1
        if found:
            # Said every time, so a variable exported for good is noticed.
            sys.stderr.write(
                f'[sdlc] pre-push: "{found[0]}" is protected; letting this push '
                "through because SDLC_ALLOW_PUSH=1.\n"
            )
        else:
            sys.stderr.write(unrecorded_note(lines, remote))
    except Exception as e:  # never wedge a push on our own bug
        sys.stderr.write(
            f"[sdlc] pre-push: default branch not checked, so this push "
            f"is not guarded: {e}\n"
        )
    try:
        code, message = check(lines)
    except gs.StoreCorruptError as e:
        code, message = 0, f"[sdlc] pre-push: gate store unreadable ({e}); not checked."
    except Exception as e:  # never wedge a push on our own bug
        code, message = 0, f"[sdlc] pre-push: unexpected error, not checked: {e}"
    if message:
        sys.stderr.write(message + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
