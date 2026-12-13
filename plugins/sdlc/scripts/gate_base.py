#!/usr/bin/env python3
"""Which base a branch's review round covers, for stacked branches.

On a stack (main <- A <- B <- C), diffing C against origin/main reviews every
layer below it: the passes re-review A and B, a fix pass edits their code, the
round counter counts their lines as C's growth, and a carry over a restack
compares patches that include them. This module resolves one base for the
whole gate chain, and every consumer uses it: the grumpy passes (through
`.sharpen/sdlc/<branch>/base.json`), `--carry`, the round counter, auto-init's
tier pick and `--status`.

Resolution order, first hit wins:

  config    `git config branch.<branch>.sdlcBase <branch>`, set with
            `record-gate.py --set-base <branch>`, a local or remote branch
            name (`--set-base auto` unsets it)
  pr        the open PR's base branch, from `gh pr view`, when the host has
            `gh` and the caller allows a network call (never from a hook)
  upstream  the branch's upstream when it is a local branch
            (`git branch --set-upstream-to=<parent>`); a remote-tracking
            upstream is never taken, it may be the branch's own pushed copy
  default   the default branch (origin/HEAD, origin/main, origin/master,
            main, master)

The base commit is the merge-base of that ref and the branch head.

Host-neutral: stdlib, git, and optionally `gh`.
"""

import json
import os
import shutil
import subprocess
import tempfile

import gate_convergence as gc
import gate_store as gs
from artifact_dirs import LEGACY_SDLC_ROOT, SDLC_ROOT, ensure_self_ignored

# Allowlist, not a denylist: an unrecognized extension (or none at all) is
# NOT docs. See auto-init's _pick_tier — under-classifying silently skips gates 2-6,
# over-classifying is one `--init tiny` away from being right, so ties go to
# the bigger tier.
DOCS_EXTENSIONS = {
    ".md",
    ".mdx",
    ".txt",
    ".rst",
    ".adoc",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    # NOT .svg: unlike the raster formats above, SVG is XML and can carry
    # <script>/event-handler payloads — a "docs-only" diff whose only file is
    # a crafted .svg would otherwise skip the review gate for exactly the
    # kind of content that needs it.
    ".ico",
    ".webp",
    ".pdf",
}
DOCS_BASENAMES = {"LICENSE", "NOTICE", "CHANGELOG", "COPYING"}


def is_docs_path(path):
    """True for a file a docs-only diff may hold: a docs, text or raster
    asset extension, or a LICENSE/NOTICE/CHANGELOG/COPYING basename."""
    base = os.path.basename(path)
    if base in DOCS_BASENAMES:
        return True
    _, ext = os.path.splitext(path)
    return ext.lower() in DOCS_EXTENSIONS


def docs_only(base_commit, head, cwd=None, empty=False):
    """True when every file changed from `base_commit` to `head` is docs. A
    git failure is never docs-only; an empty diff is `empty`."""
    if not (base_commit and head):
        return empty
    # ponytail: borrows gc._run for its None-on-failure (_git folds it into ""); give gate_base its own if gc._run's return contract changes
    out = gc._run(["diff", "--name-only", f"{base_commit}..{head}"], cwd=cwd)
    if out is None:
        return False
    paths = [p for p in out.decode(errors="replace").splitlines() if p]
    if not paths:
        return empty
    return all(is_docs_path(p) for p in paths)


def require_docs_review(path, branch, cwd=None):
    """True when `branch`'s tiny cycle requires one docs review, marking it
    first if its committed diff from the cycle's base is docs only
    (sharpen#110). Every path that can finish a tiny cycle calls this:
    `--record`, a recorded review (`--verify`, the sweep, the Skill hook) and
    the PR hook, so recording the vacuous gates before the docs commit cannot
    skip the review. git runs before update_store takes the lock."""
    bd = gs.load_store(path).get(branch)
    if not isinstance(bd, dict) or bd.get("tier") != "tiny":
        return False
    if bd.get(gs.DOCS_REVIEW_KEY):
        return True
    # ponytail: a cycle with no stored base (armed before 4.17) is never marked; resolve a base here if one is reported still in flight
    base = (bd.get(gc.BASE_KEY) or {}).get("commit")
    head = _git(["rev-parse", "--verify", "-q", f"refs/heads/{branch}"], cwd)
    if not docs_only(base, head, cwd=cwd):
        return False

    def mark(data):
        entry = data.get(branch)
        if isinstance(entry, dict) and entry.get("tier") == "tiny":
            entry[gs.DOCS_REVIEW_KEY] = True

    gs.update_store(path, mark)
    return True


CONFIG_KEY = "sdlcBase"
BASE_FILE = "base.json"
GH_TIMEOUT = 10

SOURCES = {
    "config": "set with --set-base",
    "pr": "the open PR's base branch",
    "upstream": "the branch's upstream",
    "default": "the default branch",
}


def _git(args, cwd=None):
    out = gc._run(args, cwd=cwd)
    return out.decode(errors="replace").strip() if out else ""


def _exists(ref, cwd=None):
    return bool(_git(["rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], cwd))


def configured(branch, cwd=None):
    return _git(["config", "--get", f"branch.{branch}.{CONFIG_KEY}"], cwd) or None


def set_configured(branch, ref, cwd=None):
    """Set (or with ref None, unset) the explicit base. Returns an error
    string or None."""
    if ref is None:
        rc, _, _ = gc._git(
            ["config", "--unset", f"branch.{branch}.{CONFIG_KEY}"], cwd=cwd
        )
        return None if rc in (0, 5) else "git could not unset the base"
    # Pin a branch by name, never an expression that moves with HEAD
    # (`HEAD`, `HEAD~2`, `@{u}` is stored as the branch it names), and never
    # the branch itself: a base at HEAD measures an empty patch.
    full = _git(["rev-parse", "--symbolic-full-name", ref], cwd)
    if not full and gc._git(["check-ref-format", "--branch", ref], cwd=cwd)[0] == 0:
        # A parent that exists here only as a remote-tracking branch
        # (`origin/<ref>`), with no local branch of that name. A plain branch
        # name only: `x~1` or `x^{commit}` must not slip through here.
        for remote in _git(["remote"], cwd).split():
            candidate = f"refs/remotes/{remote}/{ref}"
            if _exists(candidate, cwd):
                full = candidate
                break
    if not full.startswith(("refs/heads/", "refs/remotes/")) or not _exists(full, cwd):
        return f'"{ref}" is not a local or remote branch here'
    own_remote = full.startswith("refs/remotes/") and (full.split("/", 3)[-1] == branch)
    if full == f"refs/heads/{branch}" or own_remote:
        return f'"{ref}" is the branch itself; name its parent branch'
    ref = _git(["rev-parse", "--abbrev-ref", full], cwd) or ref
    rc, _, _ = gc._git(["config", f"branch.{branch}.{CONFIG_KEY}", ref], cwd=cwd)
    return None if rc == 0 else "git could not set the base"


def _pr_base(branch, cwd=None):
    if not shutil.which("gh"):
        return None
    try:
        proc = subprocess.run(
            ["gh", "pr", "view", branch, "--json", "baseRefName,state"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
        )
        info = json.loads(proc.stdout) if proc.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    name = info.get("baseRefName") if info.get("state") == "OPEN" else None
    if not name:
        return None
    for ref in (f"origin/{name}", name):
        if _exists(ref, cwd):
            return ref
    return None


def _upstream(branch, cwd=None):
    """A local upstream branch (`git branch --set-upstream-to=<parent>`), or
    None. A remote-tracking upstream is never taken as the parent: after a
    rename or `push -u origin HEAD:other` it is the branch's own pushed copy,
    and taking it would scope the review (and auto-init's tier pick) to the
    unpushed commits. A remote parent comes from --set-base or the PR."""
    up = _git(["rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}"], cwd)
    if not up or up == branch:
        return None
    if _git(["config", "--get", f"branch.{branch}.remote"], cwd) != ".":
        return None
    return up if _exists(up, cwd) else None


def _default(cwd=None):
    for ref in gc.default_branch_candidates(cwd):
        if _exists(ref, cwd):
            return ref
    return None


def resolve(branch, cwd=None, use_host=False):
    """{"ref", "source", "why"} for `branch`, or None when nothing resolves.
    `use_host` allows the `gh` lookup; hooks leave it off."""
    ref = configured(branch, cwd)
    if ref and _exists(ref, cwd):
        return {"ref": ref, "source": "config", "why": SOURCES["config"]}
    if use_host:
        ref = _pr_base(branch, cwd)
        if ref:
            return {"ref": ref, "source": "pr", "why": SOURCES["pr"]}
    ref = _upstream(branch, cwd)
    if ref:
        return {"ref": ref, "source": "upstream", "why": SOURCES["upstream"]}
    ref = _default(cwd)
    if ref:
        return {"ref": ref, "source": "default", "why": SOURCES["default"]}
    return None


def base_commit(ref, head, cwd=None):
    """The merge-base of `ref` and `head`, or None."""
    if not (ref and head):
        return None
    return _git(["merge-base", ref, head], cwd) or None


def describe(base):
    """One status line for a stored base, or None."""
    if not isinstance(base, dict) or not base.get("ref"):
        return None
    commit = str(base.get("commit") or "")[:12]
    at = f" at {commit}" if commit else ""
    return f"Base: {base['ref']}{at} ({base.get('why') or base.get('source')})"


def worktree_of(branch, cwd=None):
    """The root of the worktree that has `branch` checked out, else the
    caller's own worktree root."""
    out = _git(["worktree", "list", "--porcelain"], cwd)
    root = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            root = line[len("worktree ") :]
        elif line == f"branch refs/heads/{branch}" and root:
            return root
    return _git(["rev-parse", "--show-toplevel"], cwd) or None


def write_base_file(branch, base, cwd=None):
    """Write `.sharpen/sdlc/<branch>/base.json` (gitignored, and the folder
    ignores itself) for the grumpy passes, or remove a stale one when no base
    resolves (`base` None), so the passes never read a base the cycle no
    longer has.

    A legacy `.claude/sdlc/<branch>/base.json` (sdlc before 4.21) is removed
    on every call, never refreshed: grumpy 2.11 to 2.14 read only that file,
    and grumpy 2.15 falls back to it, so a copy left behind after a restack
    would hand either one a stale base. Without it they resolve the base on
    their own (`branch.<b>.sdlcBase`, the PR base, the upstream, then the
    default branch). Removing it is a plain unlink, not a file-tool write.

    Returns None, or a one-line warning for the caller to print."""
    root = worktree_of(branch, cwd)
    if not root:
        return None
    directory = os.path.join(root, *SDLC_ROOT, branch)
    path = os.path.join(directory, BASE_FILE)
    legacy = os.path.join(root, *LEGACY_SDLC_ROOT, branch, BASE_FILE)
    stale = [legacy] if isinstance(base, dict) else [legacy, path]
    for p in stale:
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass
        except OSError as e:
            return f"could not remove the stale {p} ({e})"
    if not isinstance(base, dict):
        return None
    tmp = None
    try:
        os.makedirs(directory, exist_ok=True)
        ensure_self_ignored(os.path.join(root, *SDLC_ROOT))
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".base.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(base, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return None
    except OSError as e:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
        return (
            f"could not write {path} ({e}): grumpy passes will resolve the "
            "base on their own (branch.<b>.sdlcBase, the PR base, the "
            "upstream, then the default branch) and may review the layers below"
        )


def snapshot(branch, head, cwd=None, use_host=False):
    """The base record a cycle stores: resolve() plus the base commit."""
    base = resolve(branch, cwd, use_host)
    if not base:
        return None
    base["commit"] = base_commit(base["ref"], head, cwd)
    return base
