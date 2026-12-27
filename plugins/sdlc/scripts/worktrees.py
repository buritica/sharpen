#!/usr/bin/env python3
"""List this repo's linked worktrees with their pull requests, and remove the
finished ones.

  worktrees.py [--root DIR]                 list, change nothing
  worktrees.py --clean [--delete-ignored]   remove the finished ones

Finished means GitHub says the branch's PR merged, the worktree is at one of that
PR's commits, no running process is in it, and nothing in it would be lost: no
uncommitted, untracked or hidden (skip-worktree) edit, no other worktree or git
repo, and no gitignored file that the main checkout doesn't have the same copy of. What does
go with it: gitignored folders (`node_modules/`), folders that ignore themselves
(`.venv/`, sharpen's reports), links, and the files in JUNK. A gitignored folder
that the main checkout lacks is named. Everything else is listed with the reason
it stays.

Merged is read from the PR, never from git ancestry: a worktree opened a minute
ago has no commits of its own, which looks the same as merged.

`--clean` uses `git worktree remove` without `--force`, so git's own refusals
hold, then deletes the local branch. It looks again right before each removal,
and prints the branch and its commit first, so a run cut short still says them.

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
JUNK = (
    *(".DS_Store", ".pyc", ".tsbuildinfo", "next-env.d.ts"),
    *(".coverage", ".eslintcache", ".stylelintcache"),
)
GH_TIMEOUT = 15
# A session is waiting for these two; hooks.json allows 10.
NOTE_TIMEOUT = 4
LSOF_TIMEOUT = 4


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
    last, base = pr["head"]["sha"], pr["base"]["sha"]
    if last == head:
        return True
    # GitHub's "Update branch" adds a commit nobody pulled, on a base nobody
    # pulled either.
    for sha, ref in ((last, f"refs/pull/{pr['number']}/head"), (base, base)):
        if _git("cat-file", "-e", f"{sha}^{{commit}}", cwd=root).returncode:
            if not fetch or not _fetch(ref, root):
                return None

    def before(sha):
        return _git("merge-base", "--is-ancestor", head, sha, cwd=root).returncode

    # A commit the base already had is not the PR's: a new worktree on a reused
    # branch name sits on one.
    return before(last) == 0 and before(base) == 1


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
        what = f"PR #{prs[0]['number']} was closed unmerged" if prs else "no PR found"
        return None, f"{what}, last commit {_age(root, wt['HEAD'])}"
    held = [_contains(p, wt["HEAD"], root, fetch) for p in merged]
    if True in held:
        return merged[held.index(True)]["number"], None
    number = merged[0]["number"]
    if None in held:
        return None, f"PR #{number} merged, but its commits can't be fetched"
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
    `lsof` on macOS; None when it can't say. Another agent's session or a dev
    server shows up here."""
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
            timeout=LSOF_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    # This process has a directory too, so an empty answer is a failed one.
    return [line[1:] for line in r.stdout.splitlines() if line.startswith("n")] or None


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
    if any(w["worktree"] != path and _inside(w["worktree"], path) for w in wts):
        return "another worktree is inside it"
    if _inside(os.getcwd(), path):
        return "this session is in it"
    if busy is None:
        return "can't tell whether a running process is in it (lsof failed)"
    if any(_inside(d, path) for d in busy):
        return "a running process is in it"
    git_dir = _git("rev-parse", "--absolute-git-dir", cwd=path).stdout.strip()
    if os.path.isdir(os.path.join(git_dir, "modules")):
        return "it has submodules, and git won't remove those without --force"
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
    hidden = _unwatched(files.stdout, path)
    if hidden:
        return f"files git was told not to watch: {_some(hidden)}"
    names = _shown([e[3:] for e in entries])
    repos = [n for n in names if _holds_repo(os.path.join(path, n))]
    if repos:
        return f"a git repo in a gitignored folder: {_some(repos)}"
    only_here = [n for n in names if n[-1] != "/" and not _replaceable(n, path, root)]
    if only_here and not delete_ignored:
        return f"gitignored files that exist only here: {_some(only_here)}"
    return None


def _unwatched(ls_files, path):
    """Files git status says nothing about when they're edited: `S` is
    skip-worktree, lowercase assume-unchanged. A sparse checkout's `S` files
    aren't here."""
    return [
        e[2:]
        for e in ls_files.split("\0")
        if e and (e[0] == "S" or e[0].islower())
        if os.path.lexists(os.path.join(path, e[2:]))
    ]


def _some(names):
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def _shown(names):
    """The gitignored `names` worth a mention."""
    # A folder whose own .gitignore is ignored hides itself: sharpen's reports,
    # `.venv`, `.pytest_cache`.
    own = tuple(n[: -len(".gitignore")] for n in names if n.endswith("/.gitignore"))
    return [
        n for n in names if not (own and n.startswith(own)) and not n.endswith(JUNK)
    ]


def _holds_repo(folder):
    """Whether an ignored folder is, or directly holds, a git repo."""
    if not folder.endswith("/") or os.path.islink(folder[:-1]):
        return False
    try:
        folders = [folder, *(e.path for e in os.scandir(folder))]
    except OSError:  # can't look: assume it does
        return True
    return any(os.path.lexists(os.path.join(f, ".git")) for f in folders)


def _replaceable(name, path, root):
    """An ignored link, or a file the main checkout has the same copy of."""
    here = os.path.join(path, name)
    try:
        return os.path.islink(here) or filecmp.cmp(
            here, os.path.join(root, name), shallow=False
        )
    except OSError:
        return False


def _folders_only_here(path, root):
    """Ignored folders that go with the worktree and that the main checkout
    lacks: a build, or data someone wants."""
    r = _git("status", "--porcelain", "-z", "--ignored=matching", cwd=path)
    names = _shown([e[3:] for e in r.stdout.split("\0") if e.startswith("!! ")])
    return [
        n
        for n in names
        if n.endswith("/") and not os.path.lexists(os.path.join(root, n))
    ]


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


def remove(wt, root, delete_ignored):
    """Remove a finished worktree and its branch: (whether it failed, what
    happened)."""
    path, branch, head = wt["worktree"], wt["branch"], wt["HEAD"]

    def listed():
        wts = linked(root)[1]
        return wts if any(w["worktree"] == path for w in wts) else None

    wts = listed()
    if wts is None:
        return False, "already gone, another run removed it"
    # Minutes may have passed since the listing, and git's own check knows
    # nothing of processes or ignored files.
    kept = local_reason(wt, root, wts, running_dirs(), delete_ignored)
    if kept:
        return False, f"kept: {kept}"
    # git checks for changes again, and must see what _content_reason saw.
    look = ("-c", "status.showUntrackedFiles=all")
    r = _git(*look, "worktree", "remove", path, cwd=root)
    if r.returncode and listed():
        return True, f"kept, git refused: {r.stderr.strip()}"
    if r.returncode and os.path.lexists(path):
        what = f"half removed, delete the folder by hand: {r.stderr.strip()}"
        return True, f"{what}; {_delete_branch(branch, head, root)}"
    return False, f"removed; {_delete_branch(branch, head, root)}"


def _delete_branch(branch, head, root):
    # Another session may have committed to the branch since the listing.
    if _git("rev-parse", f"refs/heads/{branch}", cwd=root).stdout.strip() != head:
        return f"kept branch {branch}, which moved meanwhile"
    r = _git("branch", "-D", branch, cwd=root)
    if r.returncode:
        return f"kept branch {branch}: {r.stderr.strip()}"
    return f"deleted branch {branch}"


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
    done = [(w, number) for w, (number, why) in zip(wts, verdicts) if not why]
    stay = [(w, why) for w, (_, why) in zip(wts, verdicts) if why]
    failed = 0
    if done:
        print("Removing:" if clean else "Finished:")
    for wt, number in done:
        folders = _folders_only_here(wt["worktree"], root)
        also = f"; gitignored folders only here: {_some(folders)}" if folders else ""
        at = f"{wt['branch']} at {wt['HEAD'][:12]}, PR #{number} merged"
        # Flushed first: this is what brings the branch back.
        print(f"  {wt['worktree']}  ({at}{also})", end="", flush=True)
        if clean:
            error, what = remove(wt, root, delete_ignored)
            failed += error
            print(f": {what}", end="")
        print(flush=True)
    if stay:
        print("Kept:" if clean else "Staying:")
    for wt, why in stay:
        print(f"  {wt['worktree']}  ({wt['branch'] or wt['HEAD'][:12]}): {why}")
    return 1 if failed else 0


def leftovers(root):
    """The finished worktrees, from one API call: the 100 PRs updated last,
    which is where a leftover is. For a session waiting to start."""
    root, wts = linked(root)
    busy = running_dirs() if wts else []
    with ThreadPoolExecutor(8) as pool:
        kept = list(pool.map(lambda w: local_reason(w, root, wts, busy), wts))
    clean = [w for w, why in zip(wts, kept) if not why]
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
