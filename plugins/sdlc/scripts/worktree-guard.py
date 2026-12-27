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
  - a commit whose directory can't be resolved yet, because `git worktree add X
    && cd X && git commit` is the flow it asks for, and X doesn't exist when
    this runs.

A file written through the shell (`sed -i`, a redirect) is not seen here; the
commit block is what catches that work. Like the other gates this stops an
agent forgetting the process, not one working around it.

Input is any host's payload: a shell tool, or an edit tool naming its file as
`file_path`, `notebook_path`, `filePath` or `path`, or carrying an apply_patch
body in `command` or `patchText`. A setting git can't read, or a bug here,
allows the call with a notice (docs/hosts.md, "When a hook can't run").

Pure stdlib. @fires-on Bash and file-edit tools, @blocking
"""

import os
import re
import shlex
import subprocess
import sys

import default_branch as db
import gate_store as gs
import hook_out as ho
import shell_parse as sp

KEY = "sharpen.requireWorktree"
PATH_KEYS = ("file_path", "notebook_path", "filePath", "path")
PATCH_KEYS = ("command", "patchText")
_PATCH_FILE = re.compile(
    r"^\s*\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", re.MULTILINE
)


def required(cwd):
    """Whether this repo opted in. ValueError when git can't read the value."""
    try:
        return gs._git("config", "--bool", "--get", KEY, cwd=cwd) == "true"
    except subprocess.CalledProcessError as e:
        if e.returncode == 1:  # not set
            return False
        raise ValueError(f"git can't read {KEY} as true or false") from e


def main_checkout(cwd):
    """The root of the main checkout `cwd` is in, or None in a linked worktree,
    inside `.git`, or outside a repo. A submodule is judged by the repo that
    holds it: it has no linked worktree of its own to move to."""
    # One call, because this runs on every edit. The superproject line is only
    # printed in a submodule.
    flags = (
        "--show-toplevel --git-dir --git-common-dir --show-superproject-working-tree"
    )
    try:
        out = gs._git("rev-parse", *flags.split(), cwd=cwd).splitlines()
    except (OSError, subprocess.CalledProcessError):
        return None
    top, git_dir, common, *parent = out
    if parent:
        return main_checkout(parent[0])
    same = os.path.realpath(os.path.join(cwd, git_dir)) == os.path.realpath(
        os.path.join(cwd, common)
    )
    return top if same else None


def ignored(path, cwd):
    """Whether git ignores `path`. A tracked file never counts as ignored."""
    r = subprocess.run(
        ["git", "check-ignore", "-q", "--", path], cwd=cwd, capture_output=True
    )
    return r.returncode == 0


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
        top = main_checkout(cwd)
        if top and required(top) and not ignored(path, cwd):
            return top, path
    return None


def blocked_commit(command):
    """The main checkout a `git commit` in `command` would land in, if it
    requires worktrees, else None."""
    for inv in sp.invocations(command, "git commit"):
        if inv.workdir is None and inv.names_workdir:
            continue  # a worktree this same command creates, or a `$VAR`
        top = main_checkout(inv.workdir or os.getcwd())
        if top and required(top):
            return top
    return None


def reason(action, top):
    base = f"origin/{db.recorded('origin', top) or 'main'}"
    return (
        f"{action} is blocked: {top} is this repo's main checkout, and the repo "
        f"requires agent work to happen in a linked worktree ({KEY}).\n\n"
        "Use the worktree this task already has (`git worktree list`), or open "
        "one with /sdlc:plan, or:\n\n"
        f"  cd {shlex.quote(top)} && git fetch origin && mkdir -p .claude/worktrees\n"
        "  [ -e .claude/worktrees/.gitignore ] || "
        "printf '*\\n' > .claude/worktrees/.gitignore\n"
        "  git worktree add -b <prefix>/<name> .claude/worktrees/<name> "
        f"{base}\n\n"
        "Then make the change under that folder. Leave uncommitted changes in the "
        "main checkout alone: they may be the user's. If the user wants the work "
        f"done here, they can run `git config {KEY} false`; don't change it "
        "yourself."
    )


def main():
    try:
        data = sp.normalize_shell_payload(ho.read_payload())
        # Relative paths and a bare `git commit` resolve from where the tool ran.
        sp.enter_tool_workdir(data)
        tool_input = data.get("tool_input") or {}
        if data.get("tool_name") == "Bash":
            top = blocked_commit(tool_input.get("command"))
            denial = top and reason("This commit", top)
        else:
            hit = blocked_edit(tool_input)
            denial = hit and reason(f"Editing {hit[1]}", hit[0])
    except Exception as e:  # noqa: BLE001 - a broken guard must not stop every edit
        ho.emit(ho.warn("worktree-guard", f"this call was not checked: {e}"))
        return 0
    if not denial:
        return 0
    # Both channels, as enforce-sdlc-gates.py does: exit 2 is what blocks.
    ho.emit(ho.deny(denial))
    sys.stderr.write(denial + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
