#!/usr/bin/env python3
"""The opt-in default-branch guard: `git config sharpen.protectDefaultBranch`
makes the git pre-push hook refuse a push that updates or deletes the remote's
default branch. Every case runs a real `git push` through the installed hook,
so the guard is tested as git calls it, whichever agent or person pushes.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"
)
INSTALL = os.path.join(SCRIPTS, "install-pre-push.py")
REFUSED = "refusing to push"


class GuardRepo(unittest.TestCase):
    DEFAULT = "main"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = dict(
            os.environ,
            GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
            SDLC_GATES_PATH=os.path.join(self.tmp, "gates.json"),
        )
        self.env.pop("SDLC_ALLOW_PUSH", None)
        self.bare = os.path.join(self.tmp, "origin.git")
        self.repo = os.path.join(self.tmp, "repo")
        self.git_in(self.tmp, "init", "-q", "--bare", "-b", self.DEFAULT, self.bare)
        self.git_in(self.tmp, "init", "-q", "-b", self.DEFAULT, self.repo)
        self.git("config", "--global", "user.email", "t@t")
        self.git("config", "--global", "user.name", "t")
        self.git("config", "--global", "push.default", "current")
        self.git("remote", "add", "origin", self.bare)
        self.commit()
        self.git("push", "-q", "-u", "origin", self.DEFAULT)
        self.git("remote", "set-head", "origin", self.DEFAULT)

    def git_in(self, cwd, *args):
        subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True
        )

    def git(self, *args):
        self.git_in(self.repo, *args)

    def commit(self, cwd=None):
        self.git_in(cwd or self.repo, "commit", "-q", "--allow-empty", "-m", "x")

    def install(self, *args):
        r = subprocess.run(
            [sys.executable, INSTALL, "--root", self.repo, *args],
            env=self.env,
            capture_output=True,
            text=True,
        )
        return r

    def protect(self):
        r = self.install("--protect", "on")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def push(self, *args, cwd=None, env=None):
        return subprocess.run(
            ["git", "push", *args],
            cwd=cwd or self.repo,
            env=dict(self.env, **(env or {})),
            capture_output=True,
            text=True,
        )

    def assertRefused(self, r):
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn(REFUSED, r.stderr)

    def assertPushed(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(REFUSED, r.stderr)


class RefuseTest(GuardRepo):
    def test_off_by_default(self):
        self.assertEqual(self.install().returncode, 0)
        self.commit()
        self.assertPushed(self.push())

    def test_every_spelling_of_a_push_to_the_default_branch(self):
        self.protect()
        self.commit()
        for args in (
            (),
            ("origin", "HEAD"),
            ("origin", "main"),
            ("origin", "HEAD:main"),
            ("--force", "origin", "HEAD:refs/heads/main"),
            ("--all", "origin"),
            (self.bare, "HEAD:main"),
        ):
            with self.subTest(args=args):
                self.assertRefused(self.push(*args))

    def test_a_feature_branch_pushed_onto_the_default_branch(self):
        self.protect()
        self.git("checkout", "-q", "-b", "feature/x")
        self.commit()
        self.assertRefused(self.push("origin", "feature/x:main"))

    def test_a_linked_worktree_is_covered(self):
        self.protect()
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", "-b", "feature/wt", wt)
        self.commit(wt)
        self.assertRefused(self.push("origin", "HEAD:main", cwd=wt))
        self.assertPushed(self.push("origin", "HEAD", cwd=wt))

    def test_deleting_the_default_branch(self):
        self.protect()
        self.git_in(self.bare, "config", "receive.denyDeleteCurrent", "ignore")
        self.assertRefused(self.push("origin", "--delete", "main"))

    def test_the_refusal_says_how_to_proceed(self):
        self.protect()
        self.commit()
        err = self.push().stderr
        for text in (
            "main",
            "git switch -c",
            "SDLC_ALLOW_PUSH=1",
            "git config sharpen.",
        ):
            self.assertIn(text, err)

    def test_the_gate_chain_settings_do_not_turn_it_off(self):
        self.protect()
        self.commit()
        self.git("config", "sharpen.prePush", "off")
        self.assertRefused(self.push())
        self.git("config", "--unset", "sharpen.prePush")
        with open(self.env["SDLC_GATES_PATH"], "w") as f:
            f.write("{ broken")
        self.assertRefused(self.push())


class AllowTest(GuardRepo):
    def test_feature_branches_and_tags(self):
        self.protect()
        self.git("checkout", "-q", "-b", "feature/main-rework")
        self.commit()
        self.assertPushed(self.push("origin", "HEAD"))
        self.git("tag", "v1")
        self.assertPushed(self.push("origin", "v1"))

    def test_one_push_with_the_env_override(self):
        self.protect()
        self.commit()
        self.assertPushed(self.push(env={"SDLC_ALLOW_PUSH": "1"}))

    def test_the_first_push_to_an_empty_remote(self):
        self.protect()
        empty = os.path.join(self.tmp, "empty.git")
        self.git_in(self.tmp, "init", "-q", "--bare", empty)
        self.git("remote", "add", "fresh", empty)
        self.assertPushed(self.push("fresh", "main"))

    def test_protect_off(self):
        self.protect()
        self.assertEqual(self.install("--protect", "off").returncode, 0)
        self.commit()
        self.assertPushed(self.push())

    def test_an_invalid_setting_is_reported_not_enforced(self):
        self.protect()
        self.git("config", "sharpen.protectDefaultBranch", "sometimes")
        self.commit()
        r = self.push()
        self.assertPushed(r)
        self.assertIn("sharpen.protectDefaultBranch", r.stderr)


class DefaultNameTest(GuardRepo):
    DEFAULT = "trunk"

    def test_the_remotes_own_default_branch_is_the_protected_one(self):
        self.protect()
        self.commit()
        self.assertRefused(self.push("origin", "trunk"))
        self.git("branch", "main")
        self.assertPushed(self.push("origin", "main"))

    def test_without_a_remote_head_main_and_master_are_protected(self):
        self.git("push", "-q", "origin", "trunk:main", "trunk:master")
        self.git("remote", "set-head", "origin", "--delete")
        self.protect()
        self.commit()
        self.assertRefused(self.push("origin", "HEAD:main"))
        self.assertRefused(self.push("origin", "HEAD:master"))


class InstallTest(GuardRepo):
    def test_turning_it_on_installs_the_hook(self):
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        self.assertFalse(os.path.exists(hook))
        r = self.protect()
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertIn("refused", r.stdout)

    def test_a_global_setting_covers_a_repo_that_has_the_hook(self):
        self.assertEqual(self.install().returncode, 0)
        self.git("config", "--global", "sharpen.protectDefaultBranch", "true")
        self.commit()
        self.assertRefused(self.push())

    def test_hooks_managed_elsewhere_says_nothing_enforces_it_yet(self):
        hooks = os.path.join(self.repo, ".githooks")
        os.mkdir(hooks)
        self.git("config", "core.hooksPath", ".githooks")
        r = self.protect()
        self.assertIn("not enforced", r.stdout)
        self.assertNotIn("are refused", r.stdout)
        # The printed line, once added, enforces it.
        line = next(ln for ln in r.stdout.splitlines() if "sharpen.sdlcScripts" in ln)
        path = os.path.join(hooks, "pre-push")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + line.strip() + "\n")
        os.chmod(path, 0o755)
        self.commit()
        self.assertRefused(self.push())

    def test_check_reports_the_setting(self):
        self.install()
        self.assertIn("default branch: protection off", self.install("--check").stdout)
        self.protect()
        self.assertIn("default branch: protection on", self.install("--check").stdout)


if __name__ == "__main__":
    unittest.main()
