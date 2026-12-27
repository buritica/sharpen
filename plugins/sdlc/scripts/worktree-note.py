#!/usr/bin/env python3
"""
SessionStart hook: one line when finished worktrees are lying around, naming
/sdlc:worktrees, which removes them. This removes nothing.

On unless `git config sharpen.worktreeNote false`. It asks GitHub (through `gh`,
one call) only when a linked worktree could be finished, and says nothing when
it can't: a hint is never worth an error at the start of a session.

Pure stdlib. @fires-on SessionStart (a new session, not a resume)
"""

import os
import sys

import default_branch as db
import hook_out as ho
import worktrees

KEY = "sharpen.worktreeNote"
SHOWN = 5


def note(root):
    """The line for the person, or ""."""
    if not db.config_flag(KEY, root, default=True):
        return ""
    names = [os.path.basename(w["worktree"]) for w in worktrees.leftovers(root)]
    if not names:
        return ""
    count = "1 worktree has" if len(names) == 1 else f"{len(names)} worktrees have"
    more = " and more" if len(names) > SHOWN else ""
    return (
        f"[sdlc] {count} a merged PR and nothing left to commit or push: "
        f"{', '.join(names[:SHOWN])}{more}. /sdlc:worktrees removes them. "
        f"(git config {KEY} false hides this.)"
    )


def main():
    try:
        text = note(os.getcwd())
    except (Exception, SystemExit):  # noqa: BLE001 - see the docstring
        return 0
    if text:
        ho.emit({"systemMessage": text})
    return 0


if __name__ == "__main__":
    sys.exit(main())
