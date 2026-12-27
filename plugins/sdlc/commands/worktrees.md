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

A worktree is finished when its PR merged, its last commit is one of that PR's, nothing is
running in it, and nothing in it would be lost. The script then removes the folder and its local branch, and prints the commit
the branch was at, so `git branch <name> <commit>` brings it back. It also names gitignored folders
that go and that the main checkout doesn't have.

It keeps, and gives the reason for:

- a PR that is open, was closed unmerged, or wasn't found, with the age of the last commit. A PR
  from a fork is found only among the 100 PRs updated last;
- commits the merged PR doesn't have, uncommitted or untracked files, and tracked files git was
  told not to watch (`--skip-worktree`, `--assume-unchanged`), which can hide edits;
- gitignored files that exist only there (an `.env` that differs from the main checkout's), and a
  gitignored folder that is, or directly holds, a git repo. Other gitignored folders
  (`node_modules/`), folders that ignore themselves (`.venv/`, sharpen's reports), links, and
  files tools write again (`.DS_Store`, `*.pyc`, `*.tsbuildinfo`, `.coverage`, `.eslintcache`)
  don't count, and go with the worktree;
- a worktree with submodules, which git won't remove without `--force`;
- a worktree with another worktree inside it, or one a running process is in (another agent, a
  dev server). It can see processes on Linux and macOS, and only the person's own. Where it can't look, the
  worktree stays;
- a worktree that is locked, not on a branch, on a long-lived branch (`main`, `develop`, ...), or
  the one this session is in;
- everything, when `gh` can't say what merged (not installed, not signed in, no GitHub remote).

## 2. Report

Say what was removed and what stayed, with the script's reasons. For the ones that look
abandoned (no PR or a PR closed unmerged, and an old last commit), list them and let the person
decide. **Don't remove them yourself**: work that never got a PR exists nowhere else.

Read the end of each line under "Removing": `removed`, `kept` when something changed since the
listing, or `half removed`, which means git let go of a folder it couldn't fully delete, so the
person has to. When git refused or stopped halfway the command exits 1. Say so; don't retry with
`--force`.

If one stayed only for gitignored files, name the files and ask. On a yes, add
`--delete-ignored` to the `--clean` command; it applies to every finished worktree, so ask about
all of them at once. It never covers a git repo.

## Session-start note

When a new session starts and finished worktrees are lying around, sdlc says so in one line and
names this command (not on OpenCode, which has nowhere to show it). It removes nothing. To turn
it off:
`git config sharpen.worktreeNote false`.
