#!/usr/bin/env python3
"""
Tests for scripts/check-marketplace.py.

check-marketplace.py resolves its own ROOT from `__file__`'s location, not
cwd — so these tests build a throwaway marketplace under a tempdir and copy
the real script into it, rather than trying to monkeypatch a module-level
constant. That also means each test runs the checker exactly the way it's
meant to run: as a standalone script sitting in its own repo.

Run: python3 scripts/tests/test_check_marketplace.py
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKER = os.path.join(HERE, "..", "check-marketplace.py")
GENERATE_SKILL = os.path.join(HERE, "..", "generate-skill.py")
FRONTMATTER = os.path.join(HERE, "..", "frontmatter.py")


def _load_checker():
    """check-marketplace.py as a module (its filename has a dash). Its ROOT is
    this repo, so `_load_hosts()` reads the real hosts.py."""
    spec = importlib.util.spec_from_file_location("checker", CHECKER)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    return checker


def make_marketplace(plugins):
    """A tempdir laid out like this repo: .claude-plugin/marketplace.json,
    plugins/<name>/.claude-plugin/plugin.json, and a copy of the real
    checker under scripts/ (plus generate-skill.py/frontmatter.py, since
    check_skills imports the former via importlib — its filename has a dash
    so it can't be a normal `import`). `plugins` is {name: {"version": ...,
    "hooks": {...} or None, "hook_scripts": {filename: source}, "commands":
    {filename: source}}}."""
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "scripts"))
    os.makedirs(os.path.join(root, ".claude-plugin"))
    shutil.copy(CHECKER, os.path.join(root, "scripts", "check-marketplace.py"))
    shutil.copy(GENERATE_SKILL, os.path.join(root, "scripts", "generate-skill.py"))
    shutil.copy(FRONTMATTER, os.path.join(root, "scripts", "frontmatter.py"))
    entries = []
    for name, spec in plugins.items():
        pdir = os.path.join(root, "plugins", name)
        os.makedirs(os.path.join(pdir, ".claude-plugin"))
        version = spec.get("version", "1.0.0")
        with open(os.path.join(pdir, ".claude-plugin", "plugin.json"), "w") as f:
            json.dump({"name": name, "version": version}, f)
        # Every plugin is also a pi package now; the checker validates the
        # `pi` manifest, so a fixture needs a valid (if empty) one by default.
        # `spec["pi"]` lets a test add skills/extensions entries that must
        # resolve to real files/dirs on disk.
        pi_manifest = {
            "name": name,
            "version": version,
            "keywords": ["pi-package"],
            # `spec["pi"]` replaces the whole nested manifest (skills +
            # extensions), so a test can supply entries that must resolve.
            "pi": spec.get("pi", {"skills": [], "extensions": []}),
        }
        with open(os.path.join(pdir, "package.json"), "w") as f:
            json.dump(pi_manifest, f)
        # Every plugin ships an OpenCode plugin file too. `spec["opencode"]`
        # replaces its source; None leaves the opencode/ folder out.
        oc_source = spec.get("opencode", "export const P = async () => ({});\n")
        if oc_source is not None:
            os.makedirs(os.path.join(pdir, "opencode"))
            with open(os.path.join(pdir, "opencode", "plugin.ts"), "w") as f:
                f.write(oc_source)
        entries.append(
            {"name": name, "source": f"./plugins/{name}", "version": version}
        )
    # Top-level pi bundle (pi's analog of the marketplace listing).
    with open(os.path.join(root, "package.json"), "w") as f:
        json.dump(
            {
                "name": "test-marketplace",
                "version": "1.0.0",
                "keywords": ["pi-package"],
                "pi": {"skills": [], "extensions": []},
            },
            f,
        )
        if spec.get("hooks") is not None:
            hdir = os.path.join(pdir, "hooks")
            os.makedirs(hdir, exist_ok=True)
            with open(os.path.join(hdir, "hooks.json"), "w") as f:
                json.dump(spec["hooks"], f)
        for fn, source in spec.get("hook_scripts", {}).items():
            sdir = os.path.join(pdir, "scripts")
            os.makedirs(sdir, exist_ok=True)
            with open(os.path.join(sdir, fn), "w") as f:
                f.write(source)
        for fn, source in spec.get("commands", {}).items():
            cdir = os.path.join(pdir, "commands")
            os.makedirs(cdir, exist_ok=True)
            with open(os.path.join(cdir, fn), "w") as f:
                f.write(source)
    with open(os.path.join(root, ".claude-plugin", "marketplace.json"), "w") as f:
        json.dump({"plugins": entries}, f)
    return root


def run(root):
    return subprocess.run(
        [sys.executable, os.path.join(root, "scripts", "check-marketplace.py")],
        cwd=root,
        capture_output=True,
    )


def run_without_stdlib_module_names(root):
    """Simulate Python <3.10 (no sys.stdlib_module_names) by deleting the
    attribute before the checker's module-level code runs, then executing it
    via runpy so `__file__`/ROOT resolution stays identical to a real run."""
    driver = (
        "import runpy, sys\n"
        "if hasattr(sys, 'stdlib_module_names'):\n"
        "    del sys.stdlib_module_names\n"
        f"runpy.run_path({os.path.join(root, 'scripts', 'check-marketplace.py')!r}, "
        "run_name='__main__')\n"
    )
    return subprocess.run([sys.executable, "-c", driver], cwd=root, capture_output=True)


class CleanMarketplaceTest(unittest.TestCase):
    def test_minimal_plugin_passes(self):
        root = make_marketplace({"foo": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())


class HookEventNameTest(unittest.TestCase):
    def test_unknown_event_name_warns_but_does_not_fail(self):
        root = make_marketplace(
            {
                "foo": {
                    "hooks": {
                        "hooks": {"PreToolUser": [{"matcher": "Bash", "hooks": []}]}
                    },
                }
            }
        )
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("WARN", out)
        self.assertIn("PreToolUser", out)

    def test_known_event_names_are_quiet(self):
        root = make_marketplace(
            {
                "foo": {
                    "hooks": {
                        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]}
                    },
                }
            }
        )
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("WARN", out)


class SkillsTest(unittest.TestCase):
    """check_skills calls generate_skill.check_one() in-process (see
    check-marketplace.py) — a commands/*.md file with no matching, up-to-date
    skills/<name>/SKILL.md must fail the overall check."""

    COMMAND_SOURCE = '---\ndescription: "Does foo."\n---\n\nBody.\n'

    def test_plugin_with_no_commands_dir_is_unaffected(self):
        root = make_marketplace({"foo": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_missing_skill_md_is_an_error(self):
        root = make_marketplace({"foo": {"commands": {"bar.md": self.COMMAND_SOURCE}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("missing", out)
        self.assertIn("bar", out)

    def test_up_to_date_skill_md_passes(self):
        root = make_marketplace({"foo": {"commands": {"bar.md": self.COMMAND_SOURCE}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        subprocess.run(
            [
                sys.executable,
                os.path.join(root, "scripts", "generate-skill.py"),
                "--write-all-in",
                os.path.join(root, "plugins", "foo"),
            ],
            check=True,
            capture_output=True,
        )
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_stale_skill_md_is_an_error(self):
        root = make_marketplace({"foo": {"commands": {"bar.md": self.COMMAND_SOURCE}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        skill_dir = os.path.join(root, "plugins", "foo", "skills", "bar")
        os.makedirs(skill_dir)
        with open(os.path.join(skill_dir, "SKILL.md"), "w") as f:
            f.write('---\nname: bar\ndescription: "stale"\n---\n\nOld body.\n')
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("stale", out)

    def test_malformed_command_frontmatter_is_an_error_not_a_crash(self):
        # check_skills's `except (OSError, ValueError)` branch — a command
        # file generate_skill.check_one() can't even parse must surface as
        # a normal collected error, not an uncaught traceback that aborts
        # the whole marketplace check.
        root = make_marketplace(
            {
                "foo": {
                    "commands": {
                        "broken.md": '---\nargument-hint: "[--x]"\n---\n\nBody.\n'
                    }
                }
            }
        )
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("no `description`", out)


class SkillNameCollisionTest(unittest.TestCase):
    """pi and OpenCode register skills by bare name, so two plugins shipping
    skills/<same>/SKILL.md must fail the check."""

    def _with_skills(self, skills_by_plugin):
        root = make_marketplace({name: {} for name in skills_by_plugin})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for name, skills in skills_by_plugin.items():
            for skill in skills:
                sdir = os.path.join(root, "plugins", name, "skills", skill)
                os.makedirs(sdir)
                with open(os.path.join(sdir, "SKILL.md"), "w") as f:
                    f.write('---\nname: {}\ndescription: "x"\n---\n'.format(skill))
        return run(root)

    def test_same_skill_name_in_two_plugins_is_an_error(self):
        r = self._with_skills({"foo": ["audit", "gate"], "bar": ["audit"]})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn(
            "skill 'audit' is shipped by more than one plugin (bar, foo)", out
        )
        self.assertNotIn("'gate'", out)

    def test_distinct_skill_names_pass(self):
        r = self._with_skills({"foo": ["audit"], "bar": ["survey"]})
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_a_dir_without_skill_md_is_not_a_skill(self):
        root = make_marketplace({"foo": {}, "bar": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for name in ("foo", "bar"):
            os.makedirs(os.path.join(root, "plugins", name, "skills", "audit"))
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())


class ReferenceFileTest(unittest.TestCase):
    """A command that cites skills/<name>/references/<file>.md must find that
    file in its plugin, or every run takes the "could not read" fallback."""

    COMMAND_SOURCE = (
        '---\ndescription: "Does foo."\n---\n\n'
        "Read `${FOO_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/skills/bar/references/"
        "rules.md`, or `${FOO_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/skills/bar/"
        "references/<file>` under it, or `references/<file>` next to this "
        "SKILL.md.\n"
    )

    def _run_with(self, reference_files, body="# Rules\n"):
        root = make_marketplace({"foo": {"commands": {"bar.md": self.COMMAND_SOURCE}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        plugin = os.path.join(root, "plugins", "foo")
        subprocess.run(
            [
                sys.executable,
                os.path.join(root, "scripts", "generate-skill.py"),
                "--write-all-in",
                plugin,
            ],
            check=True,
            capture_output=True,
        )
        refs = os.path.join(plugin, "skills", "bar", "references")
        os.makedirs(refs)
        for fn in reference_files:
            with open(os.path.join(refs, fn), "w") as f:
                f.write(body)
        return run(root)

    def test_missing_reference_file_is_an_error(self):
        r = self._run_with(["other.md"])
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn(
            "commands/bar.md cites skills/bar/references/rules.md, which does "
            "not exist",
            out,
        )

    def test_existing_reference_file_passes_and_placeholders_are_ignored(self):
        r = self._run_with(["rules.md"])
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_a_reference_file_citing_a_missing_one_is_an_error(self):
        r = self._run_with(["rules.md"], "See `skills/bar/references/gone.md`.\n")
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn(
            "skills/bar/references/rules.md cites skills/bar/references/gone.md",
            out,
        )


class HookScriptImportTest(unittest.TestCase):
    def _with_hook_script(self, source):
        return make_marketplace(
            {
                "foo": {
                    "hooks": {
                        "hooks": {
                            "PreToolUse": [
                                {
                                    "matcher": "Bash",
                                    "hooks": [
                                        {
                                            "type": "command",
                                            "command": (
                                                'python3 "${CLAUDE_PLUGIN_ROOT}'
                                                '/scripts/hook.py"'
                                            ),
                                        }
                                    ],
                                }
                            ]
                        }
                    },
                    "hook_scripts": {"hook.py": source},
                }
            }
        )

    def test_stdlib_import_is_fine(self):
        root = self._with_hook_script("import json\nimport os\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_existing_sibling_module_is_fine(self):
        root = self._with_hook_script("import helper\n")
        with open(
            os.path.join(root, "plugins", "foo", "scripts", "helper.py"), "w"
        ) as f:
            f.write("X = 1\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_missing_sibling_module_is_an_error(self):
        root = self._with_hook_script("import gate_store as gs\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("gate_store", out)

    def test_third_party_import_is_an_error(self):
        # Not just "missing sibling" — an unambiguous third-party package
        # name (never plausibly a same-directory sibling) must still be
        # flagged, matching this repo's pure-stdlib-hooks convention.
        root = self._with_hook_script("import yaml\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("yaml", out)

    def test_without_stdlib_module_names_stdlib_imports_pass(self):
        # Python <3.10 has no sys.stdlib_module_names (macOS system python3
        # is 3.9). The checker falls back to locating modules instead of
        # skipping, so stdlib imports, built-ins included, still pass.
        root = self._with_hook_script(
            "import json, os, subprocess, sys, sqlite3\nfrom collections import deque\n"
        )
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run_without_stdlib_module_names(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("WARN", out)

    def test_without_stdlib_module_names_third_party_is_still_an_error(self):
        root = self._with_hook_script("import yaml\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run_without_stdlib_module_names(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("yaml", out)

    def test_without_stdlib_module_names_missing_sibling_is_still_an_error(self):
        root = self._with_hook_script("import gate_store_typo as gs\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run_without_stdlib_module_names(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("gate_store_typo", out)

    def test_from_import_of_missing_sibling_is_an_error(self):
        root = self._with_hook_script("from helper import thing\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 1, r.stdout.decode())

    def test_relative_import_is_not_flagged(self):
        # level > 0 ("from . import x") isn't a same-directory sibling
        # lookup by our convention — not this checker's concern.
        root = self._with_hook_script("from . import helper\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_docstring_prose_is_not_mistaken_for_an_import(self):
        # Regression: a line-anchored regex over raw text previously matched
        # "from committing to main by habit" inside a real docstring.
        source = (
            '"""\n'
            "This hook stops an agent from committing to main by habit.\n"
            '"""\n'
            "import json\n"
        )
        root = self._with_hook_script(source)
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_syntax_error_is_not_this_checkers_job(self):
        # A real syntax error is py_compile's/the test suite's problem, not
        # something this checker should crash or falsely report on.
        root = self._with_hook_script("def broken(:\n")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())


class PiManifestTest(unittest.TestCase):
    """The checker now validates each plugin's `pi` package.json manifest and
    the top-level pi bundle (docs/pi.md)."""

    def test_missing_package_json_is_an_error(self):
        root = make_marketplace({"foo": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        os.remove(os.path.join(root, "plugins", "foo", "package.json"))
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("package.json", out)

    def test_package_json_without_pi_key_is_an_error(self):
        root = make_marketplace({"foo": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with open(os.path.join(root, "plugins", "foo", "package.json"), "w") as f:
            json.dump({"name": "foo", "version": "1.0.0"}, f)
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("no `pi` manifest", out)

    def test_pi_version_drift_is_an_error(self):
        root = make_marketplace({"foo": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with open(os.path.join(root, "plugins", "foo", "package.json"), "w") as f:
            json.dump(
                {
                    "name": "foo",
                    "version": "9.9.9",
                    "keywords": ["pi-package"],
                    "pi": {"skills": [], "extensions": []},
                },
                f,
            )
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("version drift", out)

    def _set_bundle_version(self, root, version):
        path = os.path.join(root, "package.json")
        with open(path) as f:
            pkg = json.load(f)
        pkg["version"] = version
        with open(path, "w") as f:
            json.dump(pkg, f)

    def test_bundle_version_drift_from_sdlc_is_an_error(self):
        # The bundle sat at 4.12.1 while sdlc was 4.13.0 and nothing noticed.
        root = make_marketplace({"sdlc": {"version": "4.13.0"}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self._set_bundle_version(root, "4.12.1")
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("top-level package.json: version drift", out)
        self.assertIn("4.13.0", out)

    def test_bundle_version_matching_sdlc_passes(self):
        root = make_marketplace(
            {"sdlc": {"version": "4.13.0"}, "grumpy": {"version": "2.8.0"}}
        )
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self._set_bundle_version(root, "4.13.0")
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_bundle_version_is_unchecked_without_sdlc(self):
        # A marketplace that doesn't list the tracked plugin has nothing to
        # compare against (the fixture bundle is 1.0.0, foo is 2.0.0).
        root = make_marketplace({"foo": {"version": "2.0.0"}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_valid_pi_manifest_passes(self):
        # A real skills dir + extension file (which references a real hook
        # script) must pass cleanly.
        spec = {
            "pi": {
                "skills": ["./skills"],
                "extensions": ["./extensions/hooks.ts"],
            }
        }
        root = make_marketplace({"foo": spec})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        pdir = os.path.join(root, "plugins", "foo")
        os.makedirs(os.path.join(pdir, "skills", "bar"))
        with open(os.path.join(pdir, "skills", "bar", "SKILL.md"), "w") as f:
            f.write("---\nname: bar\ndescription: x\n---\n\nBody.\n")
        os.makedirs(os.path.join(pdir, "extensions"))
        with open(os.path.join(pdir, "extensions", "hooks.ts"), "w") as f:
            f.write('runHook("scripts/hook.py")\n')
        os.makedirs(os.path.join(pdir, "scripts"))
        with open(os.path.join(pdir, "scripts", "hook.py"), "w") as f:
            f.write("import json\n")
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_plugin_without_an_opencode_plugin_is_an_error(self):
        root = make_marketplace({"foo": {"opencode": None}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(b"no OpenCode plugin", r.stdout)

    def test_opencode_plugin_referencing_missing_script_is_an_error(self):
        root = make_marketplace({"foo": {"opencode": 'runHook("gone.py", {}, d);\n'}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        r = run(root)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(
            b"OpenCode plugin opencode/plugin.ts references missing hook script gone.py",
            r.stdout,
        )

    def test_extension_referencing_missing_script_is_an_error(self):
        # The real extensions pass bare filenames to runHook/runGuard (not
        # `scripts/...` paths), so the checker must catch a bare reference to
        # a script that doesn't exist anywhere.
        spec = {"pi": {"extensions": ["./extensions/hooks.ts"]}}
        root = make_marketplace({"foo": spec})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        pdir = os.path.join(root, "plugins", "foo")
        os.makedirs(os.path.join(pdir, "extensions"))
        with open(os.path.join(pdir, "extensions", "hooks.ts"), "w") as f:
            f.write('runHook("ghost.py")\n')
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("ghost.py", out)

    def test_extension_referencing_hooks_script_is_fine(self):
        # guardrails' script lives under hooks/, not scripts/ — a bare ref to
        # it must resolve there, not false-error.
        spec = {"pi": {"extensions": ["./extensions/hooks.ts"]}}
        root = make_marketplace({"foo": spec})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        pdir = os.path.join(root, "plugins", "foo")
        os.makedirs(os.path.join(pdir, "extensions"))
        os.makedirs(os.path.join(pdir, "hooks"))
        with open(os.path.join(pdir, "extensions", "hooks.ts"), "w") as f:
            f.write('runGuard("_block-main-commits.py")\n')
        with open(os.path.join(pdir, "hooks", "_block-main-commits.py"), "w") as f:
            f.write("import json\n")
        r = run(root)
        self.assertEqual(r.returncode, 0, r.stdout.decode())


class PluginRootSpellingTest(unittest.TestCase):
    """check_plugin_roots: every plugin path leads with the plugin's own
    variable and falls back to the BRACED shared name (docs/hosts.md)."""

    def _run_with(self, plugin, body):
        source = '---\ndescription: "Does foo."\n---\n\n' + body + "\n"
        root = make_marketplace({plugin: {"commands": {"bar.md": source}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        subprocess.run(
            [
                sys.executable,
                os.path.join(root, "scripts", "generate-skill.py"),
                "--write-all-in",
                os.path.join(root, "plugins", plugin),
            ],
            check=True,
            capture_output=True,
        )
        return run(root)

    def test_own_variable_with_braced_fallback_passes(self):
        r = self._run_with(
            "grumpy",
            'python3 "${GRUMPY_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/x.py"',
        )
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_unbraced_shared_variable_is_an_error(self):
        # Empty in Claude Code's agent shell: the bug this check exists for.
        r = self._run_with("sdlc", 'python3 "$CLAUDE_PLUGIN_ROOT/scripts/x.py"')
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("SDLC_PLUGIN_ROOT", out)

    def test_bare_braced_shared_variable_is_an_error(self):
        # Fine on Claude Code, wrong on pi, which sets no shared value.
        r = self._run_with("sdlc", "Read `${CLAUDE_PLUGIN_ROOT}/templates/x.md`.")
        self.assertEqual(r.returncode, 1, r.stdout.decode())

    def test_unbraced_fallback_inside_own_variable_is_an_error(self):
        # The sdlc-guardrails guard command shipped exactly this.
        r = self._run_with(
            "sdlc-guardrails",
            'PLUGIN_ROOT="${GUARDRAILS_PLUGIN_ROOT:-$CLAUDE_PLUGIN_ROOT}"',
        )
        self.assertEqual(r.returncode, 1, r.stdout.decode())

    def test_own_variable_without_fallback_is_an_error(self):
        # Empty on Claude Code and Codex: resolves to /scripts/x.py.
        r = self._run_with("sdlc", 'python3 "$SDLC_PLUGIN_ROOT/scripts/x.py"')
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}", out)

    def test_braced_own_variable_without_fallback_is_an_error(self):
        r = self._run_with("sdlc", 'cat "${SDLC_PLUGIN_ROOT}/x"')
        self.assertEqual(r.returncode, 1, r.stdout.decode())

    def test_another_plugins_variable_is_an_error(self):
        r = self._run_with(
            "grumpy",
            'python3 "${SDLC_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/x.py"',
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("another plugin", out)

    def test_multi_word_prefix_without_fallback_is_an_error(self):
        # `foo-bar` -> FOO_BAR: the prefix carries an underscore.
        r = self._run_with("foo-bar", 'python3 "$FOO_BAR_PLUGIN_ROOT/scripts/x.py"')
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("${FOO_BAR_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}", out)

    def test_multi_word_prefix_with_braced_fallback_passes(self):
        r = self._run_with(
            "foo-bar",
            'python3 "${FOO_BAR_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/x.py"',
        )
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_another_plugins_multi_word_variable_is_an_error(self):
        r = self._run_with(
            "grumpy",
            'python3 "${FOO_BAR_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}/scripts/x.py"',
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("another plugin's root variable $FOO_BAR_PLUGIN_ROOT", out)

    def test_prose_naming_the_variable_without_dollar_is_fine(self):
        r = self._run_with(
            "sdlc", "Claude Code fills in the braced `CLAUDE_PLUGIN_ROOT` name."
        )
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_this_repo_passes(self):
        r = subprocess.run([sys.executable, CHECKER], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_a_skill_reference_file_is_checked(self):
        # references/*.md are hand-written, not generated, so a bad path
        # there must fail like one in the command it was moved out of.
        source = '---\ndescription: "Does foo."\n---\n\nBody.\n'
        root = make_marketplace({"sdlc": {"commands": {"bar.md": source}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        plugin = os.path.join(root, "plugins", "sdlc")
        subprocess.run(
            [
                sys.executable,
                os.path.join(root, "scripts", "generate-skill.py"),
                "--write-all-in",
                plugin,
            ],
            check=True,
            capture_output=True,
        )
        refs = os.path.join(plugin, "skills", "bar", "references")
        os.makedirs(refs)
        with open(os.path.join(refs, "rules.md"), "w") as f:
            f.write('python3 "$CLAUDE_PLUGIN_ROOT/scripts/x.py"\n')
        r = run(root)
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("skills/bar/references/rules.md:1:", out)
        self.assertIn("SDLC_PLUGIN_ROOT", out)


class HostsMatrixTest(unittest.TestCase):
    """check_hosts_matrix: docs/hosts.md's generated table must match
    plugins/sdlc/scripts/hosts.py, the only staleness check for it."""

    def _root_with_doc(self, doc_text):
        root = make_marketplace({"sdlc": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        scripts = os.path.join(root, "plugins", "sdlc", "scripts")
        os.makedirs(scripts)
        shutil.copy(
            os.path.join(HERE, "..", "..", "plugins", "sdlc", "scripts", "hosts.py"),
            scripts,
        )
        os.makedirs(os.path.join(root, "docs"))
        with open(os.path.join(root, "docs", "hosts.md"), "w", encoding="utf-8") as f:
            f.write(doc_text)
        return root

    def test_stale_matrix_is_an_error(self):
        begin = "<!-- hosts:begin (generated by plugins/sdlc/scripts/hosts.py; do not edit) -->"
        r = run(self._root_with_doc(f"x\n{begin}\nold\n<!-- hosts:end -->\n"))
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("support matrix is stale", out)

    def test_missing_markers_is_an_error(self):
        r = run(self._root_with_doc("# no markers\n"))
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("markers not found", out)


class HostListTest(unittest.TestCase):
    """check_host_lists: a prose sentence that lists two or more native hosts
    must name every native host in hosts.HOSTS."""

    def _run_with(self, files, hosts_patch=None, latin1=(), dangling=()):
        """A fixture repo holding `files` ({relpath: text}) and a copy of the
        real hosts.py, edited by `hosts_patch` when given. docs/hosts.md is
        the real page unless `files` names one, with its matrix re-rendered
        so check_hosts_matrix stays quiet. Paths in `latin1` are written in
        Latin-1, to stand in for a stray non-UTF-8 file. Each path in
        `dangling` is a symlink to nothing, a doc that cannot be opened."""
        root = make_marketplace({"sdlc": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        scripts = os.path.join(root, "plugins", "sdlc", "scripts")
        os.makedirs(scripts)
        real_hosts = os.path.join(
            HERE, "..", "..", "plugins", "sdlc", "scripts", "hosts.py"
        )
        with open(real_hosts, encoding="utf-8") as f:
            source = f.read()
        if hosts_patch:
            source = hosts_patch(source)
        with open(os.path.join(scripts, "hosts.py"), "w", encoding="utf-8") as f:
            f.write(source)
        ns = {}
        try:
            code = compile(source, real_hosts, "exec")
        except SyntaxError:
            # A broken copy is the checker's to report; render with the real one.
            with open(real_hosts, encoding="utf-8") as f:
                code = compile(f.read(), real_hosts, "exec")
        exec(code, ns)
        files = dict(files)
        if "docs/hosts.md" not in files:
            # The real page: it holds the sentences the real allowlist names.
            real_doc = os.path.join(HERE, "..", "..", "docs", "hosts.md")
            with open(real_doc, encoding="utf-8") as f:
                files["docs/hosts.md"] = f.read()
        files["docs/hosts.md"] = ns["splice_matrix"](files["docs/hosts.md"])
        for rel, text in files.items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            encoding = "latin-1" if rel in latin1 else "utf-8"
            with open(path, "w", encoding=encoding) as f:
                f.write(text)
        for rel in dangling:
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            os.symlink(os.path.join(root, "no-such-target"), path)
        return run(root)

    def test_every_native_host_passes(self):
        r = self._run_with(
            {"docs/a.md": "It runs on Claude Code, Codex, pi and OpenCode.\n"}
        )
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_a_list_missing_a_host_is_an_error(self):
        r = self._run_with(
            {"docs/a.md": "On Claude Code and pi a host event sweeps receipts.\n"}
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("docs/a.md:1: host list leaves out Codex CLI, OpenCode", out)

    def test_a_list_wrapped_over_two_lines_is_still_a_list(self):
        r = self._run_with({"README.md": "Works on Claude Code, Codex\nor pi.\n"})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("leaves out OpenCode", out)

    def test_the_rest_of_the_sentence_can_name_the_others(self):
        text = (
            "Claude Code and Codex through hooks.json, pi through its "
            "extension, OpenCode through its plugin.\n"
        )
        r = self._run_with({"docs/a.md": text})
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_one_host_or_hosts_in_separate_sentences_are_not_lists(self):
        text = "Only pi has a TUI. Codex reads hooks.json.\n"
        r = self._run_with({"docs/a.md": text})
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_code_is_not_prose(self):
        # The fence body and the code span are each a two-host partial list
        # (test_a_code_free_partial_list_is_a_problem shows the checker flags
        # one), so this passes only because both are stripped.
        text = (
            "Run `Codex and pi` here.\n\n"
            "```sh\nClaude Code and pi\n```\n"
            "Set `SHARPEN_HOST=pi`, Codex reads it.\n"
        )
        r = self._run_with({"docs/a.md": text})
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_a_code_free_partial_list_is_a_problem(self):
        checker = _load_checker()
        native = checker._load_hosts().native_hosts()
        self.assertTrue(checker.host_list_problems([(1, "Claude Code and pi")], native))
        self.assertTrue(checker.host_list_problems([(1, "Codex and pi")], native))

    def test_separator_and_name_forms(self):
        checker = _load_checker()
        native = checker._load_hosts().native_hosts()
        cases = [
            ("Claude Code/pi only.", True),
            ("Codex, or pi.", True),
            ("Codex's and pi's hooks.", True),
            ("[Codex](url) and pi.", True),
            ("On *Claude Code* and **pi**.", True),
            ("Claude Code (and pi) record.", True),
            ("Pi and Codex work.", True),
            ("Codex CLI and Codex are the same.", False),
            ("Only pi has a TUI. Codex reads hooks.json.", False),
            ("<!-- Claude Code and pi -->", False),
            ("# Codex and pi\nmore text.", True),
            ("| Codex | pi |", False),
            ("It runs on Claude Code, Codex, pi and OpenCode.", False),
        ]
        for text, is_problem in cases:
            with self.subTest(text=text):
                sentences = list(checker._prose_sentences(text))
                problems = checker.host_list_problems(sentences, native)
                self.assertEqual(bool(problems), is_problem, (sentences, problems))
        # A heading is its own sentence, without its `#`s.
        sentences = list(checker._prose_sentences("# Codex and pi\nmore text."))
        self.assertEqual(sentences, [(1, "Codex and pi"), (2, "more text.")])

    def test_what_hides_prose_is_reported(self):
        checker = _load_checker()
        fence = "unclosed code fence; nothing after it is checked"
        tick = "unbalanced backtick; the paragraph is not checked"
        cases = [
            ("Intro.\n\n```sh\nx\n\nCodex and pi.\n", [(1, "Intro.")], [(3, fence)]),
            ("~~~\n```\nCodex and pi.\n", [], [(1, fence)]),
            ("Ok.\n\nA `b here.\n", [(1, "Ok."), (3, "A `b here.")], [(3, tick)]),
        ]
        for text, sentences, problems in cases:
            with self.subTest(text=text):
                found = []
                got = list(checker._prose_sentences(text, found))
                self.assertEqual((got, found), (sentences, problems))

    def test_sentence_shapes_and_lines(self):
        checker = _load_checker()
        native = checker._load_hosts().native_hosts()
        cases = [
            ("| a | Claude Code and pi |", [(1, "a"), (1, "Claude Code and pi")], 1),
            ("| Codex | pi |", [(1, "Codex"), (1, "pi")], 0),
            ("|---|---|", [], 0),
            (
                "````md\n```sh\nCodex and pi\n```\n````\nTail: Codex and pi.\n",
                [(6, "Tail: Codex and pi.")],
                1,
            ),
            ("https://example.com/pi and Codex", None, 0),
            ("Claude Code/pi only.", None, 1),
            ("PI and Codex work.", None, 0),
            ("Pi and Codex work.", None, 1),
            ("> Codex and\n> pi.", [(1, "Codex and pi.")], 1),
            (
                "<!--\na\nb\n-->\nFirst.\n\nSecond.\n\nThird: Codex and pi.\n",
                [(5, "First."), (7, "Second."), (9, "Third: Codex and pi.")],
                1,
            ),
        ]
        for text, sentences, n_problems in cases:
            with self.subTest(text=text):
                got = list(checker._prose_sentences(text))
                if sentences is not None:
                    self.assertEqual(got, sentences)
                problems = checker.host_list_problems(got, native)
                self.assertEqual(len(problems), n_problems, problems)
                if problems and sentences:
                    self.assertEqual(problems[0][:2], sentences[-1])

    def test_history_and_generated_files_are_not_scanned(self):
        bad = "Works on Claude Code and pi.\n"
        r = self._run_with(
            {
                "plugins/sdlc/CHANGELOG.md": bad,
                "plugins/sdlc/UPDATE.md": bad,
                "plugins/sdlc/skills/x/SKILL.md": bad,
                "plugins/sdlc/tests/fixture/README.md": bad,
                "node_modules/x/README.md": bad,
                "skills/x/SKILL.md": bad,
            }
        )
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_skill_reference_files_are_scanned(self):
        # Hand-written, unlike the generated SKILL.md beside them.
        bad = "Works on Claude Code and pi.\n"
        r = self._run_with(
            {
                "plugins/sdlc/skills/x/references/notes.md": bad,
                "skills/y/references/notes.md": bad,
            }
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn(
            "plugins/sdlc/skills/x/references/notes.md:1: host list leaves out", out
        )
        self.assertIn("skills/y/references/notes.md:1: host list leaves out", out)

    def test_scripts_tests_is_scanned(self):
        # Only tests/ under plugins/ is skipped.
        r = self._run_with(
            {"scripts/tests/x/README.md": "Works on Claude Code and pi.\n"}
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("scripts/tests/x/README.md:1: host list leaves out", out)

    def test_an_allowlisted_subset_passes(self):
        # The real docs/hosts.md names "pi and OpenCode" on purpose, and the
        # real HOST_LIST_ALLOWLIST lets it.
        r = self._run_with({})
        self.assertEqual(r.returncode, 0, r.stdout.decode())

    def test_the_allowlist_is_per_file(self):
        # Verbatim from docs/hosts.md, whose copy the allowlist excuses: this
        # also shows test_an_allowlisted_subset_passes passes only because of
        # the allowlist, not because the sentence is clean.
        text = "pi and OpenCode run the scripts through one runner.\n"
        r = self._run_with({"docs/a.md": text})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("docs/a.md:1: host list leaves out Claude Code, Codex CLI", out)

    def test_a_stale_allowlist_entry_is_an_error(self):
        r = self._run_with({"docs/opencode.md": "Nothing about models here.\n"})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("HOST_LIST_ALLOWLIST: ('docs/opencode.md'", out)

    def test_an_entry_whose_sentence_now_names_every_host_is_stale(self):
        # The fragment is still there, but its sentence is no longer a problem.
        text = "Models work as on Codex and pi, and on Claude Code and OpenCode.\n"
        r = self._run_with({"docs/opencode.md": text})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn(
            "HOST_LIST_ALLOWLIST: ('docs/opencode.md', 'as on Codex and pi')", out
        )
        self.assertNotIn("docs/opencode.md:1: host list", out)

    def test_every_allowlisted_path_exists_in_this_repo(self):
        # The stale-entry check skips a path that isn't on disk (fixture repos
        # lack them), so a renamed doc would leave its entry behind unnoticed.
        spec = importlib.util.spec_from_file_location("checker", CHECKER)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        repo = os.path.join(HERE, "..", "..")
        for path, _ in checker.HOST_LIST_ALLOWLIST:
            self.assertTrue(os.path.isfile(os.path.join(repo, path)), path)

    def test_hidden_dirs_are_skipped_and_bad_bytes_do_not_crash(self):
        root_files = {
            ".venv/lib/README.md": "Works on Claude Code and pi.\n",
            "docs/latin1.md": "caf\xe9",
        }
        r = self._run_with(root_files, latin1={"docs/latin1.md"})
        self.assertEqual(r.returncode, 0, r.stdout.decode() + r.stderr.decode())

    def test_a_new_native_host_flags_the_old_lists(self):
        # Adding a host to HOSTS is what makes every four-host list stale.
        row = (
            '    "zed": {"label": "Zed", "prose_names": ("Zed",), '
            '"recording": "manual", "install": "x", "pr_block": "x", '
            '"pre_push": "x", "auto_arm": "x", "recording_cell": "x", '
            '"plugin_root": "x"},\n'
        )
        r = self._run_with(
            {"docs/a.md": "It runs on Claude Code, Codex, pi and OpenCode.\n"},
            hosts_patch=lambda t: t.replace("HOSTS = {\n", "HOSTS = {\n" + row, 1),
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("docs/a.md:1: host list leaves out Zed", out)

    def test_a_native_host_without_prose_names_is_an_error(self):
        r = self._run_with(
            {},
            hosts_patch=lambda t: t.replace('"prose_names": ("pi",),', "", 1),
        )
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("HOSTS['pi'] needs prose_names", out)

    def test_a_passing_run_prints_the_summary(self):
        r = self._run_with({"docs/a.md": "Only pi has a TUI.\n"})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("host lists: ", out)

    def test_a_fragment_covering_two_sentences_is_an_error(self):
        text = (
            "Models work as on Codex and pi here.\n\n"
            "Agents also work as on Codex and pi there.\n"
        )
        r = self._run_with({"docs/opencode.md": text})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("matches 2 sentences; make the fragment specific to one", out)

    def test_an_unclosed_fence_fails_the_run(self):
        r = self._run_with({"docs/a.md": "Intro.\n\n```sh\nCodex and pi.\n"})
        out = r.stdout.decode()
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("docs/a.md:3: unclosed code fence", out)

    def test_a_missing_hosts_py_is_an_error_when_the_page_exists(self):
        root = make_marketplace({"sdlc": {}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        os.makedirs(os.path.join(root, "docs"))
        with open(os.path.join(root, "docs", "hosts.md"), "w") as f:
            f.write("# Hosts\n")
        out = run(root).stdout.decode()
        self.assertIn("plugins/sdlc/scripts/hosts.py: missing", out)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symlinks")
    def test_an_unreadable_doc_is_reported_not_raised(self):
        r = self._run_with({}, dangling=["docs/gone.md"])
        out, errout = r.stdout.decode(), r.stderr.decode()
        self.assertEqual(r.returncode, 1, out + errout)
        self.assertIn("ERROR: docs/gone.md: ", out)
        self.assertNotIn("Traceback", errout)

    def test_a_broken_hosts_py_is_reported_not_raised(self):
        r = self._run_with({}, hosts_patch=lambda t: t + "\ndef (:\n")
        out, errout = r.stdout.decode(), r.stderr.decode()
        self.assertEqual(r.returncode, 1, out + errout)
        self.assertIn("plugins/sdlc/scripts/hosts.py: SyntaxError", out)
        self.assertNotIn("Traceback", errout)


if __name__ == "__main__":
    unittest.main()
