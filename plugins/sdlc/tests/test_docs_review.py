#!/usr/bin/env python3
"""A tiny cycle on a docs-only diff requires one docs review (sharpen#110)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, SCRIPTS)
import gate_base as gb  # noqa: E402
import gate_store as gs  # noqa: E402

RECORD = os.path.join(SCRIPTS, "record-gate.py")


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, check=True, text=True
    ).stdout.strip()


class DocsReviewTest(unittest.TestCase):
    def setUp(self):
        self.repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.store = os.path.join(tempfile.mkdtemp(), "gates.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.store), True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        self.commit_file("app.py", "x = 1\n")
        git(self.repo, "checkout", "-q", "-b", "feature")

    def commit_file(self, rel, text):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", rel)

    def cli(self, *args):
        env = dict(os.environ, SDLC_GATES_PATH=self.store)
        return subprocess.run(
            [sys.executable, RECORD, *args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def bd(self):
        with open(self.store) as fh:
            return json.load(fh)["feature"]

    def test_docs_only_tiny_requires_review(self):
        self.commit_file("CLAUDE.md", "| module | files |\n")
        self.assertEqual(self.cli("--init", "tiny").returncode, 0)
        bd = self.bd()
        self.assertTrue(bd.get(gs.DOCS_REVIEW_KEY))
        self.assertEqual(
            gs.required_gates(bd), ["tests", "grumpy-review", "lint", "typecheck"]
        )
        for g in ("tests", "lint", "typecheck"):
            self.assertEqual(self.cli("--record", g).returncode, 0)
        self.assertEqual(gs.missing_gates(self.bd()), ["grumpy-review"])
        self.assertIn("/grumpy:review docs", self.cli("--status").stdout)

    def test_tiny_before_first_commit_decides_at_record(self):
        self.assertEqual(self.cli("--init", "tiny").returncode, 0)
        self.assertNotIn("grumpy-review", gs.required_gates(self.bd()))
        self.commit_file("CLAUDE.md", "| module | files |\n")
        self.assertEqual(self.cli("--record", "tests").returncode, 0)
        self.assertIn("grumpy-review", gs.required_gates(self.bd()))

    def test_tiny_code_change_is_unchanged(self):
        self.commit_file("app.py", "x = 2\n")
        self.assertEqual(self.cli("--init", "tiny").returncode, 0)
        self.assertNotIn(gs.DOCS_REVIEW_KEY, self.bd())
        self.assertEqual(gs.required_gates(self.bd()), ["tests", "lint", "typecheck"])

    def test_review_is_skill_gated(self):
        self.commit_file("README.md", "# x\n")
        self.cli("--init", "tiny")
        r = self.cli("--record", "grumpy-review")
        self.assertNotEqual(r.returncode, 0)

    def test_small_medium_ignores_the_flag(self):
        bd = {"tier": "small-medium", gs.DOCS_REVIEW_KEY: True}
        self.assertEqual(gs.required_gates(bd), gs.ALL_GATE_NAMES)

    def test_docs_only_classifier(self):
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit_file("docs/a.md", "a\n")
        head = git(self.repo, "rev-parse", "HEAD")
        self.assertTrue(gb.docs_only(base, head, cwd=self.repo))
        self.commit_file("diagram.svg", "<svg/>\n")
        self.assertFalse(
            gb.docs_only(base, git(self.repo, "rev-parse", "HEAD"), cwd=self.repo)
        )
        self.assertFalse(gb.docs_only(head, head, cwd=self.repo))
        self.assertTrue(gb.docs_only(head, head, cwd=self.repo, empty=True))
        self.assertFalse(gb.docs_only(base, "nope", cwd=self.repo, empty=True))


if __name__ == "__main__":
    unittest.main()
