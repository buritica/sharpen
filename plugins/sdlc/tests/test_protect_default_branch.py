#!/usr/bin/env python3
"""The opt-in default-branch guard: `git config sharpen.protectDefaultBranch`
makes the git pre-push hook refuse a push that updates or deletes the remote's
default branch. Every case runs a real `git push` through the installed hook,
so the guard is tested as git calls it, whichever agent or person pushes.
"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"
)
INSTALL = os.path.join(SCRIPTS, "install-pre-push.py")
AUTO_INIT = os.path.join(SCRIPTS, "auto-init-gate-cycle.py")
RECORD = os.path.join(SCRIPTS, "record-gate.py")
REFUSED = "[sdlc] pre-push: refusing"


sys.path.insert(0, SCRIPTS)
_spec = importlib.util.spec_from_file_location("install_pre_push", INSTALL)
inst = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inst)


class GuardRepo(unittest.TestCase):
    DEFAULT = "main"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = dict(
            os.environ,
            GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"),
            SDLC_GATES_PATH=os.path.join(self.tmp, "gates.json"),
            CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"),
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

    def commit_event(self):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "git commit -m x"},
            "cwd": self.repo,
        }
        return subprocess.run(
            [sys.executable, AUTO_INIT],
            input=json.dumps(event),
            cwd=self.repo,
            env=self.env,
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
        r = self.push("origin", "--delete", "main")
        self.assertRefused(r)
        self.assertIn('to delete "main"', r.stderr)
        self.assertNotIn("git switch -c", r.stderr)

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
        r = self.push(env={"SDLC_ALLOW_PUSH": "1"})
        self.assertPushed(r)
        self.assertIn("because SDLC_ALLOW_PUSH=1", r.stderr)

    def test_a_ref_name_that_is_not_utf8_does_not_crash_the_hook(self):
        zero, sha = b"0" * 40, b"1" * 40
        r = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "pre-push.py"), "origin"],
            input=b" ".join([b"refs/heads/\xff", sha, b"refs/heads/\xff", zero]),
            cwd=self.repo,
            env=dict(self.env, PYTHONIOENCODING="utf-8:strict"),
            capture_output=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_first_push_to_an_empty_remote(self):
        self.protect()
        empty = os.path.join(self.tmp, "empty.git")
        self.git_in(self.tmp, "init", "-q", "--bare", empty)
        self.git("remote", "add", "fresh", empty)
        self.assertPushed(self.push("fresh", "main"))

    def test_moving_a_local_branch_is_not_a_push_to_the_remote(self):
        self.protect()
        self.git("checkout", "-q", "-b", "feature/x")
        self.commit()
        self.assertPushed(self.push(".", "HEAD:main"))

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

    def test_the_recorded_default_and_the_common_names_are_covered(self):
        self.git("push", "-q", "origin", "trunk:main", "trunk:master")
        self.assertIn("covers main, master, trunk on origin", self.protect().stdout)
        self.commit()
        for branch in ("trunk", "main", "master"):
            with self.subTest(branch=branch):
                self.assertRefused(self.push("origin", f"HEAD:{branch}"))

    def test_an_unrecorded_default_is_not_claimed_and_set_head_covers_it(self):
        self.git("push", "-q", "origin", "trunk:main")
        self.git("remote", "set-head", "origin", "--delete")
        out = self.protect().stdout
        self.assertIn("covers main, master\n", out)
        self.assertIn("git remote set-head origin -a", out)
        self.commit()
        self.assertRefused(self.push("origin", "HEAD:main"))
        # What the installer warned about, then its advice taken.
        r = self.push("origin", "trunk")
        self.assertPushed(r)
        self.assertIn("can't tell whether trunk is the remote's default", r.stderr)
        # A branch the remote doesn't have yet can't be its default: no note.
        self.assertNotIn("can't tell", self.push("origin", "HEAD:new").stderr)
        self.git("remote", "set-head", "origin", "-a")
        self.commit()
        self.assertRefused(self.push("origin", "trunk"))

    def test_another_remotes_own_recorded_default(self):
        fork = os.path.join(self.tmp, "fork.git")
        self.git_in(self.tmp, "init", "-q", "--bare", "-b", "develop", fork)
        self.git("remote", "add", "fork", fork)
        self.git("push", "-q", "fork", "trunk:develop")
        self.git("remote", "set-head", "fork", "develop")
        self.protect()
        self.commit()
        out = self.install("--check").stdout
        self.assertIn("covers main, master, develop on fork, trunk on origin", out)
        self.assertRefused(self.push("fork", "HEAD:develop"))
        self.assertPushed(self.push("origin", "HEAD:develop"))


class InstallTest(GuardRepo):
    def test_turning_it_on_installs_the_hook(self):
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        self.assertFalse(os.path.exists(hook))
        r = self.protect()
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertIn("protection on; covers main, master", r.stdout)
        self.assertNotIn("not enforced", r.stdout)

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
        self.git("config", "sharpen.protectDefaultBranch", "enabled")
        out = self.install("--check").stdout
        self.assertIn(
            "protection off (git can't read sharpen.protectDefaultBranch", out
        )

    def test_a_hook_that_lost_its_executable_bit_is_stale_and_repaired(self):
        self.protect()
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        os.chmod(hook, 0o644)
        r = self.install("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("stale", r.stdout)
        self.protect()
        self.commit()
        self.assertRefused(self.push())

    def test_a_key_set_twice_can_still_be_switched(self):
        self.git("config", "--add", "sharpen.protectDefaultBranch", "false")
        self.git("config", "--add", "sharpen.protectDefaultBranch", "false")
        self.assertIn("protection on", self.protect().stdout)

    def test_a_setting_that_cannot_be_written_says_so(self):
        self.protect()
        lock = os.path.join(self.repo, ".git", "config.lock")
        real = inst.git

        def locked(root, *args, **kw):
            if "--replace-all" in args:
                open(lock, "w").close()
            return real(root, *args, **kw)

        with mock.patch.object(inst, "git", locked):
            with mock.patch("sys.stdout", io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    inst.main(["--root", self.repo, "--protect", "off"])
        self.assertIn("protection NOT changed", str(cm.exception))

    def test_check_refuses_to_be_combined_with_protect(self):
        self.protect()
        self.assertEqual(self.install("--check", "--protect", "off").returncode, 2)
        self.commit()
        self.assertRefused(self.push())

    def test_check_outside_a_repo_claims_nothing(self):
        r = subprocess.run(
            [sys.executable, INSTALL, "--root", self.tmp, "--check"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "")


class UpdateTest(GuardRepo):
    """After a plugin update the hook's path is stale, and no cycle ever arms on
    the default branch to refresh it."""

    def test_missing_scripts_say_the_branch_was_not_checked(self):
        self.protect()
        self.git("config", "sharpen.sdlcScripts", "/gone")
        r = self.install("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("stale: it runs /gone", r.stdout)
        self.commit()
        r = self.push()
        self.assertPushed(r)
        self.assertIn("not checked, not even a protected default branch", r.stderr)

    def test_an_agents_commit_on_main_refreshes_the_hook(self):
        self.protect()
        self.git("config", "sharpen.sdlcScripts", "/gone")
        self.commit()
        r = self.commit_event()
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertRefused(self.push())

    def test_an_agents_commit_on_an_unprotected_main_installs_nothing(self):
        self.assertEqual(self.commit_event().returncode, 0)
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        self.assertFalse(os.path.exists(hook))


class LeftoverGuardrailsTest(GuardRepo):
    """sdlc-guardrails is gone; a repo it protected is told so."""

    def leave(self, **cfg):
        os.makedirs(self.env["CLAUDE_CONFIG_DIR"], exist_ok=True)
        path = os.path.join(self.env["CLAUDE_CONFIG_DIR"], "sdlc-guardrails.json")
        with open(path, "w") as f:
            json.dump(cfg, f)

    def status(self):
        r = subprocess.run(
            [sys.executable, RECORD, "--status"],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )
        return r.stdout + r.stderr

    def test_a_repo_it_protected_is_told_until_the_setting_is_chosen(self):
        for cfg in ({"protectedRepos": [self.repo]}, {"protectMainDefault": True}):
            with self.subTest(cfg=cfg):
                self.leave(**cfg)
                self.assertIn("sdlc-guardrails protected", self.status())
                r = self.commit_event()
                self.assertEqual(r.returncode, 2)
                self.assertIn("--protect on", r.stderr)
        for value in ("off", "on"):
            self.install("--protect", value)
            self.assertNotIn("sdlc-guardrails", self.status())

    def test_other_repos_are_not(self):
        for cfg in (
            {"protectedRepos": ["/elsewhere"]},
            {"protectMainDefault": True, "unprotectedRepos": [self.repo]},
            {"protectedRepos": 3},
        ):
            with self.subTest(cfg=cfg):
                self.leave(**cfg)
                self.assertNotIn("sdlc-guardrails", self.status())


if __name__ == "__main__":
    unittest.main()
