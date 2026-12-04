#!/usr/bin/env python3
"""Tests for scripts/release-tags.py against a throwaway repo and bare remote.

The script resolves its root from its own location, so each test copies it
into a temp repo laid out like this one, the way test_check_marketplace does.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "release-tags.py")


# GIT_CONFIG_GLOBAL=/dev/null so a developer's global commit.gpgsign or
# core.hooksPath can't make setUp's commit prompt or fail and ERROR every test.
ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull)


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, env=ENV
    ).stdout.strip()


def write_marketplace(repo, versions):
    plugins = [{"name": n, "version": v} for n, v in versions.items()]
    with open(os.path.join(repo, ".claude-plugin", "marketplace.json"), "w") as fh:
        json.dump({"name": "m", "plugins": plugins}, fh)


def load_script():
    spec = importlib.util.spec_from_file_location("release_tags", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RemoteTagsTest(unittest.TestCase):
    def test_peeled_line_wins_and_non_tag_refs_are_skipped(self):
        listing = "\n".join(
            [
                "aaa\trefs/tags/sdlc-v1.0.0",
                "bbb\trefs/tags/sdlc-v1.0.0^{}",
                "ccc\trefs/heads/main",
                "ddd\trefs/tags/grumpy-v2.0.0",
            ]
        )
        module = load_script()
        with mock.patch.object(module, "_git", return_value=listing):
            tags = module.remote_tags("origin")
        self.assertEqual(tags, {"sdlc-v1.0.0": "bbb", "grumpy-v2.0.0": "ddd"})


class ReleaseTagsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.remote = os.path.join(self.tmp, "remote.git")
        git(self.tmp, "init", "-q", "--bare", self.remote)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, ".claude-plugin"))
        os.makedirs(os.path.join(self.repo, "scripts"))
        shutil.copy(SCRIPT, os.path.join(self.repo, "scripts", "release-tags.py"))
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "commit.gpgsign", "false")
        git(self.repo, "remote", "add", "origin", self.remote)
        self.commit({"sdlc": "1.0.0", "grumpy": "2.0.0"})

    def commit(self, versions=None):
        if versions is None:  # a commit that leaves marketplace.json alone
            with open(os.path.join(self.repo, "other.txt"), "a") as fh:
                fh.write("x\n")
        else:
            write_marketplace(self.repo, versions)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        return git(self.repo, "rev-parse", "HEAD")

    def run_script(self, *args):
        return subprocess.run(
            [
                sys.executable,
                os.path.join(self.repo, "scripts", "release-tags.py"),
                *args,
            ],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env=ENV,
        )

    def remote_tag(self, tag):
        return git(self.remote, "rev-parse", f"refs/tags/{tag}")

    def test_lists_missing_without_pushing(self):
        first = git(self.repo, "rev-parse", "HEAD")[:12]
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.splitlines(), [f"sdlc-v1.0.0 {first}", f"grumpy-v2.0.0 {first}"]
        )
        self.assertEqual(git(self.remote, "tag"), "")

    def test_push_tags_head_then_only_new_versions(self):
        first = git(self.repo, "rev-parse", "HEAD")
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.remote_tag("sdlc-v1.0.0"), first)
        self.assertEqual(self.remote_tag("grumpy-v2.0.0"), first)

        second = self.commit({"sdlc": "1.1.0", "grumpy": "2.0.0"})
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"tagged sdlc-v1.1.0 at {second[:12]}")
        # An existing tag is never moved.
        self.assertEqual(self.remote_tag("grumpy-v2.0.0"), first)

    def test_tag_lands_on_the_commit_that_bumped_it_not_head(self):
        self.run_script("--push")
        bump = self.commit({"sdlc": "1.1.0", "grumpy": "2.0.0"})
        head = self.commit()
        self.assertNotEqual(bump, head)
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.remote_tag("sdlc-v1.1.0"), bump)

    def test_skipped_middle_version_is_backfilled(self):
        # A run for the 1.1.0 merge that was cancelled, or finished after the
        # 1.2.0 one, leaves 1.1.0 untagged; the next run fills it in.
        self.run_script("--push")
        middle = self.commit({"sdlc": "1.1.0", "grumpy": "2.0.0"})
        last = self.commit({"sdlc": "1.2.0", "grumpy": "2.0.0"})
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.remote_tag("sdlc-v1.1.0"), middle)
        self.assertEqual(self.remote_tag("sdlc-v1.2.0"), last)
        self.assertEqual(
            r.stdout.splitlines(),
            [
                f"tagged sdlc-v1.1.0 at {middle[:12]}",
                f"tagged sdlc-v1.2.0 at {last[:12]}",
            ],
        )

    def test_annotated_tag_counts_at_its_commit(self):
        # ls-remote names an annotated tag's object first, then its commit on
        # the peeled `^{}` line; only the commit is on the history, so the
        # backfill must read that one.
        git(self.repo, "tag", "-a", "-m", "t", "sdlc-v1.0.0")
        git(self.repo, "push", "-q", "origin", "refs/tags/sdlc-v1.0.0")
        middle = self.commit({"sdlc": "1.1.0", "grumpy": "2.0.0"})
        self.commit({"sdlc": "1.2.0", "grumpy": "2.0.0"})
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.remote_tag("sdlc-v1.1.0"), middle)

    def test_plugin_without_tags_gets_only_its_current_version(self):
        first = git(self.repo, "rev-parse", "HEAD")
        self.commit({"sdlc": "1.1.0", "grumpy": "2.0.0"})
        last = self.commit({"sdlc": "1.2.0", "grumpy": "2.0.0"})
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            sorted(git(self.remote, "tag").split()), ["grumpy-v2.0.0", "sdlc-v1.2.0"]
        )
        self.assertEqual(self.remote_tag("sdlc-v1.2.0"), last)
        self.assertEqual(self.remote_tag("grumpy-v2.0.0"), first)

    def test_nothing_missing_is_a_clean_exit(self):
        self.run_script("--push")
        r = self.run_script("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("every plugin version is tagged", r.stdout)

    def test_unreadable_marketplace_at_head_exits_1(self):
        # Not "every plugin version is tagged": that would say the opposite of
        # what happened.
        path = os.path.join(self.repo, ".claude-plugin", "marketplace.json")
        for content in ("{not json", json.dumps({"name": "m", "plugins": []})):
            with self.subTest(content=content):
                with open(path, "w") as fh:
                    fh.write(content)
                git(self.repo, "commit", "-q", "-am", "c")
                r = self.run_script("--push")
                self.assertEqual(r.returncode, 1)
                self.assertIn("release-tags:", r.stderr)
                self.assertIn("marketplace.json", r.stderr)
                self.assertNotIn("every plugin version is tagged", r.stdout)
                self.assertEqual(git(self.remote, "tag"), "")

    def test_unreachable_remote_exits_1(self):
        r = self.run_script("--remote", os.path.join(self.tmp, "missing.git"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("release-tags:", r.stderr)


if __name__ == "__main__":
    unittest.main()
