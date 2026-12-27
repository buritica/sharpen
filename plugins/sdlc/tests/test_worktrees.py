#!/usr/bin/env python3
"""worktrees.py and worktree-note.py on real repos, with a stub `gh` that serves
the PRs each test sets up."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"
)
# Answers as GitHub does: one branch's PRs for `head=owner:branch`, else all.
# gh fills in a leading `:branch` itself, which leaves GitHub no colon to filter
# on. A fail.txt beside it is gh failing with that message.
GH = """#!{python}
import json, os, sys, urllib.parse
here = os.path.dirname(os.path.abspath(__file__))
fail = os.path.join(here, "fail.txt")
if os.path.exists(fail):
    sys.exit(open(fail).read())
with open(os.path.join(here, "calls"), "a") as f:
    f.write(sys.argv[2] + "\\n")
prs = json.load(open(os.path.join(here, "prs.json")))
url = sys.argv[2].replace(":branch", "main")
head = dict(urllib.parse.parse_qsl(url.split("?")[1])).get("head", "")
if ":" in head:
    prs = [p for p in prs if "{{owner}}:" + p["head"]["ref"] == head and not p["fork"]]
elif not head:
    prs = [p for p in prs if not p["old"]]
print(json.dumps(prs))
"""


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        with open(os.path.join(self.bin, "gh"), "w") as f:
            f.write(GH.format(python=sys.executable))
        os.chmod(os.path.join(self.bin, "gh"), 0o755)
        self.env = dict(
            os.environ,
            GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
            PATH=self.bin + os.pathsep + os.environ["PATH"],
        )
        self.prs = []
        self.repo = os.path.join(self.tmp, "repo")
        self.git("init", "-q", "-b", "main", self.repo, cwd=self.tmp)
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")
        self.write(self.repo, ".gitignore", ".env\nnode_modules/\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")

    def git(self, *args, cwd=None):
        r = subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )
        return r.stdout.strip()

    def write(self, root, rel, text="x\n"):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def worktree(self, name, branch=None):
        """A linked worktree with one commit of its own."""
        path = os.path.join(self.tmp, name)
        self.git("worktree", "add", "-q", "-b", branch or f"fix/{name}", path)
        self.commit(path, name)
        return path

    def commit(self, path, name):
        self.write(path, f"{name}.txt")
        self.git("add", ".", cwd=path)
        self.git("commit", "-q", "-m", name, cwd=path)

    def pr(self, path, state="merged", sha=None, fork=False, old=False):
        self.prs.append(
            {
                "number": len(self.prs) + 1,
                "state": "open" if state == "open" else "closed",
                "merged_at": "2026-01-01T00:00:00Z" if state == "merged" else None,
                "fork": fork,
                "old": old,
                "base": {"sha": self.git("rev-parse", "main")},
                "head": {
                    "ref": self.git("branch", "--show-current", cwd=path),
                    "sha": sha or self.git("rev-parse", "HEAD", cwd=path),
                },
            }
        )

    def merged(self, name, **kw):
        path = self.worktree(name, **kw)
        self.pr(path)
        return path

    def run_script(self, script, *args, cwd=None):
        with open(os.path.join(self.bin, "prs.json"), "w") as f:
            json.dump(self.prs, f)
        return subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, script), *args],
            cwd=cwd or self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def gh_fails(self, text):
        with open(os.path.join(self.bin, "fail.txt"), "w") as f:
            f.write(text)

    def gh_script(self, body):
        with open(os.path.join(self.bin, "gh"), "w") as f:
            f.write(f"#!/bin/sh\n{body}\n")

    def gh_calls(self):
        try:
            with open(os.path.join(self.bin, "calls")) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []


class Clean(Repo):
    def clean(self, *args, cwd=None):
        r = self.run_script("worktrees.py", "--clean", *args, cwd=cwd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def keeps(self, path, why, **kw):
        out = self.clean(**kw)
        self.assertTrue(os.path.isdir(path), out)
        line = next(x for x in out.splitlines() if x.startswith(f"  {path} "))
        self.assertIn(why, line)
        self.assertNotIn(": removed", out)

    def test_a_merged_worktree_and_its_branch_go_and_can_come_back(self):
        path = self.merged("done")
        sha = self.git("rev-parse", "HEAD", cwd=path)
        out = self.clean()
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.git("branch", "--list", "fix/done"), "")
        self.assertIn("PR #1 merged", out)
        self.assertIn(f"(fix/done at {sha[:12]}, PR #1 merged)", out)
        self.assertIn(": removed; deleted branch fix/done", out)
        self.git("branch", "fix/done", sha[:12])

    def test_listing_changes_nothing(self):
        path = self.merged("done")
        r = self.run_script("worktrees.py")
        self.assertIn("Finished:\n  " + path, r.stdout)
        self.assertTrue(os.path.isdir(path))

    def test_the_pr_state_decides(self):
        fresh = os.path.join(self.tmp, "fresh")
        self.git("worktree", "add", "-q", "-b", "fix/fresh", fresh)
        self.keeps(fresh, "no PR found, last commit today")
        closed = self.worktree("closed")
        self.pr(closed, "closed")
        self.keeps(closed, "PR #1 was closed unmerged")
        reopened = self.merged("reopened")
        self.pr(reopened, "open")
        self.keeps(reopened, "PR #3 is open")

    def test_commits_the_pr_does_not_have_keep_it(self):
        path = self.merged("more")
        self.commit(path, "later")
        self.keeps(path, "it doesn't have this worktree's commit")

    def test_a_pr_that_went_further_on_github_still_counts(self):
        path = self.worktree("behind")
        self.commit(path, "pushed-elsewhere")
        self.pr(path)
        self.git("reset", "-q", "--hard", "HEAD~1", cwd=path)
        self.clean()
        self.assertFalse(os.path.exists(path))

    def test_a_pr_commit_not_here_is_fetched_or_keeps_the_worktree(self):
        path = self.worktree("updated")
        origin = os.path.join(self.tmp, "origin.git")
        self.git("clone", "-q", "--bare", self.repo, origin, cwd=self.tmp)
        self.git("remote", "add", "origin", origin)
        other = os.path.join(self.tmp, "other")
        self.git("clone", "-q", "-b", "fix/updated", origin, other, cwd=self.tmp)
        self.git("config", "user.email", "t@t", cwd=other)
        self.git("config", "user.name", "t", cwd=other)
        self.commit(other, "update-branch")
        sha = self.git("rev-parse", "HEAD", cwd=other)
        self.pr(path, sha=sha)
        # main moved on too, and nobody here has pulled it.
        self.git("checkout", "-q", "main", cwd=other)
        self.commit(other, "main-moved")
        self.prs[0]["base"]["sha"] = self.git("rev-parse", "main", cwd=other)
        self.keeps(path, "its commits can't be fetched")
        self.git("push", "-q", "origin", f"{sha}:refs/pull/1/head", cwd=other)
        self.keeps(path, "its commits can't be fetched")
        self.git("push", "-q", "origin", "main", cwd=other)
        self.clean()
        self.assertFalse(os.path.exists(path))

    def test_uncommitted_and_untracked_files_keep_it(self):
        for name, change in (("edited", "edited.txt"), ("untracked", "new.txt")):
            with self.subTest(name):
                path = self.merged(name)
                self.write(path, change, "changed\n")
                self.keeps(path, "uncommitted changes")

    def test_ignored_files_only_here_keep_it_and_folders_do_not(self):
        path = self.merged("env")
        self.write(path, "node_modules/x/index.js")
        self.write(path, ".env", "KEY=1\n")
        self.keeps(path, "gitignored files that exist only here: .env")
        self.write(self.repo, ".env", "KEY=2\n")
        self.keeps(path, "exist only here: .env")
        self.write(self.repo, ".env", "KEY=1\n")
        self.clean()
        self.assertFalse(os.path.exists(path))

    def test_a_fresh_worktree_is_never_taken_for_a_merged_one(self):
        old = self.worktree("old")
        self.pr(old)
        # gh and GitHub between them answer a `branch-*` name with every PR.
        fresh = os.path.join(self.tmp, "fresh")
        self.git("worktree", "add", "-q", "-b", "branch-protection", fresh)
        self.assertIn("(branch-protection): no PR found", self.clean())
        # The same name as a merged PR, with no commit of its own yet.
        self.git("worktree", "add", "-q", "-b", "fix/old", old)
        self.keeps(old, "it doesn't have this worktree's commit")
        self.assertTrue(os.path.isdir(fresh))

    def test_prs_from_a_fork_and_old_ones_are_found(self):
        for kind in ("fork", "old"):
            with self.subTest(kind):
                path = self.worktree(kind)
                self.pr(path, **{kind: True})
                self.clean()
                self.assertFalse(os.path.exists(path))

    def test_a_worktree_inside_another_keeps_both(self):
        outer = self.merged("outer")
        inner = os.path.join(outer, "node_modules", "inner")
        self.git("worktree", "add", "-q", "-b", "fix/inner", inner)
        self.write(inner, "new.py")
        self.keeps(outer, "another worktree is inside it")
        self.assertTrue(os.path.exists(os.path.join(inner, "new.py")))

    def test_a_running_process_keeps_it(self):
        path = self.merged("busy")
        p = subprocess.Popen(["sleep", "60"], cwd=path)
        try:
            self.keeps(path, "a running process is in it")
        finally:
            p.kill()
            p.wait()

    def test_files_git_status_hides_keep_it(self):
        self.git("config", "status.showUntrackedFiles", "no")
        path = self.merged("untracked")
        self.write(path, "new.py")
        self.keeps(path, "uncommitted changes")
        for flag in ("--skip-worktree", "--assume-unchanged"):
            with self.subTest(flag):
                path = self.merged("hidden" + flag)
                self.git("update-index", flag, ".gitignore", cwd=path)
                self.keeps(path, "files git was told not to watch: .gitignore")

    def test_an_ignored_file_in_an_untracked_folder_keeps_it(self):
        path = self.merged("nested-env")
        self.write(path, "config/.env")
        self.keeps(path, "exist only here: config/.env")

    def test_a_repo_in_an_ignored_folder_keeps_it(self):
        path = self.merged("clone")
        self.git("init", "-q", os.path.join(path, "node_modules", "fork"))
        why = "a git repo in a gitignored folder: node_modules/"
        self.keeps(path, why)
        self.assertIn(why, self.clean("--delete-ignored"))
        self.assertTrue(os.path.isdir(path))

    def test_ignored_folders_only_here_are_named(self):
        path = self.merged("data")
        self.write(self.repo, ".git/info/exclude", "data/\n")
        self.write(self.repo, "node_modules/x.js")
        self.write(path, "node_modules/x.js")
        self.write(path, "data/app.sqlite")
        said = "PR #1 merged; gitignored folders only here: data/)"
        self.assertIn(said, self.run_script("worktrees.py").stdout)
        self.assertIn(said, self.clean())

    def git_script(self, on, then):
        """A `git` that runs `then` before the call that has `on` in it."""
        with open(os.path.join(self.bin, "git"), "w") as f:
            f.write(
                f'#!/bin/sh\ncase "$*" in *"{on}"*) {then};; esac\n'
                f'exec "{shutil.which("git")}" "$@"\n'
            )
        os.chmod(os.path.join(self.bin, "git"), 0o755)

    def test_it_looks_again_right_before_removing(self):
        path = self.merged("late")
        # The listing for the removal is the second one.
        flag = os.path.join(self.tmp, "listed")
        self.git_script(
            "worktree list",
            f'if [ -e "{flag}" ]; then echo K >"{path}/.env"; fi; : >"{flag}"',
        )
        self.keeps(path, "kept: gitignored files that exist only here: .env")

    def test_a_removal_that_stops_halfway_says_so(self):
        path = self.merged("half")
        real = shutil.which("git")
        self.git_script(
            "worktree remove",
            f'"{real}" worktree remove "$5"; mkdir "$5"; echo no >&2; exit 1',
        )
        r = self.run_script("worktrees.py", "--clean")
        self.assertEqual(r.returncode, 1)
        self.assertIn("half removed, delete the folder by hand: no;", r.stdout)
        self.assertIn("deleted branch fix/half", r.stdout)
        self.assertTrue(os.path.isdir(path))

    def test_one_another_run_removed_is_not_an_error(self):
        path = self.merged("twice")
        flag = os.path.join(self.tmp, "listed")
        self.git_script(
            "worktree list",
            f'if [ -e "{flag}" ]; then "{shutil.which("git")}" worktree remove '
            f'"{path}"; fi; : >"{flag}"',
        )
        self.assertIn("already gone, another run removed it", self.clean())

    def test_processes_it_cannot_see_keep_it(self):
        path = self.merged("mac")
        # As on macOS, with an lsof that answers, then one that fails.
        code = (
            "import os, sys, worktrees as w; real = os.path.isdir;"
            "os.path.isdir = lambda p: p != '/proc/self' and real(p);"
            "sys.exit(w.main(['--clean']))"
        )
        lsof = os.path.join(self.bin, "lsof")
        self.run_script("worktrees.py")
        for body, why in (
            ("exit 1", "can't tell whether a running process is in it"),
            (f"printf 'p1\\nn{path}/sub\\n'", "a running process is in it"),
        ):
            with open(lsof, "w") as f:
                f.write(f"#!/bin/sh\n{body}\n")
            os.chmod(lsof, 0o755)
            r = subprocess.run(
                [sys.executable, "-c", code],
                cwd=self.repo,
                env=dict(self.env, PYTHONPATH=SCRIPTS),
                capture_output=True,
                text=True,
            )
            self.assertIn(why, r.stdout, r.stderr)

    def test_what_can_be_made_again_does_not_keep_it(self):
        path = self.merged("junk")
        self.write(self.repo, ".git/info/exclude", ".DS_Store\nlink\n*.tsbuildinfo\n")
        self.write(path, ".DS_Store")
        self.write(path, "tsconfig.tsbuildinfo")
        self.write(path, ".sharpen/sdlc/.gitignore", "*\n")
        self.write(path, ".sharpen/sdlc/fix/plan.md")
        os.symlink(self.repo, os.path.join(path, "link"))
        self.clean()
        self.assertFalse(os.path.exists(path))

    def test_a_branch_that_moved_meanwhile_is_kept(self):
        path = self.merged("moved")
        sha = self.git("rev-parse", "main")
        real = shutil.which("git")
        # Another session commits between the removal and the branch delete.
        with open(os.path.join(self.bin, "git"), "w") as f:
            f.write(
                f'#!/bin/sh\n"{real}" "$@"; rc=$?\ncase "$*" in *"worktree remove"*) '
                f'"{real}" update-ref refs/heads/fix/moved {sha};; esac\nexit $rc\n'
            )
        os.chmod(os.path.join(self.bin, "git"), 0o755)
        self.assertIn("kept branch fix/moved, which moved meanwhile", self.clean())
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.git("rev-parse", "fix/moved"), sha)

    def test_delete_ignored_removes_it_anyway(self):
        path = self.merged("env")
        self.write(path, ".env")
        self.clean("--delete-ignored")
        self.assertFalse(os.path.exists(path))

    def test_locked_detached_long_lived_and_current_ones_stay(self):
        path = self.merged("locked")
        self.git("worktree", "lock", "--reason", "agent running", path)
        self.keeps(path, "locked: agent running")
        dev = self.merged("dev", branch="develop")
        self.keeps(dev, "a long-lived branch")
        here = self.merged("here")
        self.keeps(here, "this session is in it", cwd=here)
        self.git("checkout", "-q", "--detach", cwd=here)
        self.keeps(here, "not on a branch")

    def test_a_deleted_folder_is_named(self):
        shutil.rmtree(self.merged("gone"))
        self.assertIn("`git worktree prune`", self.clean())

    def test_without_gh_everything_stays(self):
        path = self.merged("done")
        self.gh_fails("gh: not signed in\nmore\n")
        self.keeps(path, "PR state unknown: gh: not signed in")
        self.gh_script("echo '<html>sign in</html>'")
        self.keeps(path, "something other than a list of PRs")
        os.remove(os.path.join(self.bin, "gh"))
        os.symlink(shutil.which("git"), os.path.join(self.bin, "git"))
        self.env["PATH"] = self.bin
        self.keeps(path, "PR state unknown: gh is not installed")

    def test_git_refusing_is_reported_and_fails(self):
        path = self.merged("refused")
        self.git_script("worktree remove", "echo no >&2; exit 1")
        r = self.run_script("worktrees.py", "--clean")
        self.assertEqual(r.returncode, 1)
        self.assertIn("kept, git refused: no", r.stdout)
        self.assertTrue(os.path.isdir(path))

    def test_submodules_keep_it(self):
        path = self.merged("sub")
        self.git("config", "protocol.file.allow", "always")
        self.git(
            *("-c", "protocol.file.allow=always", "submodule", "add", "-q"),
            *(self.repo, "lib"),
            cwd=path,
        )
        self.git("commit", "-q", "-m", "sub", cwd=path)
        self.prs = []
        self.pr(path)
        self.keeps(path, "it has submodules")

    def test_no_linked_worktrees(self):
        self.assertEqual(self.clean(), "No linked worktrees.\n")
        self.assertEqual(self.gh_calls(), [])

    def test_outside_a_repo(self):
        r = self.run_script("worktrees.py", cwd=self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a git repository", r.stderr)
        r = self.run_script("worktrees.py", "--root", "/nope")
        self.assertIn("worktrees: no such directory: /nope", r.stderr)


class Note(Repo):
    def note(self, cwd=None):
        r = self.run_script("worktree-note.py", cwd=cwd)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)["systemMessage"] if r.stdout else ""

    def test_it_names_finished_worktrees_with_one_call(self):
        for name in ("a", "b"):
            self.merged(name)
        self.worktree("busy")
        said = self.note()
        self.assertIn("2 worktrees have a merged PR", said)
        self.assertIn(": a, b. /sdlc:worktrees", said)
        self.assertEqual(len(self.gh_calls()), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "a")))

    def test_it_agrees_with_clean_about_a_newer_open_pr(self):
        self.pr(self.merged("a"), "open")
        self.assertEqual(self.note(), "")

    def test_a_long_list_is_cut(self):
        for i in range(6):
            self.merged(f"w{i}")
        self.assertIn("w4 and more. /sdlc", self.note())

    def test_nothing_finished_says_nothing(self):
        self.assertEqual(self.note(), "")
        self.assertEqual(self.gh_calls(), [])
        self.worktree("busy")
        self.assertEqual(self.note(), "")

    def test_the_setting_turns_it_off(self):
        self.merged("a")
        self.git("config", "sharpen.worktreeNote", "false")
        self.assertEqual(self.note(), "")
        self.assertEqual(self.gh_calls(), [])

    def test_it_never_fails_a_session(self):
        self.merged("a")
        self.gh_fails("boom")
        self.assertEqual(self.note(), "")
        self.assertEqual(self.note(cwd=self.tmp), "")
        self.git("config", "sharpen.worktreeNote", "maybe")
        self.assertEqual(self.note(), "")

    def test_hooks_json_runs_it_for_a_new_session_only(self):
        with open(os.path.join(os.path.dirname(SCRIPTS), "hooks", "hooks.json")) as f:
            groups = json.load(f)["hooks"]["SessionStart"]
        mine = [
            g for g in groups if "worktree-note.py" in str(g["hooks"][0]["command"])
        ]
        self.assertEqual([g.get("matcher") for g in mine], ["startup"])


if __name__ == "__main__":
    unittest.main()
