#!/usr/bin/env python3
"""List this repo's linked worktrees with their pull requests, and remove the
finished ones.

  worktrees.py [--root DIR]                 list, change nothing
  worktrees.py --clean [--delete-ignored]   remove the finished ones

Finished means GitHub says the branch's PR merged, the worktree is at one of that
PR's commits, no running process is in it, and nothing in it would be lost: no
uncommitted, untracked or hidden (skip-worktree) edit, no other worktree, and no
gitignored file that the main checkout doesn't have the same copy of. What does
go with it: gitignored folders (`node_modules/`), folders that ignore themselves
(`.venv/`, sharpen's reports), links, and the files in JUNK. Everything else is
listed with the reason it stays.

Merged is read from the PR, never from git ancestry: a worktree opened a minute
ago has no commits of its own, which looks the same as merged.

`--clean` uses `git worktree remove` without `--force`, so git's own refusals
hold, then deletes the local branch and prints the commit it pointed at.

worktree-note.py uses `leftovers` for its session-start line.

The PR state comes from `gh`. Without it nothing counts as finished. Pure stdlib.
"""

import argparse
import filecmp
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import default_branch as db

# A PR from one of these merging doesn't mean the branch is done.
LONG_LIVED = ("develop", "development", "dev", "staging", "production", "release")
JUNK = (".DS_Store", ".pyc")
GH_TIMEOUT = 15
NOTE_TIMEOUT = 4  # a session is waiting; hooks.json allows 10


class Unknown(Exception):
    """PR state could not be read; the text says why."""


def _git(*args, cwd, **kw):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace", **kw
    )


def linked(root):
    """(main checkout, [linked worktree]) as `git worktree list` has them."""
    if not os.path.isdir(root):
        raise SystemExit(f"worktrees: no such directory: {root}")
    r = _git("worktree", "list", "--porcelain", cwd=root)
    if r.returncode:
        raise SystemExit(f"worktrees: {r.stderr.strip()}")
    found = []
    for block in r.stdout.strip().split("\n\n"):
        fields = dict(
            (line.split(" ", 1) + [""])[:2] for line in block.splitlines() if line
        )
        fields["branch"] = fields.get("branch", "").replace("refs/heads/", "", 1)
        found.append(fields)
    return found[0]["worktree"], found[1:]


def pulls(query, root, timeout):
    """The repo's PRs matching `query`, through `gh`."""
    # {owner} and {repo} are filled in by gh from the repo's remote.
    path = f"repos/{{owner}}/{{repo}}/pulls?per_page=100&{query}"
    try:
        r = subprocess.run(
            ["gh", "api", path],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise Unknown("gh is not installed") from None
    except subprocess.TimeoutExpired:
        raise Unknown("gh timed out") from None
    if r.returncode:
        raise Unknown((r.stderr.strip() or "gh failed").splitlines()[0])
    try:
        found = json.loads(r.stdout)
    except ValueError:
        found = None
    if not isinstance(found, list):
        raise Unknown("gh answered with something other than a list of PRs")
    return found


def recent_pulls(root, timeout):
    """The 100 PRs updated last, whoever's fork they came from."""
    return pulls("state=all&sort=updated&direction=desc", root, timeout)


def branch_pulls(branch, recent, root):
    """Every PR of `branch`: the recent ones, and older ones from this repo."""
    # %3A: gh would fill in `:branch` or `:repo` at the start of a branch name.
    older = f"state=all&head={{owner}}%3A{quote(branch, safe='')}"
    by_number = {p["number"]: p for p in pulls(older, root, GH_TIMEOUT) + recent}
    return of_branch(branch, by_number.values())


def of_branch(branch, prs):
    """GitHub drops a `head` filter it can't read and answers with every PR, so
    the name is always checked here."""
    return [p for p in prs if p["head"]["ref"] == branch]


def _contains(pr, head, root, fetch):
    """Whether `head` is one of the PR's own commits; None when the PR's last
    commit isn't here to compare."""
    last = pr["head"]["sha"]
    if last == head:
        return True
    if _git("cat-file", "-e", f"{last}^{{commit}}", cwd=root).returncode:
        # GitHub's "Update branch" adds a commit nobody pulled.
        if not fetch or not _fetch(f"refs/pull/{pr['number']}/head", root):
            return None

    def before(sha):
        return _git("merge-base", "--is-ancestor", head, sha, cwd=root).returncode

    # A commit the base already had is not the PR's: a new worktree on a reused
    # branch name sits on one.
    return before(last) == 0 and before(pr["base"]["sha"]) == 1


def _fetch(ref, root):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    kw = {"env": env, "stdin": subprocess.DEVNULL, "timeout": GH_TIMEOUT}
    try:
        return _git("fetch", "-q", "origin", ref, cwd=root, **kw).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def pr_reason(wt, prs, root, fetch=True):
    """(merged PR number, None) when the worktree's work is all in a merged PR,
    else (None, why it isn't)."""
    still_open = next((p for p in prs if p["state"] == "open"), None)
    if still_open:
        return None, f"PR #{still_open['number']} is open"
    merged = [p for p in prs if p.get("merged_at")]
    if not merged:
        what = f"PR #{prs[0]['number']} was closed unmerged" if prs else "no PR"
        return None, f"{what}, last commit {_age(root, wt['HEAD'])}"
    held = [_contains(p, wt["HEAD"], root, fetch) for p in merged]
    if True in held:
        return merged[held.index(True)]["number"], None
    number = merged[0]["number"]
    if None in held:
        return None, f"PR #{number} merged, but its last commit can't be fetched"
    return None, f"PR #{number} merged, but it doesn't have this worktree's commit"


def _age(root, sha):
    r = _git("log", "-1", "--format=%ct", sha, cwd=root)
    days = int((time.time() - int(r.stdout or time.time())) // 86400)
    return "today" if days < 1 else f"{days} day{'s' if days > 1 else ''} ago"


def _inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def running_dirs():
    """The directory each running process is in, where the OS says: /proc, or
    `lsof` on macOS. Another agent's session or a dev server shows up here."""
    if os.path.isdir("/proc/self"):
        found = []
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                found.append(os.readlink(f"/proc/{pid}/cwd"))
            except OSError:  # ended, or another user's
                continue
        return found
    try:
        r = subprocess.run(
            ["lsof", "-a", "-d", "cwd", "-Fn"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line[1:] for line in r.stdout.splitlines() if line.startswith("n")]


def local_reason(wt, root, wts, busy, delete_ignored=False):
    """Why the worktree must stay whatever its PR says, or None."""
    path, branch = wt["worktree"], wt["branch"]
    if "prunable" in wt:
        return "its folder is gone; `git worktree prune` clears the entry"
    if "locked" in wt:
        return "locked" + (f": {wt['locked']}" if wt["locked"] else "")
    if not branch:
        return "not on a branch"
    if branch in LONG_LIVED or branch in db.names(cwd=root):
        return "a long-lived branch"
    if any(w is not wt and _inside(w["worktree"], path) for w in wts):
        return "another worktree is inside it"
    if _inside(os.getcwd(), path):
        return "this session is in it"
    if any(_inside(d, path) for d in busy):
        return "a running process is in it"
    return _content_reason(path, root, delete_ignored)


def _content_reason(path, root, delete_ignored):
    """What only this folder has, or None."""
    # Both spelled out: a user's status.showUntrackedFiles=no would hide files,
    # and plain --ignored calls an untracked folder of ignored files ignored.
    flags = ("--untracked-files=all", "--ignored=matching")
    status = _git("status", "--porcelain", "-z", *flags, cwd=path)
    files = _git("ls-files", "-v", "-z", cwd=path)
    for r in (status, files):
        if r.returncode:
            return f"git can't read it: {r.stderr.strip()}"
    entries = [e for e in status.stdout.split("\0") if e]
    if any(not e.startswith("!! ") for e in entries):
        return "uncommitted changes"
    # `S` is skip-worktree and lowercase assume-unchanged: git status says
    # nothing about edits to these. A sparse checkout's `S` files aren't here.
    hidden = [
        e[2:]
        for e in files.stdout.split("\0")
        if e and (e[0] == "S" or e[0].islower())
        if os.path.lexists(os.path.join(path, e[2:]))
    ]
    if hidden:
        return f"files git was told not to watch: {_some(hidden)}"
    only_here = _only_here([e[3:] for e in entries], path, root)
    if only_here and not delete_ignored:
        return f"gitignored files that exist only here: {_some(only_here)}"
    return None


def _some(names):
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def _only_here(names, path, root):
    """The gitignored `names` that removing the worktree would lose."""
    # A folder whose own .gitignore is ignored hides itself: sharpen's reports,
    # `.venv`, `.pytest_cache`.
    own = tuple(n[: -len(".gitignore")] for n in names if n.endswith("/.gitignore"))
    return [
        n
        for n in names
        if not (own and n.startswith(own))
        and not n.endswith(JUNK)
        and not _replaceable(n, path, root)
    ]


def _replaceable(name, path, root):
    """An ignored folder (an install, a build), unless it is or directly holds a
    git repo; a link; or a file the main checkout has the same copy of."""
    here = os.path.join(path, name)
    if os.path.islink(here):
        return True
    try:
        if name.endswith("/"):
            folders = [here, *(e.path for e in os.scandir(here))]
            return not any(os.path.lexists(os.path.join(f, ".git")) for f in folders)
        return filecmp.cmp(here, os.path.join(root, name), shallow=False)
    except OSError:
        return False


def judge(wt, root, wts, busy, recent, delete_ignored=False):
    """(merged PR number or None, why it stays or None)."""
    kept = local_reason(wt, root, wts, busy, delete_ignored)
    if not wt["branch"] or "prunable" in wt:
        return None, kept
    try:
        if isinstance(recent, Unknown):
            raise recent
        number, why = pr_reason(wt, branch_pulls(wt["branch"], recent, root), root)
    except Unknown as e:
        number, why = None, f"PR state unknown: {e}"
    return number, "; ".join(filter(None, [why, kept])) or None


def remove(wt, root):
    """Remove a finished worktree and its branch: (whether it went, what else
    happened)."""
    path, branch, head = wt["worktree"], wt["branch"], wt["HEAD"]
    # git checks for changes again, and must see what _content_reason saw.
    look = ("-c", "status.showUntrackedFiles=all")
    r = _git(*look, "worktree", "remove", path, cwd=root)
    if r.returncode:
        return False, f"git refused: {r.stderr.strip()}"
    return True, _delete_branch(branch, head, root)


def _delete_branch(branch, head, root):
    # Another session may have committed to the branch since the listing.
    if _git("rev-parse", f"refs/heads/{branch}", cwd=root).stdout.strip() != head:
        return f"kept branch {branch}, which moved meanwhile"
    r = _git("branch", "-D", branch, cwd=root)
    if r.returncode:
        return f"kept branch {branch}: {r.stderr.strip()}"
    return f"deleted branch {branch} (was {head[:12]})"


def report(root, clean, delete_ignored):
    root, wts = linked(root)
    if not wts:
        print("No linked worktrees.")
        return 0
    busy = running_dirs()
    try:
        recent = recent_pulls(root, GH_TIMEOUT)
    except Unknown as e:
        recent = e
    with ThreadPoolExecutor(8) as pool:
        verdicts = list(
            pool.map(lambda w: judge(w, root, wts, busy, recent, delete_ignored), wts)
        )
    gone, stay, refused = [], [], 0
    for wt, (number, why) in zip(wts, verdicts):
        name = f"  {wt['worktree']}  ({wt['branch'] or wt['HEAD'][:12]}"
        if why:
            stay.append(f"{name}): {why}")
            continue
        went, what = remove(wt, root) if clean else (True, "")
        refused += not went
        tail = f": {what}" if what else ""
        (gone if went else stay).append(f"{name}, PR #{number} merged){tail}")
    if gone:
        print(
            "Removed:" if clean else "Finished, nothing here to lose:", *gone, sep="\n"
        )
    if stay:
        print("Kept:" if clean else "Staying:", *stay, sep="\n")
    return 1 if refused else 0


def leftovers(root):
    """The finished worktrees, from one API call: the 100 PRs updated last,
    which is where a leftover is. For a session waiting to start."""
    root, wts = linked(root)
    busy = running_dirs() if wts else []
    clean = [w for w in wts if not local_reason(w, root, wts, busy)]
    if not clean:
        return []
    recent = recent_pulls(root, NOTE_TIMEOUT)

    def finished(wt):
        return pr_reason(wt, of_branch(wt["branch"], recent), root, fetch=False)[0]

    return [w for w in clean if finished(w)]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", default=".")
    p.add_argument("--clean", action="store_true", help="remove the finished ones")
    p.add_argument(
        "--delete-ignored",
        action="store_true",
        help="with --clean, also when gitignored files exist only there",
    )
    args = p.parse_args(argv)
    return report(args.root, args.clean, args.delete_ignored)


if __name__ == "__main__":
    sys.exit(main())
