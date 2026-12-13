#!/usr/bin/env python3
"""docs_check.py: a version bump needs its changelog section, opt-in only."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, SCRIPTS)
import agents_md as am  # noqa: E402
import docs_check as dc  # noqa: E402

sys.path.insert(0, HERE)
import test_carry as tc  # noqa: E402
import test_receipts as tr  # noqa: E402

RECORD = os.path.join(SCRIPTS, "record-gate.py")


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, check=True, text=True
    ).stdout.strip()


class DocsCheckTest(unittest.TestCase):
    def setUp(self):
        self.repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.store = os.path.join(tempfile.mkdtemp(), "gates.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.store), True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        self.pkg = {"name": "@x/p", "version": "0.20.0", "exports": {"./a": "./a.ts"}}
        self.write("package.json", self.pkg)
        self.write(
            "CHANGELOG.md",
            "# Changelog\n\n## Unreleased\n\n## 0.20.0 (2026-12-01)\n\n- a\n",
        )
        self.declare("CHANGELOG.md")
        self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")

    def declare(self, changelog):
        block = am.render({"test_cmd": "bun test", "changelog": changelog})
        self.write("AGENTS.md", "# repo\n\n" + block + "\n")

    def write(self, rel, content):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(
                json.dumps(content, indent=2) if isinstance(content, dict) else content
            )

    def commit(self, msg):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg)

    def run_check(self, branch_data=None):
        out = []
        code = dc.run(self.repo, base="main", branch_data=branch_data, out=out.append)
        return code, "\n".join(out)

    def bump(self, version, **extra):
        self.write("package.json", dict(self.pkg, version=version, **extra))

    def test_declaration_is_read_from_the_managed_block(self):
        self.assertEqual(dc.declared_changelog(self.repo), "CHANGELOG.md")

    def test_bump_with_section_passes(self):
        self.bump("0.21.0")
        self.write(
            "CHANGELOG.md",
            "# Changelog\n\n## Unreleased\n\n## 0.21.0 (2026-12-10)\n\nNew things.\n\n**Who should upgrade:** all.\n\n## 0.20.0\n\n- a\n",
        )
        self.commit("bump")
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertEqual(
            out, "gate docs: ok - version 0.21.0 has a 2-line section in CHANGELOG.md"
        )

    def test_bump_without_section_fails(self):
        self.bump("0.21.0")
        self.commit("bump")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines()[:3],
            [
                "gate docs: FAIL",
                "  package.json version 0.20.0 -> 0.21.0",
                "  CHANGELOG.md: no ## 0.21.0 section",
            ],
        )

    def test_empty_section_fails(self):
        self.bump("0.21.0")
        self.write("CHANGELOG.md", "# Changelog\n\n## 0.21.0\n\n## 0.20.0\n\n- a\n")
        self.commit("bump")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("## 0.21.0 is empty", out)

    def test_bump_with_no_changelog_file_fails(self):
        os.remove(os.path.join(self.repo, "CHANGELOG.md"))
        self.bump("0.21.0")
        self.commit("bump")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("CHANGELOG.md: file not found", out)
        self.assertIn(
            'fix: add CHANGELOG.md with a "## 0.21.0 (YYYY-MM-DD)" section', out
        )

    def test_exports_added_without_changelog_fails_then_reason_waives(self):
        self.write(
            "package.json",
            dict(self.pkg, exports={"./a": "./a.ts", "./llm": "./llm.ts"}),
        )
        self.commit("llm")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("package.json exports gains ./llm; CHANGELOG.md unchanged", out)
        head = git(self.repo, "rev-parse", "HEAD")
        waived = {dc.OVERRIDE_KEY: {"head": head, "reason": "internal subpath"}}
        code, out = self.run_check(waived)
        self.assertEqual(code, 0, out)
        self.assertIn("waived: internal subpath", out)
        stale = {dc.OVERRIDE_KEY: {"head": "0" * 40, "reason": "old"}}
        self.assertEqual(self.run_check(stale)[0], 1)

    def test_exports_with_changelog_line_passes(self):
        self.write("package.json", dict(self.pkg, bin={"p": "./cli.ts"}))
        self.write(
            "CHANGELOG.md",
            "# Changelog\n\n## Unreleased\n\n- `p` CLI.\n\n## 0.20.0\n\n- a\n",
        )
        self.commit("bin")
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("CHANGELOG.md changed with package.json bin gains p", out)

    def test_docs_only_and_refactor_pass(self):
        self.write("README.md", "# p\n")
        self.write("a.ts", "export const a = 1;\n")
        self.commit("docs")
        code, out = self.run_check()
        self.assertEqual(
            (code, out), (0, "gate docs: ok - no version or public-surface change")
        )

    def test_undeclared_repo_is_skipped(self):
        self.write(
            "AGENTS.md", "# repo\n\n" + am.render({"test_cmd": "bun test"}) + "\n"
        )
        self.bump("0.21.0")
        self.commit("bump, no declaration")
        code, out = self.run_check()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("gate docs: skipped"), out)
        self.assertNotIn("### Docs", am.render({"test_cmd": "x"}))

    def test_pyproject_version(self):
        self.write("pyproject.toml", '[project]\nname = "p"\nversion = "1.0.0"\n')
        self.commit("py")
        git(self.repo, "branch", "-f", "main", "HEAD")
        self.write("pyproject.toml", '[project]\nname = "p"\nversion = "1.1.0"\n')
        self.commit("py bump")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("pyproject.toml version 1.0.0 -> 1.1.0", out)

    def test_pyproject_inline_comment_and_prerelease_heading(self):
        self.assertEqual(
            dc._toml_section('[project]\nversion = "1.1.0"  # bump\n', "project"),
            {"version": "1.1.0"},
        )
        text = "## 1.2.0-rc.1\n- rc\n## [1.2.0] - 2026-01-01\n- final\n"
        self.assertEqual(dc.section_lines(text, "1.2.0"), ["- final"])
        self.assertIsNone(dc.section_lines("## 1.2.0-rc.1\n- rc\n", "1.2.0"))

    def test_commented_table_header_and_numeric_version(self):
        self.assertEqual(
            dc._toml_section('[project]  # meta\nversion = "1.1.0"\n', "project"),
            {"version": "1.1.0"},
        )
        self.bump(1)  # invalid npm, but it parses: FAIL, never a traceback
        self.commit("numeric")
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("no ## 1 section", out)

    def test_undeclared_render_is_byte_identical_to_the_old_template(self):
        old = os.path.join(self.repo, "old-template.md")
        with open(am.TEMPLATE, encoding="utf-8") as fh:
            text = fh.read()
        with open(old, "w", encoding="utf-8") as fh:
            fh.write(text.replace("{docs_section}\n", "\n"))
        facts = {"test_cmd": "x", "grumpy": True, "deploy": "d"}
        self.assertEqual(am.render(facts), am.render(facts, old))

    def test_half_marked_agents_md_skips_instead_of_crashing(self):
        self.write("AGENTS.md", "# repo\n<!-- sdlc:end -->\n")
        self.bump("0.21.0")
        self.commit("bump, broken block")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(dc.main(["--root", self.repo, "--base", "main"]), 2)
        self.assertEqual(self.record("--init", "tiny").returncode, 0)
        proc = self.record("--record", "tests")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("docs check skipped: AGENTS.md managed block", proc.stderr)

    def test_section_heading_forms(self):
        text = "## [1.2.0] - 2026-01-01\nx\n## v1.3.0 (date)\ny\n### sub\nz\n## 1.4.0\n"
        self.assertEqual(dc.section_lines(text, "1.2.0"), ["x"])
        self.assertEqual(dc.section_lines(text, "1.3.0"), ["y", "### sub", "z"])
        self.assertEqual(dc.section_lines(text, "1.4.0"), [])
        self.assertIsNone(dc.section_lines(text, "1.2"))

    def record(self, *args):
        env = dict(os.environ, SDLC_GATES_PATH=self.store)
        return subprocess.run(
            [sys.executable, RECORD, *args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_record_tests_refuses_on_failure(self):
        self.bump("0.21.0")
        self.commit("bump")
        self.assertEqual(self.record("--init", "tiny").returncode, 0)
        proc = self.record("--record", "tests")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("gate docs: FAIL", proc.stderr)
        self.assertIn("tests not recorded", proc.stderr)
        self.write("CHANGELOG.md", "# Changelog\n\n## 0.21.0\n\n- shipped\n")
        self.commit("notes")
        proc = self.record("--record", "tests")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("gate docs: ok", proc.stderr)

    def test_record_tests_refuses_when_the_check_cannot_run(self):
        self.bump("0.21.0")
        self.commit("bump")
        self.assertEqual(self.record("--init", "tiny").returncode, 0)
        git(self.repo, "branch", "-D", "main")  # no review base resolves now
        proc = self.record("--record", "tests")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("docs check could not run", proc.stderr)

    def test_reason_is_stored_and_shown_in_status(self):
        self.write("package.json", dict(self.pkg, exports={}))
        self.commit("drop ./a")
        self.assertEqual(self.record("--init", "tiny").returncode, 0)
        env = dict(os.environ, SDLC_GATES_PATH=self.store)
        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(SCRIPTS, "docs_check.py"),
                "--root",
                self.repo,
                "--base",
                "main",
                "--reason",
                "noted in README",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.record("--record", "tests").returncode, 0)
        self.assertIn(
            "Docs check waived at",
            self.record("--status").stdout + self.record("--status").stderr,
        )

    def test_reason_without_cycle_is_an_error(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(
                dc.main(["--root", self.repo, "--base", "main", "--reason", "x"]), 2
            )

    def test_bad_flag_and_blank_reason_are_usage_errors(self):
        for argv in (
            ["--nope", "x"],
            ["--root"],
            ["--root", self.repo, "--reason", " "],
        ):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(dc.main(argv), 2, argv)


class DocsCheckCarryTest(tr.ReceiptTestBase):
    """In a repo that declares a changelog, a version bump carries as
    bookkeeping only once its changelog section exists."""

    LOG = "plugins/x/CHANGELOG.md"

    def setUp(self):  # the changelog sits where bookkeeping may renumber it
        tr.ReceiptTestBase.setUp(self)
        tr.ignore_artifacts(self.repo)
        tr.git(self.repo, "checkout", "-q", "main")
        block = am.render({"test_cmd": "x", "changelog": self.LOG})
        self.write("AGENTS.md", "# repo\n\n" + block + "\n")
        self.write("package.json", '{\n  "name": "p",\n  "version": "1.0.0"\n}\n')
        self.write(self.LOG, "# log\n")
        self.commit_all("base")
        tr.git(self.repo, "checkout", "-q", tr.BRANCH)
        tr.git(self.repo, "merge", "-q", "--ff-only", "main")
        self.write("src.py", "def f():\n    return 1\n")
        self.write("package.json", '{\n  "name": "p",\n  "version": "1.1.0"\n}\n')
        self.write(self.LOG, "# log\n\n## 1.1.0\n\n- f\n")
        self.commit_all("code")
        self.run_chain()

    write = tc.CarryTest.write
    carry = tc.CarryTest.carry
    assert_carried = tc.CarryTest.assert_carried
    commit_all = tc.BookkeepingCarryTest.commit_all

    def test_bump_without_its_section_is_refused_then_carries(self):
        self.write("package.json", '{\n  "name": "p",\n  "version": "1.2.0"\n}\n')
        self.commit_all("renumber")
        r = self.carry()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("gate docs: FAIL", r.stderr)
        self.assertIn("only when its changelog section exists", r.stderr)
        self.assertNotIn("tests not recorded", r.stderr)
        self.assertIn("a root CHANGELOG.md included", r.stderr)
        self.assertIn("covers one HEAD", r.stderr)  # a lapsed waiver fails too
        self.write(self.LOG, "# log\n\n## 1.2.0\n\n- f\n")  # renumbered
        self.commit_all("notes")
        self.assert_carried(self.carry(), "bookkeeping")


if __name__ == "__main__":
    unittest.main()
