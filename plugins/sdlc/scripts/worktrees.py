#!/usr/bin/env python3
"""List this repo's linked worktrees with their pull requests, and remove the
finished ones.

  worktrees.py [--root DIR]                 list, change nothing
  worktrees.py --clean [--delete-ignored]   remove the finished ones

Finished means GitHub says the branch's PR merged, the PR contains every commit
in the worktree, and nothing here would be lost: no uncommitted or untracked
file, and no gitignored file that the main checkout doesn't have the same copy
of. Gitignored folders (`node_modules/`, `.sharpen/`) don't count: they are
installs and reports. Everything else is listed with the reason it stays.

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
GH_TIMEOUT = 15
NOTE_TIMEOUT = 4  # a session is waiting; hooks.json allows 10


class Unknown(Exception):
    """PR state could not be read; the text says why."""


def _git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace"
    )


def linked(root):
    """(main checkout, [linked worktree]) as `git worktree list` has them."""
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
    """The repo's PRs matching `query`, newest first, through `gh`."""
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
    return json.loads(r.stdout)


def _contains(pr, head, root, fetch):
    """Whether the PR's last commit is `head` or has it as an ancestor; None
    when that commit isn't here to compare."""
    last = pr["head"]["sha"]
    if last == head:
        return True
    if _git("cat-file", "-e", f"{last}^{{commit}}", cwd=root).returncode:
        # GitHub's "Update branch" adds a commit nobody pulled.
        ref = f"refs/pull/{pr['number']}/head"
        if not fetch or _git("fetch", "-q", "origin", ref, cwd=root).returncode:
            return None
    return _git("merge-base", "--is-ancestor", head, last, cwd=root).returncode == 0


def pr_reason(wt, prs, root, fetch=True):
    """(merged PR number, None) when the worktree's work is all in a merged PR,
    else (None, why it isn't)."""
    if any(p["state"] == "open" for p in prs):
        number = next(p["number"] for p in prs if p["state"] == "open")
        return None, f"PR #{number} is open"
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
    return None, f"PR #{number} merged, but there are commits here it doesn't have"


def _age(root, sha):
    r = _git("log", "-1", "--format=%ct", sha, cwd=root)
    days = int((time.time() - int(r.stdout or time.time())) // 86400)
    return "today" if days < 1 else f"{days} day{'s' if days > 1 else ''} ago"


def local_reason(wt, root, delete_ignored=False):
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
    here = os.path.realpath(os.getcwd())
    if os.path.commonpath([here, os.path.realpath(path)]) == os.path.realpath(path):
        return "this session is in it"
    status = _git("status", "--porcelain", "-z", "--ignored", cwd=path)
    if status.returncode:
        return f"git can't read it: {status.stderr.strip()}"
    entries = [e for e in status.stdout.split("\0") if e]
    if any(not e.startswith("!! ") for e in entries):
        return "uncommitted changes"
    only_here = [f for f in (e[3:] for e in entries) if not _same(f, path, root)]
    if only_here and not delete_ignored:
        return f"gitignored files that exist only here: {', '.join(only_here)}"
    return None


def _same(name, path, root):
    """Whether losing gitignored `name` loses nothing: a folder, or a file the
    main checkout has the same copy of."""
    if name.endswith("/"):
        return True
    try:
        return filecmp.cmp(
            os.path.join(path, name), os.path.join(root, name), shallow=False
        )
    except OSError:
        return False


def judge(wt, root, delete_ignored=False):
    """(merged PR number or None, why it stays or None)."""
    kept = local_reason(wt, root, delete_ignored)
    if not wt["branch"] or "prunable" in wt:
        return None, kept
    try:
        # The query is one branch's PRs, so an old one is still found.
        query = f"state=all&head={{owner}}:{quote(wt['branch'], safe='')}"
        number, why = pr_reason(wt, pulls(query, root, GH_TIMEOUT), root)
    except Unknown as e:
        number, why = None, f"PR state unknown: {e}"
    return number, "; ".join(filter(None, [why, kept])) or None


def remove(wt, root):
    """Remove a finished worktree and its branch. Returns what happened."""
    path, branch, head = wt["worktree"], wt["branch"], wt["HEAD"]
    r = _git("worktree", "remove", path, cwd=root)
    if r.returncode:
        return False, f"git kept it: {r.stderr.strip()}"
    # Another session may have committed to the branch since the listing.
    if _git("rev-parse", f"refs/heads/{branch}", cwd=root).stdout.strip() != head:
        return True, f"kept branch {branch}, which moved meanwhile"
    r = _git("branch", "-D", branch, cwd=root)
    if r.returncode:
        return True, f"kept branch {branch}: {r.stderr.strip()}"
    return True, f"deleted branch {branch} (was {head[:12]})"


def report(root, clean, delete_ignored):
    root, wts = linked(root)
    if not wts:
        print("No linked worktrees.")
        return 0
    with ThreadPoolExecutor(8) as pool:
        verdicts = list(pool.map(lambda w: judge(w, root, delete_ignored), wts))
    failed = 0
    finished = [(w, n) for w, (n, why) in zip(wts, verdicts) if not why]
    if finished:
        print("Removed:" if clean else "Finished, nothing here to lose:")
    for wt, number in finished:
        line = f"  {wt['worktree']}  ({wt['branch']}, PR #{number} merged)"
        if clean:
            ok, what = remove(wt, root)
            failed += not ok
            line += f": {what}"
        print(line)
    if len(finished) < len(wts):
        print("Kept:" if clean else "Staying:")
    for wt, (_, why) in zip(wts, verdicts):
        if why:
            print(f"  {wt['worktree']}  ({wt['branch'] or wt['HEAD'][:12]}): {why}")
    return 1 if failed else 0


def leftovers(root):
    """The finished worktrees, from one API call: the 100 PRs closed or updated
    last, which is where a leftover is. For a session waiting to start."""
    root, wts = linked(root)
    wts = [w for w in wts if not local_reason(w, root)]
    if not wts:
        return []
    recent = pulls("state=closed&sort=updated&direction=desc", root, NOTE_TIMEOUT)
    return [w for w in wts if pr_reason(w, _of(w, recent), root, fetch=False)[0]]


def _of(wt, prs):
    return [p for p in prs if p["head"]["ref"] == wt["branch"]]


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
