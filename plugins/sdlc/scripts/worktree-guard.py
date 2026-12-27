#!/usr/bin/env python3
"""
PreToolUse hook: keep agent work out of the main checkout.

Opt-in: `git config sharpen.requireWorktree true`. With it on, an agent's file
edit or `git commit` in the repo's main checkout is denied, and the reason says
how to open a linked worktree. The person's own edits and commits never pass
through an agent hook, so they are untouched.

git config is per clone, so a fresh clone (a cloud session's container, CI) has
the setting off unless someone turns it on there.

What it lets through, always:
  - anything in a linked worktree, or outside a git repo;
  - a gitignored file (local settings, `.sharpen/` artifacts, scratch output);
  - a commit in a directory the same command creates, because `git worktree add
    X && cd X && git commit` is the flow it asks for, and X isn't there when
    this runs;
  - a repo with no commits yet, which no worktree can be opened from.

A commit whose directory the command text can't say (`cd "$DIR"`) is let
through with a notice.

A file written through the shell (`sed -i`, a redirect) is not seen here; the
commit block is what catches that work. A git alias for commit isn't seen either.
Like the other gates this stops an
agent forgetting the process, not one working around it.

Input is any host's payload: a shell tool, or an edit tool naming its file as
`file_path`, `notebook_path`, `filePath` or `path`, or carrying an apply_patch
body in `command` or `patchText`. A setting or repo git can't read, or a bug
here, allows the call with a notice (docs/hosts.md, "When a hook can't run").

Pure stdlib. @fires-on Bash, Monitor and file-edit tools, @blocking
"""

import os
import re
import shlex
import subprocess
import sys

import default_branch as db
import hook_out as ho
import shell_parse as sp

KEY = "sharpen.requireWorktree"
PATH_KEYS = ("file_path", "notebook_path", "filePath", "path")
PATCH_KEYS = ("command", "patchText")
# Files in the git dir that say an operation is unfinished, and its command.
IN_PROGRESS = {
    "MERGE_HEAD": "merge",
    "CHERRY_PICK_HEAD": "cherry-pick",
    "REVERT_HEAD": "revert",
    "rebase-merge": "rebase",
    "rebase-apply": "rebase",
}
CREATES = ("git worktree add", "git clone", "git init", "gh repo clone")
_PATCH_FILE = re.compile(
    r"^\s*\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", re.MULTILINE
)


def _run(*args, cwd):
    # LC_ALL=C: main_checkout reads git's error text.
    env = dict(os.environ, LC_ALL="C")
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True
    )


def main_checkout(cwd):
    """The root of the main checkout `cwd` is in, or None in a linked worktree,
    inside `.git`, or outside a repo. A submodule is judged by the repo that
    holds it: it has no linked worktree of its own to move to."""
    # One call, because this runs on every edit. The superproject line is only
    # printed in a submodule.
    flags = (
        "--show-toplevel --git-dir --git-common-dir --show-superproject-working-tree"
    )
    r = _run("rev-parse", *flags.split(), cwd=cwd)
    if r.returncode:
        # In no repo, or in one's `.git`. Anything else ("dubious ownership")
        # is a repo the guard can't judge, and main() says so.
        if re.search("not a git repository|run in a work tree", r.stderr):
            return None
        raise ValueError(f"git can't read the repo: {r.stderr.strip()}")
    top, git_dir, common, *parent = r.stdout.splitlines()
    if parent:
        return main_checkout(parent[0])
    same = os.path.realpath(os.path.join(cwd, git_dir)) == os.path.realpath(
        os.path.join(cwd, common)
    )
    return top if same else None


def ignored(path, cwd):
    """Whether git ignores `path`. A tracked file never counts as ignored."""
    return _run("check-ignore", "-q", "--", path, cwd=cwd).returncode == 0


def guarded(cwd):
    """The main checkout `cwd` is in when it requires worktrees and has a commit
    to open one from, else None."""
    top = main_checkout(cwd)
    if not top or not db.config_flag(KEY, top):
        return None
    return top if _exists("HEAD", top) else None


def _exists(ref, top):
    return _run("rev-parse", "-q", "--verify", ref, cwd=top).returncode == 0


def edited_paths(tool_input):
    """Every file an edit tool's input names."""
    found = [tool_input.get(k) for k in PATH_KEYS]
    for key in PATCH_KEYS:
        if isinstance(tool_input.get(key), str):
            found += _PATCH_FILE.findall(tool_input[key])
    return [p for p in found if isinstance(p, str) and p]


def _existing_parent(path):
    """The closest directory above `path` that exists: a new file's folders
    may not."""
    while not os.path.isdir(path):
        path = os.path.dirname(path)
    return path


def blocked_edit(tool_input):
    """(checkout, file) for the first edit that lands in a main checkout that
    requires worktrees, else None."""
    for named in edited_paths(tool_input):
        # realpath: a symlink is judged by where the write lands.
        path = os.path.realpath(os.path.expanduser(named))
        cwd = _existing_parent(os.path.dirname(path))
        top = guarded(cwd)
        if top and not ignored(path, cwd):
            return top, path
    return None


def blocked_commit(command):
    """The main checkout a `git commit` in `command` would land in, if it
    requires worktrees, else None. Raises when the only thing in doubt is the
    directory, and the session's own checkout is a guarded one."""
    here = os.getcwd()
    dirs = sp.run_dirs(command, "git commit", here)
    for cwd in filter(None, dirs):
        if not os.path.isdir(cwd):
            if any(sp.invokes(command, c) for c in CREATES):
                continue
            # A worktree that is gone: the `cd` fails, and unless `&&` stops it
            # the commit lands where the shell already was.
            cwd = here
        top = guarded(cwd)
        if top:
            return top
    if None in dirs and guarded(here):
        raise ValueError("can't tell which directory the commit runs in")
    return None


def _in_progress(top):
    """What git is in the middle of in `top` ("merge", ...), or None."""
    git_dir = _run("rev-parse", "--absolute-git-dir", cwd=top).stdout.strip()
    for name, doing in IN_PROGRESS.items():
        if os.path.exists(os.path.join(git_dir, name)):
            return doing
    return None


def _state_advice(top, default):
    """The paragraph a new worktree off the default branch gets wrong: an
    unfinished merge, or the task's own branch checked out here."""
    doing = _in_progress(top)
    if doing:
        return (
            f"A {doing} is in progress in that checkout, and it can only be "
            "finished or undone there. If you started it, undo it with "
            f"`git {doing} --abort` and redo it in a worktree. If not, leave it "
            "alone and tell the user.\n\n"
        )
    branch = _run("branch", "--show-current", cwd=top).stdout.strip()
    if branch and branch not in (default, *db.COMMON):
        return (
            f"That checkout is on {branch}. If that is this task's branch, end the "
            "last command with `HEAD` so the new worktree starts from its commits; "
            "git won't check the same branch out twice.\n\n"
        )
    return ""


def reason(action, top):
    default = db.recorded("origin", top)
    names = [default, *db.COMMON]
    remote = next(
        (f"origin/{n}" for n in names if n and _exists(f"origin/{n}", top)), None
    )
    fetch = "git fetch origin && " if remote else ""
    # --no-track: writing the upstream takes a lock on the shared .git/config,
    # which agents opening worktrees at the same time lose.
    return (
        f"{action} is blocked: {top} is this repo's main checkout, and the repo "
        f"requires agent work to happen in a linked worktree ({KEY}).\n\n"
        "Use the worktree this task already has (`git worktree list`), or open "
        "one with /sdlc:plan, or:\n\n"
        f"  cd {shlex.quote(top)} && mkdir -p .claude/worktrees\n"
        "  [ -e .claude/worktrees/.gitignore ] || "
        "printf '*\\n' > .claude/worktrees/.gitignore\n"
        f"  {fetch}git worktree add --no-track -b <prefix>/<name> "
        f".claude/worktrees/<name> {remote or 'HEAD'}\n\n"
        f"{_state_advice(top, default)}"
        "Then make the change under that folder. Leave uncommitted changes in the "
        "main checkout alone: they may be the user's. If some are yours, tell the "
        "user which files. If the user wants the work "
        f"done here, they can run `git config {KEY} false`; don't change it "
        "yourself."
    )


def main():
    problems = []
    try:
        data = sp.normalize_shell_payload(ho.read_payload())
        # Relative paths and a bare `git commit` resolve from where the tool ran.
        sp.enter_tool_workdir(data, problems)
        tool_input = data.get("tool_input") or {}
        if data.get("tool_name") in ("Bash", "Monitor"):
            top = blocked_commit(tool_input.get("command"))
            denial = top and reason("This commit", top)
        else:
            hit = blocked_edit(tool_input)
            denial = hit and reason(f"Editing {hit[1]}", hit[0])
    except Exception as e:  # noqa: BLE001 - a broken guard must not stop every edit
        why = "; ".join([str(e), *problems])
        ho.emit(ho.warn("worktree-guard", f"this call was not checked: {why}"))
        return 0
    if not denial:
        return 0
    # Judged from another directory than the tool's: say so with the verdict.
    denial = "\n\n".join([denial, *problems])
    # Both channels, as enforce-sdlc-gates.py does: exit 2 is what blocks.
    ho.emit(ho.deny(denial))
    sys.stderr.write(denial + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
