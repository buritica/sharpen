#!/usr/bin/env python3
"""docs_surface.py: what review's docs aspect is told the diff exposes."""

import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "scripts")))
import docs_surface as ds  # noqa: E402

AGENTS = """# repo

## Docs discipline

A PR that adds a subpath adds its README row.

<!-- sdlc:begin -->
## Docs (managed, not a repo rule)
<!-- sdlc:end -->

```md
## Docs inside a fence
```
"""


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, check=True, text=True
    ).stdout.strip()


class DocsSurfaceTest(unittest.TestCase):
    def setUp(self):
        self.repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        self.write("README.md", "# pkg\n\n| Subpath | What |\n|---|---|\n| `a` | a |\n")
        self.write(
            "package.json",
            {"name": "@x/pkg", "version": "0.1.0", "exports": {"./a": "./src/a.ts"}},
        )
        self.write("src/a.ts", "export const a = 1;\n")
        self.commit("base")
        git(self.repo, "checkout", "-q", "-b", "feature")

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

    def run_it(self, base="main"):
        return ds.render(ds.collect(self.repo, base))

    def test_new_subpath_lists_export_and_entry_names(self):
        self.write(
            "package.json",
            {
                "name": "@x/pkg",
                "version": "0.1.0",
                "exports": {"./a": "./src/a.ts", "./llm": "./src/llm/index.ts"},
            },
        )
        self.write(
            "src/llm/index.ts",
            "export {\n  geminiClient,\n  type RetryPolicy,\n  apiKeyTransport as keyTransport,\n} from './client';\n"
            "export function tryGenerate() {}\n",
        )
        self.commit("llm")
        out = self.run_it()
        first = out.splitlines()[0]
        self.assertTrue(
            first.startswith(
                "docs|surface: exports ./llm (new); src/llm/index.ts 4 new exports|"
            ),
            first,
        )
        self.assertIn("rule: none found", first)
        self.assertIn("- exports ./llm (new) at src/llm/index.ts", out)
        self.assertIn("RetryPolicy, geminiClient, keyTransport, tryGenerate (new)", out)
        self.assertIn("- README.md: not touched", out)
        self.assertNotIn("docs-only", out)

    def test_new_name_in_existing_entry_with_unchanged_manifest(self):
        # rootstock#71: ./retrieval gained builders, package.json untouched.
        self.write(
            "src/a.ts", "export const a = 1;\nexport function lexicalRanked() {}\n"
        )
        self.commit("builders")
        out = self.run_it()
        self.assertIn("src/a.ts (subpath ./a) exports lexicalRanked (new)", out)

    def test_new_module_under_pattern_subpath(self):
        self.write(
            "package.json",
            {
                "name": "@x/pkg",
                "version": "0.1.0",
                "exports": {"./a": "./src/a.ts", "./*": "./src/mods/*.ts"},
            },
        )
        self.commit("pattern")
        git(self.repo, "branch", "-f", "main", "HEAD")
        self.write("src/mods/llm.ts", "export const x = 1;\n")
        self.commit("llm module")
        out = self.run_it()
        self.assertIn("- exports ./llm (new, under ./*) at src/mods/llm.ts", out)
        self.assertIn("docs|surface: exports ./llm (new, under ./*)|", out)

    def test_refactor_has_no_surface(self):
        self.write("src/a.ts", "const inner = 1;\nexport const a = inner;\n")
        self.commit("refactor")
        out = self.run_it()
        self.assertTrue(out.startswith("docs|surface: none|rule: none found"), out)
        self.assertNotIn("surface:\n", out)

    def test_docs_rule_headings_skip_managed_block_and_fences(self):
        self.write("AGENTS.md", AGENTS)
        self.commit("agents")
        rules = ds.docs_rules(self.repo)
        self.assertEqual(rules, [("AGENTS.md", "Docs discipline", 3)])
        first = self.run_it().splitlines()[0]
        self.assertIn('rule: AGENTS.md "Docs discipline" (line 3)', first)

    def test_block_pointer_adds_a_rule_in_another_file(self):
        # sdlc 4.37's `- rules:` pointer (sharpen#111); a pointer to a heading
        # the scan already found, or to one that doesn't exist, adds nothing.
        self.write(
            "AGENTS.md",
            "# x\n\n## Docs discipline\n\nrule\n\n<!-- sdlc:begin -->\n### Docs\n"
            '- rules: AGENTS.md "Docs discipline"; docs/STYLE.md "Writing rules"; '
            'docs/STYLE.md "Gone"; docs/STYLE.md "The "docs" list"\n<!-- sdlc:end -->\n'
            "\n~~~md\n## Fenced docs example\n~~~\n",
        )
        self.write(
            "docs/STYLE.md", '# Style\n\n## Writing rules\n\n## The "docs" list\n'
        )
        self.commit("pointer")
        self.assertEqual(
            ds.docs_rules(self.repo),
            [
                ("AGENTS.md", "Docs discipline", 3),
                ("docs/STYLE.md", "Writing rules", 3),
                ("docs/STYLE.md", 'The "docs" list', 5),
            ],
        )

    def test_dangling_pointer_matches_no_paragraph_or_block_heading(self):
        # A renamed heading leaves the pointer dangling: its text on a plain
        # line, the block's own `### Docs` or a path outside the worktree is
        # not a rule.
        self.write(
            "AGENTS.md",
            "# x\n\nDocs discipline\n\n<!-- sdlc:begin -->\n### Docs\n"
            '- rules: AGENTS.md "Docs discipline"; AGENTS.md "Docs"; '
            '../outside.md "Docs"\n<!-- sdlc:end -->\n',
        )
        self.commit("dangling")
        self.assertEqual(ds.docs_rules(self.repo), [])

    def test_indented_pointer_is_read_like_sdlc_reads_it(self):
        self.write(
            "AGENTS.md",
            '# x\n\n<!-- sdlc:begin -->\n  - rules: docs/STYLE.md "Writing rules"\n'
            "<!-- sdlc:end -->\n",
        )
        self.write("docs/STYLE.md", "# Style\n\n## Writing rules\n")
        self.commit("indented")
        self.assertEqual(
            ds.docs_rules(self.repo), [("docs/STYLE.md", "Writing rules", 3)]
        )

    def test_docs_only_diff(self):
        self.write("README.md", "# pkg\n\nmore words\n")
        self.write("docs/guide.md", "# guide\n")
        self.commit("docs")
        out = self.run_it()
        self.assertIn("docs-only: yes", out)
        self.assertIn("- README.md: touched", out)
        self.assertIn("- docs/guide.md: touched", out)

    def test_docs_only_matches_sdlc_classifier(self):
        # sdlc requires the docs review for prose anywhere and raster assets
        # (sharpen#110), so the docs-only mode must fire on the same diffs.
        self.write("guides/setup.md", "# setup\n")
        self.write("img/shot.png", "png\n")
        self.commit("docs")
        self.assertIn("docs-only: yes", self.run_it())
        self.write("img/diagram.svg", "<svg/>\n")
        self.commit("svg")
        self.assertNotIn("docs-only", self.run_it())

    def test_prompt_markdown_is_not_docs_only(self):
        # A command or skill prompt is code to its agent: keep the full review.
        self.write("plugins/x/commands/do.md", "do the thing\n")
        self.commit("prompt")
        self.assertNotIn("docs-only", self.run_it())
        for p in ("plugins/x/skills/a/SKILL.md", ".claude/agents/r.md"):
            self.assertFalse(ds.is_docs_only_path(p), p)
        self.assertTrue(ds.is_docs_only_path("plugins/x/skills/a/README.md"))

    def test_version_bin_peer_and_removed_subpath(self):
        self.write(
            "package.json",
            {
                "name": "@x/pkg",
                "version": "0.2.0",
                "bin": "./cli.js",
                "peerDependencies": {"pdf-lib": "^1"},
                "exports": {},
            },
        )
        self.commit("bump")
        out = self.run_it()
        self.assertIn("- exports ./a (removed)", out)
        self.assertIn("- bin pkg (new) at cli.js", out)
        self.assertIn("- peer pdf-lib (new)", out)
        self.assertIn("- version 0.1.0 -> 0.2.0", out)

    def test_string_exports_is_the_root_subpath(self):
        self.assertEqual(ds._exports({"exports": "./index.js"}), {".": "./index.js"})
        self.assertEqual(
            ds._exports({"exports": {"import": "./i.mjs", "require": "./r.cjs"}}),
            {".": "./i.mjs"},
        )

    def test_pyproject_scripts_and_version(self):
        self.write("pyproject.toml", '[project]\nname = "p"\nversion = "1.0"\n')
        self.commit("py")
        git(self.repo, "checkout", "-q", "-b", "py2")
        self.write(
            "pyproject.toml",
            '[project]\nname = "p"\nversion = "1.1"\n\n[project.scripts]\np = "p.cli:main"\n',
        )
        self.commit("py2")
        out = self.run_it(base="feature")
        self.assertIn("- script p (new)", out)
        self.assertIn("- version 1.0 -> 1.1", out)

    def test_working_tree_without_base(self):
        self.write(
            "package.json",
            {
                "name": "@x/pkg",
                "version": "0.1.0",
                "exports": {"./a": "./src/a.ts", "./b": "./b.ts"},
            },
        )
        out = ds.render(ds.collect(self.repo))
        self.assertIn("exports ./b (new)", out)

    def test_unparseable_manifest_is_named_not_fatal(self):
        self.write("package.json", "{ nope")
        self.commit("broken")
        self.assertIn("package.json (unparseable JSON)", self.run_it())

    def test_comments_in_export_list_are_not_names(self):
        names = ds.exported_names(
            "export {\n  a, // the first\n  /* old, */ b,\n} from './x';\n"
        )
        self.assertEqual(names, {"a", "b"})

    def test_fixture_manifest_is_not_surface(self):
        self.write(
            "tests/fixtures/app/package.json",
            {"name": "f", "version": "9.9.9", "exports": {"./x": "./x.ts"}},
        )
        self.commit("fixture")
        out = self.run_it()
        self.assertTrue(out.startswith("docs|surface: none|"), out)

    def test_nested_manifest_lists_its_own_readme(self):
        self.write("packages/sub/README.md", "# sub\n")
        self.write("packages/sub/package.json", {"name": "sub", "version": "1.0.0"})
        self.commit("sub")
        git(self.repo, "checkout", "-q", "-b", "sub2")
        self.write("packages/sub/package.json", {"name": "sub", "version": "1.1.0"})
        self.commit("bump sub")
        out = self.run_it(base="feature")
        self.assertIn("- packages/sub/package.json version 1.0.0 -> 1.1.0", out)
        self.assertIn("- packages/sub/README.md: not touched", out)

    def test_non_ascii_manifest_path_is_read(self):
        self.write("pkg é/package.json", {"name": "e", "version": "1.0.0"})
        self.commit("accented")
        self.assertIn("- pkg é/package.json version none -> 1.0.0", self.run_it())

    def test_invalid_utf8_manifest_does_not_crash(self):
        path = os.path.join(self.repo, "package.json")
        with open(path, "wb") as fh:
            fh.write(b'{"name": "@x/pkg", "version": "0.3.0", "description": "\xe9"}')
        self.commit("latin-1 byte")
        self.assertIn("- version 0.1.0 -> 0.3.0", self.run_it())

    def test_bad_base_exits_2(self):
        self.assertEqual(ds.main(["--worktree", self.repo, "--base", "nope"]), 2)

    def test_main_prints_and_rejects_unknown_flags(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(ds.main(["--path", self.repo, "--base", "main"]), 0)
        self.assertTrue(out.getvalue().startswith("docs|surface: none|"))
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(ds.main(["--bogus"]), 2)
        self.assertIn("(--bogus?)", err.getvalue())

    def test_script_entry_point_exits_with_main(self):
        script = os.path.join(HERE, "..", "scripts", "docs_surface.py")
        argv = ["docs_surface.py", "--worktree", self.repo, "--base", "nope"]
        with mock.patch("sys.argv", argv), mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                runpy.run_path(script, run_name="__main__")
        self.assertEqual(cm.exception.code, 2)

    def test_conditions_without_known_keys_and_bad_exports(self):
        self.assertEqual(ds._target({"deno": {"x": "./d.ts"}}), "./d.ts")
        self.assertEqual(ds._target({"deno": 3}), "")
        self.assertEqual(ds._exports({"exports": ["./a.js"]}), {})

    def test_retargeted_subpath_and_export_star(self):
        self.write(
            "package.json",
            {"name": "@x/pkg", "version": "0.1.0", "exports": {"./a": "./src/b.ts"}},
        )
        self.write(
            "src/b.ts", "export * from './a';\nexport * as extra from './extra';\n"
        )
        self.commit("retarget")
        out = self.run_it()
        self.assertIn("- exports ./a (changed) at src/b.ts", out)
        self.assertIn("exports * from ./a, extra (new)", out)

    def test_many_items_summarize_the_rest(self):
        self.write(".gitignore", "*.js\n")
        subs = {f"./s{i}": f"./s{i}.js" for i in range(8)}
        self.write(
            "package.json", {"name": "@x/pkg", "version": "0.1.0", "exports": subs}
        )
        self.commit("many")
        first = self.run_it().splitlines()[0]
        self.assertIn(f"; +{9 - ds.SUMMARY_CAP} more;", first)
        self.assertIn(f"- +{8 - ds.SUMMARY_CAP} more", self.run_it())

    def test_ignored_export_target_is_named_not_silent(self):
        # A built dist/ entry: source changes behind it never show as names.
        # A target that is merely absent (./gone) is not build output.
        self.write(".gitignore", "dist/\n")
        self.write(
            "package.json",
            {
                "name": "@x/pkg",
                "version": "0.1.0",
                "exports": {
                    "./a": "./src/a.ts",
                    "./cli": "./dist/cli.js",
                    "./gone": "./src/gone.ts",
                },
            },
        )
        self.commit("dist entry")
        git(self.repo, "branch", "-f", "main", "HEAD")
        self.write("src/cli.ts", "export function run() {}\n")
        self.commit("cli source")
        out = self.run_it()
        self.assertTrue(
            out.startswith(
                "docs|surface: none; 1 export target git-ignored, names not read|"
            ),
            out,
        )
        self.assertIn("- ./cli -> dist/cli.js", out)
        self.assertNotIn("./gone ->", out)

    def test_check_ignore_failure_is_a_git_error(self):
        proc = subprocess.CompletedProcess([], 128, "", "fatal: boom")
        with mock.patch.object(ds, "_run_git", return_value=proc):
            with self.assertRaises(ds.GitError):
                ds._built_targets(self.repo, {"dist/a.js": "./a"})

    def test_deleted_manifest_in_working_tree_is_skipped(self):
        self.write("packages/sub/package.json", {"name": "sub", "version": "1.0.0"})
        self.commit("sub")
        os.remove(os.path.join(self.repo, "packages/sub/package.json"))
        out = ds.render(ds.collect(self.repo))
        self.assertTrue(out.startswith("docs|surface: none|"), out)


if __name__ == "__main__":
    unittest.main()
