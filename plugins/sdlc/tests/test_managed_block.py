#!/usr/bin/env python3
"""Stale or missing managed blocks are flagged, the block points at the
repo's docs rules, and `agents_md.py --refresh` rewrites only the block
(sharpen#111)."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, SCRIPTS)
import agents_md as am  # noqa: E402
import docs_check as dc  # noqa: E402
import managed_block as mb  # noqa: E402

RECORD = os.path.join(SCRIPTS, "record-gate.py")
AGENTS_MD = os.path.join(SCRIPTS, "agents_md.py")

# The template's hash when TEMPLATE_CHANGES[-1] shipped. A template edit fails
# this until the edit's version joins TEMPLATE_CHANGES and the hash moves.
TEMPLATE_SHA = "9c8cc980009b2c0677ca36776d1692fa3c4d018ae689534cf5c8ac5f1bdb3b4e"

OLD_BLOCK = """<!-- sdlc:begin -->
<!-- rendered by sdlc 4.13.0 from templates/agents-sdlc.md; `agents_md.py --check` reports drift -->
## SDLC

### Lifecycle
- `/sdlc:plan` before any code. It opens a worktree off `origin/trunk` — never work on `trunk`.

### Commands
- test:
  - `web: bun test`
  - `api: pytest`
- lint: `bun run lint`
- format: `bun run format`
- typecheck: not configured — wire one and re-run `/sdlc:init`
- deploy: CI to fly
- CI runs the same commands; `ci-pass` is the single required check on `trunk`.
<!-- sdlc:end -->
"""

RULES = """
## Releases

Merge a PR that bumps the version.

### Docs discipline

A PR is not done until its docs are.

```md
## Not a docs rule (fenced)
```
"""


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, check=True, text=True
    ).stdout.strip()


class Repo(unittest.TestCase):
    def setUp(self):
        self.repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)

    def write(self, rel, text):
        with open(os.path.join(self.repo, rel), "w") as fh:
            fh.write(text)

    def read(self, rel):
        with open(os.path.join(self.repo, rel)) as fh:
            return fh.read()

    def agents_md(self, *args):
        return subprocess.run(
            [sys.executable, AGENTS_MD, "--root", self.repo, *args],
            capture_output=True,
            text=True,
        )


class NotesTest(Repo):
    def test_no_block_warns(self):
        self.write("CLAUDE.md", "# x\n\n## Run gates before every PR\n")
        self.assertEqual(
            mb.notes(self.repo),
            [
                "WARN no sdlc managed block in AGENTS.md or CLAUDE.md; gates run "
                "with generic rules only. Run /sdlc:init."
            ],
        )

    def test_stale_block_names_the_template_changes(self):
        self.write("AGENTS.md", "# x\n" + RULES + "\n" + OLD_BLOCK)
        stale, rules = mb.notes(self.repo)
        self.assertTrue(stale.startswith("NOTE managed block rendered by sdlc 4.13.0;"))
        self.assertIn("template changed in 4.14, 4.16,", stale)
        self.assertIn(mb.TEMPLATE_CHANGES[-1][:-2], stale)
        self.assertTrue(stale.endswith("Run /sdlc:init --refresh."))
        self.assertEqual(
            rules,
            'NOTE repo docs rules found: AGENTS.md "Docs discipline" '
            "(not referenced from the managed block)",
        )

    def test_pointer_to_a_removed_heading_is_flagged(self):
        self.write("AGENTS.md", "# x\n" + RULES + "\n" + OLD_BLOCK)
        self.assertEqual(self.agents_md("--refresh").returncode, 0)
        text = self.read("AGENTS.md").replace("### Docs discipline", "### Process")
        self.write("AGENTS.md", text)
        self.assertEqual(
            mb.notes(self.repo),
            [
                'NOTE managed block points at docs rules no longer found: AGENTS.md "Docs '
                'discipline". Run /sdlc:init --refresh.'
            ],
        )
        self.agents_md("--refresh")
        self.assertEqual(mb.notes(self.repo), [])

    def test_a_broken_check_is_a_note_not_a_crash(self):
        real = mb.notes
        mb.notes = lambda root: 1 / 0
        try:
            got = mb.safe_notes(HERE)
        finally:
            mb.notes = real
        self.assertEqual(len(got), 1)
        self.assertTrue(
            got[0].startswith("NOTE could not check the sdlc managed block")
        )

    def test_fenced_and_managed_headings_are_not_rules(self):
        self.write("AGENTS.md", RULES + OLD_BLOCK.replace("## SDLC", "## SDLC docs"))
        self.assertEqual(mb.docs_rules(self.repo), [("AGENTS.md", "Docs discipline")])

    def test_refreshed_block_is_quiet(self):
        self.write("AGENTS.md", "# x\n" + RULES + "\n" + OLD_BLOCK)
        self.assertEqual(self.agents_md("--refresh").returncode, 0)
        self.assertEqual(mb.notes(self.repo), [])

    def test_unstamped_block_is_stale(self):
        self.write("AGENTS.md", "<!-- sdlc:begin -->\n## SDLC\n<!-- sdlc:end -->\n")
        self.assertIn("an unstamped version", mb.notes(self.repo)[0])

    def test_cli_prints_the_notes_and_exits_zero(self):
        self.write("AGENTS.md", "# x\n")
        out = subprocess.run(
            [
                sys.executable,
                os.path.join(SCRIPTS, "managed_block.py"),
                "--root",
                self.repo,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(out.returncode, 0)
        self.assertTrue(out.stdout.startswith("WARN no sdlc managed block"))

    def test_safe_notes_outside_git_is_empty(self):
        self.assertEqual(mb.safe_notes(self.repo), [])

    def test_template_change_needs_a_version(self):
        with open(am.TEMPLATE, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(
            digest,
            TEMPLATE_SHA,
            "templates/agents-sdlc.md changed: add this sdlc version to "
            "managed_block.TEMPLATE_CHANGES and update TEMPLATE_SHA",
        )
        # <=, not ==: a release that leaves the render alone must not need an
        # entry, or every repo would hear "template changed" for nothing.
        self.assertLessEqual(
            mb._ver(mb.TEMPLATE_CHANGES[-1]), mb._ver(am.plugin_version())
        )

    def test_heading_with_a_quote_round_trips(self):
        self.write("AGENTS.md", '# x\n\n## Docs "house" rules\n\n' + OLD_BLOCK)
        self.assertEqual(self.agents_md("--refresh").returncode, 0)
        self.assertEqual(mb.notes(self.repo), [])
        block = mb.find_block(self.repo)[1]
        self.assertEqual(mb.pointer(block), [("AGENTS.md", 'Docs "house" rules')])


class RefreshTest(Repo):
    def test_refresh_rewrites_only_the_block_and_is_idempotent(self):
        before = "# x\n" + RULES + "\n"
        after = "\n## Agents\n\nHand-written.\n"
        self.write("AGENTS.md", before + OLD_BLOCK + after)
        self.write("CLAUDE.md", "# no include here\n")
        r = self.agents_md("--refresh")
        self.assertEqual((r.returncode, r.stdout), (0, "AGENTS.md | updated\n"))
        text = self.read("AGENTS.md")
        self.assertTrue(text.startswith(before) and text.endswith(after))
        self.assertEqual(self.read("CLAUDE.md"), "# no include here\n")
        block = mb.find_block(self.repo)[1]
        joined = "\n".join(block)
        self.assertIn("rendered by sdlc %s" % am.plugin_version(), joined)
        self.assertIn("  - `web: bun test`\n  - `api: pytest`", joined)
        self.assertIn("- lint: `bun run lint`", joined)
        self.assertIn("- typecheck: not configured", joined)
        self.assertIn("- deploy: CI to fly", joined)
        self.assertIn("off `origin/trunk`", joined)
        self.assertIn('- rules: AGENTS.md "Docs discipline"', joined)
        self.assertEqual(mb.pointer(block), [("AGENTS.md", "Docs discipline")])
        r = self.agents_md("--refresh")
        self.assertEqual(r.stdout, "AGENTS.md | unchanged\n")
        self.assertEqual(self.agents_md("--refresh", "--check").returncode, 0)

    def test_refresh_keeps_grumpy_off_and_changelog(self):
        block = am.render({"test_cmd": "x", "changelog": "CHANGES.md"})
        self.write(
            "AGENTS.md",
            block.replace("sdlc %s" % am.plugin_version(), "sdlc 4.35.0") + "\n",
        )
        self.assertEqual(self.agents_md("--refresh").returncode, 0)
        joined = "\n".join(mb.find_block(self.repo)[1])
        self.assertIn("`grumpy` is not installed", joined)
        self.assertIn("- changelog: `CHANGES.md`", joined)
        self.assertNotIn("- rules:", joined)

    def test_check_reports_a_stale_block_without_writing(self):
        self.write("AGENTS.md", OLD_BLOCK)
        r = self.agents_md("--refresh", "--check")
        self.assertEqual(
            (r.returncode, r.stdout), (1, "AGENTS.md | updated (would change)\n")
        )
        self.assertEqual(self.read("AGENTS.md"), OLD_BLOCK)

    def test_flags_override_the_block(self):
        self.write("AGENTS.md", OLD_BLOCK)
        self.agents_md("--refresh", "--lint-cmd", "biome check .")
        self.assertIn("- lint: `biome check .`", self.read("AGENTS.md"))

    def test_default_branch_flag_overrides_even_main(self):
        self.write("AGENTS.md", OLD_BLOCK)
        self.agents_md("--refresh", "--default-branch", "main")
        self.assertIn("off `origin/main`", self.read("AGENTS.md"))

    def test_unquoted_hand_edited_command_survives(self):
        self.write("AGENTS.md", OLD_BLOCK.replace("`bun run lint`", "bun run lint"))
        self.agents_md("--refresh")
        self.assertIn("- lint: `bun run lint`", self.read("AGENTS.md"))

    def test_grumpy_off_block_names_no_grumpy_command(self):
        block = am.render({"test_cmd": "x", "docs_rules": [("AGENTS.md", "Docs")]})
        self.assertIn('- rules: AGENTS.md "Docs"', block)
        self.assertNotIn("`/grumpy:review`'s docs aspect", block)

    def test_no_block_is_refused(self):
        self.write("AGENTS.md", "# x\n")
        r = self.agents_md("--refresh")
        self.assertEqual(r.returncode, 2)
        self.assertIn("run /sdlc:init", r.stderr)
        self.assertEqual(self.read("AGENTS.md"), "# x\n")

    def test_block_from_a_newer_sdlc_is_not_refreshed_backwards(self):
        newer = OLD_BLOCK.replace("sdlc 4.13.0", "sdlc 99.0.0")
        self.write("AGENTS.md", newer)
        r = self.agents_md("--refresh")
        self.assertEqual(r.returncode, 2)
        self.assertIn("newer than the installed", r.stderr)
        self.assertEqual(self.read("AGENTS.md"), newer)
        check = self.agents_md("--check")
        self.assertEqual(check.returncode, 1)
        self.assertIn("AGENTS.md | newer | rendered by sdlc 99.0.0", check.stdout)
        self.assertNotIn("--refresh", check.stdout)

    def test_no_rules_no_changelog_renders_as_before(self):
        self.assertNotIn("### Docs", am.render({"test_cmd": "x", "docs_rules": []}))


class GateOutputTest(Repo):
    def setUp(self):
        super().setUp()
        self.store = os.path.join(tempfile.mkdtemp(), "gates.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.store), True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")

    def commit(self):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, RECORD, *args],
            cwd=self.repo,
            env=dict(os.environ, SDLC_GATES_PATH=self.store),
            capture_output=True,
            text=True,
        )

    def test_init_and_status_print_the_notes(self):
        self.write("CLAUDE.md", "# x\n")
        self.commit()
        git(self.repo, "checkout", "-q", "-b", "feature")
        r = self.cli("--init", "small-medium")
        self.assertEqual(r.returncode, 0)
        self.assertIn("[gate] WARN no sdlc managed block", r.stderr)
        self.assertIn("WARN no sdlc managed block", self.cli("--status").stdout)

    def test_docs_check_fail_names_the_pointed_rule(self):
        self.write("CHANGELOG.md", "# Changelog\n")
        self.write("package.json", '{"version": "1.0.0"}\n')
        self.write("AGENTS.md", RULES)
        self.assertEqual(
            self.agents_md("--test-cmd", "x", "--changelog", "CHANGELOG.md").returncode,
            0,
        )
        self.commit()
        self.write("package.json", '{"version": "1.1.0"}\n')
        self.commit()
        out = []
        self.assertEqual(dc.run(self.repo, base="HEAD~1", out=out.append), 1)
        self.assertIn('  repo docs rules: AGENTS.md "Docs discipline"', out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
