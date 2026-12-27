---
description: "List this repo's linked worktrees with their PRs and remove the ones whose PR has merged. Use to clean up worktrees left behind by finished work. Removes only worktrees with nothing uncommitted or unpushed; the rest are listed with the reason they stay."
argument-hint: "[--list]"
allowed-tools: ["Bash", "Read"]
---

# /sdlc:worktrees

Clear out worktrees whose work has landed. `/sdlc:plan` opens one per task and
`/sdlc:ship --merge` removes it, but a PR merged on GitHub, or by someone else, leaves its
worktree and branch behind.

The script decides what goes. Never remove a worktree by hand here, and never pass `--force`.

## 1. Run it

With `--list` in `$ARGUMENTS`, only list:

```bash
python3 "${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/worktrees.py"
```

Otherwise remove the finished ones:

```bash
python3 "${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/worktrees.py" --clean
```

A worktree is finished when its PR merged, that PR contains every commit in it, and nothing in
it would be lost. The script then removes the folder and its local branch, and prints the commit
the branch was at, so `git branch <name> <commit>` brings it back.

It keeps, and gives the reason for:

- a PR that is open, was closed unmerged, or doesn't exist, with the age of the last commit;
- commits the merged PR doesn't have, or uncommitted or untracked files;
- gitignored files that exist only there (an `.env` that differs from the main checkout's).
  Gitignored folders such as `node_modules/` don't count;
- a worktree that is locked, not on a branch, on a long-lived branch (`main`, `develop`, ...), or
  the one this session is in;
- everything, when `gh` can't say what merged (not installed, not signed in, no GitHub remote).

## 2. Report

Say what was removed and what stayed, with the script's reasons. For the ones that look
abandoned (no PR or a PR closed unmerged, and an old last commit), list them and let the person
decide. **Don't remove them yourself**: work that never got a PR exists nowhere else.

If one stayed only for gitignored files, name the files and ask. On a yes, add
`--delete-ignored` to the `--clean` command; it applies to every finished worktree, so ask about
all of them at once.

## Session-start note

When a new session starts and finished worktrees are lying around, sdlc says so in one line and
names this command (not on OpenCode, which has nowhere to show it). It removes nothing. To turn
it off:
`git config sharpen.worktreeNote false`.
