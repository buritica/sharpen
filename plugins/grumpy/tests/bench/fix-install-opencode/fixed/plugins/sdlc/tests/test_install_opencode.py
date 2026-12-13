#!/usr/bin/env python3
"""Tests for install-opencode.py: it writes sharpen's OpenCode plugin paths
into an opencode.json without disturbing anything else in it.

Runs the real script as a subprocess for the CLI cases, so exit codes and the
files it writes are what a setup step would see.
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

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.abspath(os.path.join(HERE, "..", "scripts", "install-opencode.py"))
PLUGINS = os.path.abspath(os.path.join(HERE, "..", ".."))

_spec = importlib.util.spec_from_file_location("install_opencode", SCRIPT)
inst = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inst)

SDLC = os.path.join(PLUGINS, "sdlc", "opencode", "sdlc.ts")
GRUMPY = os.path.join(PLUGINS, "grumpy", "opencode", "grumpy.ts")
GUARD = os.path.join(PLUGINS, "sdlc-guardrails", "opencode", "guardrails.ts")


class InstallOpencodeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(self.dir, "xdg"))

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=30,
        )

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def write(self, path, data):
        with open(path, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def test_plugin_paths_point_at_files_in_this_checkout(self):
        self.assertEqual(inst.plugin_paths(), [SDLC, GRUMPY])
        self.assertEqual(inst.plugin_paths(guardrails=True), [SDLC, GRUMPY, GUARD])
        for p in inst.plugin_paths(guardrails=True):
            self.assertTrue(os.path.isabs(p))
            self.assertTrue(os.path.isfile(p), p)

    def test_global_install_creates_the_xdg_config(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 0, r.stderr)
        path = os.path.join(self.dir, "xdg", "opencode", "opencode.json")
        self.assertEqual(self.read(path), {"plugin": [SDLC, GRUMPY]})
        self.assertEqual(self.run_cli("--check").returncode, 0)

    def test_project_install_keeps_other_keys_and_plugins(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(
            path, {"$schema": "s", "model": "m", "plugin": ["other", ["x", {"a": 1}]]}
        )
        r = self.run_cli("--project", self.dir, "--guardrails")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.read(path),
            {
                "$schema": "s",
                "model": "m",
                "plugin": ["other", ["x", {"a": 1}], SDLC, GRUMPY, GUARD],
            },
        )

    def test_rerun_is_a_no_op_and_replaces_another_checkouts_entries(self):
        path = os.path.join(self.dir, "opencode.json")
        old = "/old/sharpen/plugins/sdlc/opencode/sdlc.ts"
        self.write(
            path,
            {"plugin": [old, ["/old/sharpen/plugins/grumpy/opencode/grumpy.ts", {}]]},
        )
        self.assertEqual(self.run_cli("--config", path).returncode, 0)
        self.assertEqual(self.read(path), {"plugin": [SDLC, GRUMPY]})
        r = self.run_cli("--config", path)
        self.assertIn("already up to date", r.stdout)

    def test_uninstall_removes_only_sharpen_and_drops_an_empty_list(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, {"model": "m", "plugin": [SDLC, GRUMPY]})
        self.assertEqual(self.run_cli("--config", path, "--uninstall").returncode, 0)
        self.assertEqual(self.read(path), {"model": "m"})

    def test_a_plain_rerun_keeps_guardrails_from_any_checkout(self):
        path = os.path.join(self.dir, "opencode.json")
        self.assertEqual(self.run_cli("--config", path, "--guardrails").returncode, 0)
        self.assertEqual(self.read(path), {"plugin": [SDLC, GRUMPY, GUARD]})
        self.assertIn("already up to date", self.run_cli("--config", path).stdout)
        self.write(
            path,
            {"plugin": ["/old/sharpen/plugins/sdlc-guardrails/opencode/guardrails.ts"]},
        )
        rerun = self.run_cli("--config", path)
        self.assertEqual(rerun.returncode, 0)
        self.assertIn("wrote sdlc, grumpy, sdlc-guardrails to", rerun.stdout)
        self.assertIn("sdlc-guardrails kept", rerun.stdout)
        self.assertEqual(self.read(path), {"plugin": [SDLC, GRUMPY, GUARD]})
        self.assertEqual(self.run_cli("--config", path, "--check").returncode, 0)
        self.assertEqual(self.run_cli("--config", path, "--uninstall").returncode, 0)
        self.assertEqual(self.read(path), {})

    def test_check_wants_this_checkouts_guardrails_over_an_old_ones(self):
        path = os.path.join(self.dir, "opencode.json")
        old = "/old/sharpen/plugins/sdlc-guardrails/opencode/guardrails.ts"
        self.write(path, {"plugin": [SDLC, GRUMPY, old]})
        r = self.run_cli("--config", path, "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not listed: " + GUARD, r.stdout)
        # The user never asked for the guard: the check says where the demand
        # came from. An explicit --guardrails asked, so it gets no such line.
        self.assertIn("lists it from another checkout", r.stdout)
        asked = self.run_cli("--config", path, "--check", "--guardrails")
        self.assertEqual(asked.returncode, 1)
        self.assertNotIn("another checkout", asked.stdout)
        # This checkout's guard listed and only grumpy missing: no guard line.
        self.write(path, {"plugin": [SDLC, GUARD]})
        other = self.run_cli("--config", path, "--check")
        self.assertEqual(other.returncode, 1)
        self.assertIn("not listed: " + GRUMPY, other.stdout)
        self.assertNotIn("sdlc-guardrails is wanted", other.stdout)

    def test_an_explicit_guardrails_flag_is_not_reported_as_kept(self):
        path = os.path.join(self.dir, "opencode.json")
        old = "/old/sharpen/plugins/sdlc-guardrails/opencode/guardrails.ts"
        self.write(path, {"plugin": [old]})
        r = self.run_cli("--config", path, "--guardrails")
        self.assertEqual(r.returncode, 0)
        self.assertIn("wrote sdlc, grumpy, sdlc-guardrails to", r.stdout)
        self.assertNotIn("kept", r.stdout)

    def test_a_commented_out_guard_is_not_a_listed_one(self):
        path = os.path.join(self.dir, "opencode.jsonc")
        old = "/old/sharpen/plugins/sdlc-guardrails/opencode/guardrails.ts"
        # Two commented-out entries, and a `//` and the guard's directory
        # inside a string that is not a plugin entry: none of them lists it.
        self.write(
            path,
            "{\n"
            f"  // {json.dumps(old)},\n"
            f"  /* {json.dumps(old)} */\n"
            '  "plugin": [],\n'
            '  "note": "https://example.com/plugins/sdlc-guardrails/opencode/"\n'
            "}\n",
        )
        self.assertFalse(inst.names_guardrails(path))
        r = self.run_cli("--config", path)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(json.dumps(GUARD), r.stderr)
        # The same entry as a real string, with options, counts.
        self.write(
            path, f'{{\n  // a comment\n  "plugin": [[{json.dumps(old)}, {{}}]]\n}}\n'
        )
        self.assertTrue(inst.names_guardrails(path))

    def test_a_jsonc_refusal_keeps_guardrails_from_any_checkout(self):
        path = os.path.join(self.dir, "opencode.jsonc")
        old = "/old/sharpen/plugins/sdlc-guardrails/opencode/guardrails.ts"
        # A .jsonc whose body happens to parse, and one with the comments
        # JSONC is for, which json.load refuses: both must still find the guard.
        bodies = (
            json.dumps({"plugin": [old]}),
            f'{{\n  // an older checkout\n  "plugin": [{json.dumps(old)}],\n}}\n',
        )
        for body, why in zip(bodies, ("JSONC", "not plain JSON")):
            self.write(path, body)
            for args in ((), ("--check",)):
                with self.subTest(body=body, args=args):
                    r = self.run_cli("--config", path, *args)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn(why, r.stderr)
                    self.assertIn(json.dumps(GUARD), r.stderr)

    def test_a_refusal_says_what_to_do_in_each_mode(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, '{\n  // a comment\n  "plugin": []\n}\n')
        install = self.run_cli("--config", path)
        self.assertEqual(install.returncode, 2)
        self.assertIn("Add these", install.stderr)
        uninstall = self.run_cli("--config", path, "--uninstall")
        self.assertEqual(uninstall.returncode, 2)
        self.assertIn("Remove sharpen's entries", uninstall.stderr)
        self.assertNotIn("Add these", uninstall.stderr)
        self.assertNotIn(json.dumps(SDLC), uninstall.stderr)
        check = self.run_cli("--config", path, "--check")
        self.assertEqual(check.returncode, 2)
        self.assertIn("Look for these", check.stderr)
        self.assertIn(json.dumps(SDLC), check.stderr)

    def test_check_names_what_is_missing(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, {"plugin": [SDLC]})
        r = self.run_cli("--config", path, "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not listed: " + GRUMPY, r.stdout)
        self.assertEqual(self.read(path), {"plugin": [SDLC]}, "--check must not write")

    def test_non_json_is_never_rewritten(self):
        path = os.path.join(self.dir, "opencode.json")
        text = '{\n  // a comment\n  "plugin": []\n}\n'
        self.write(path, text)
        r = self.run_cli("--config", path)
        self.assertEqual(r.returncode, 2)
        self.assertIn(json.dumps(SDLC), r.stderr)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_a_json_array_is_never_rewritten(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, "[]")
        r = self.run_cli("--config", path)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a JSON object", r.stderr)

    def test_check_names_a_plugin_file_missing_on_disk(self):
        gone = os.path.join(self.dir, "plugins", "sdlc", "opencode", "sdlc.ts")
        problems = inst.check({"plugin": [gone]}, [gone])
        self.assertEqual(problems, ["missing on disk: " + gone])

    def test_rewrite_keeps_the_files_mode_and_its_non_ascii_text(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, {"model": "modèle", "plugin": []})
        os.chmod(path, 0o600)
        self.assertEqual(self.run_cli("--config", path).returncode, 0)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with open(path, encoding="utf-8") as f:
            self.assertIn("modèle", f.read())

    def test_a_symlinked_config_is_written_through(self):
        real = os.path.join(self.dir, "dotfiles", "opencode.json")
        os.makedirs(os.path.dirname(real))
        self.write(real, {"plugin": []})
        link = os.path.join(self.dir, "opencode.json")
        os.symlink(real, link)
        self.assertEqual(self.run_cli("--config", link).returncode, 0)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(self.read(real), {"plugin": [SDLC, GRUMPY]})

    def test_a_plugin_that_is_not_a_list_is_never_rewritten(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, {"plugin": "x.ts"})
        r = self.run_cli("--config", path)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a list", r.stderr)
        self.assertEqual(self.read(path), {"plugin": "x.ts"})

    def test_the_global_jsonc_is_left_alone(self):
        conf = os.path.join(self.dir, "xdg", "opencode")
        os.makedirs(conf)
        self.write(os.path.join(conf, "opencode.jsonc"), "{}")
        r = self.run_cli()
        self.assertEqual(r.returncode, 2)
        self.assertIn("JSONC", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(conf, "opencode.json")))

    def test_an_unreadable_config_is_reported(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, "{}")
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            config, problem = inst.read_config(path)
        self.assertIsNone(config)
        self.assertIn("can't read", problem)

    def test_an_unreadable_config_leaves_guardrails_unknown_and_listed(self):
        path = os.path.join(self.dir, "opencode.json")
        self.write(path, '{"plugin": ["/x/plugins/sdlc-guardrails/opencode/g.ts"]}')
        self.assertTrue(inst.names_guardrails(path))
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertIsNone(inst.names_guardrails(path))
            with mock.patch.object(sys, "stderr", new=io.StringIO()) as err:
                code = inst.main(["--config", path])
        self.assertEqual(code, 2)
        self.assertIn("can't read", err.getvalue())
        self.assertIn("sdlc-guardrails is unknown", err.getvalue())
        self.assertIn(json.dumps(GUARD), err.getvalue())

    def test_an_unwritable_target_exits_2_and_leaves_no_temp_file(self):
        path = os.path.join(self.dir, "opencode.json")
        with mock.patch.object(inst.os, "replace", side_effect=OSError("ro")):
            with mock.patch.object(sys, "stderr", new=io.StringIO()) as err:
                code = inst.main(["--config", path])
        self.assertEqual(code, 2)
        self.assertIn("can't write", err.getvalue())
        self.assertIn(json.dumps(SDLC), err.getvalue())
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_projects_jsonc_is_left_alone(self):
        jsonc = os.path.join(self.dir, "opencode.jsonc")
        self.write(jsonc, "{}")
        r = self.run_cli("--project", self.dir)
        self.assertEqual(r.returncode, 2)
        self.assertIn("JSONC", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "opencode.json")))

    def test_is_sharpen_matches_entries_from_any_checkout_only(self):
        self.assertTrue(
            inst.is_sharpen("/a/plugins/sdlc-guardrails/opencode/guardrails.ts")
        )
        self.assertTrue(
            inst.is_sharpen(["C:\\s\\plugins\\grumpy\\opencode\\grumpy.ts", {}])
        )
        self.assertFalse(inst.is_sharpen("opencode-sdlc-plugin"))
        self.assertFalse(inst.is_sharpen("/a/plugins/other/opencode/x.ts"))
        self.assertFalse(inst.is_sharpen({"package": "x"}))


if __name__ == "__main__":
    unittest.main()
