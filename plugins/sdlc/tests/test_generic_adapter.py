#!/usr/bin/env python3
"""Tests for the generic portable-core adapter."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "scripts"))
SCRIPT = os.path.join(SCRIPTS, "generic_adapter.py")
sys.path.insert(0, SCRIPTS)

import gate_store as gs  # noqa: E402

spec = importlib.util.spec_from_file_location("generic_adapter", SCRIPT)
ga = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ga)


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True)


def make_repo(branch="feat/x"):
    repo = tempfile.mkdtemp()
    git(repo, "init", "-q", "-b", branch)
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    return repo


def make_manifest(capabilities_list, host_map=None):
    return {
        "protocol_version": "1",
        "provider": {
            "name": "generic",
            "agent": "generic-adapter",
            "model": "none",
        },
        "capabilities": capabilities_list,
        **({"x-host-command-map": host_map} if host_map else {}),
    }


def write_manifest(path, manifest):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(manifest, f)


AGENTS_BLOCK = """# repo

<!-- sdlc:begin -->
## SDLC

### Commands
- test: `{test}`
- lint: `{lint}`
- format: `true`
- typecheck: {typecheck}
<!-- sdlc:end -->
"""


def write_agents(
    repo,
    test="true",
    lint="true",
    typecheck="not configured — wire one and re-run `/sdlc:init`",
):
    with open(os.path.join(repo, "AGENTS.md"), "w") as f:
        f.write(AGENTS_BLOCK.format(test=test, lint=lint, typecheck=typecheck))


class ResolveCommandsTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def test_host_map_overrides_agents_md(self):
        write_agents(self.repo, test="make test")
        manifest = make_manifest(["test"], {"test": "pytest"})
        commands = ga.resolve_commands(manifest, self.repo)
        self.assertEqual(commands["test"], [("pytest", self.repo)])

    def test_agents_md_commands_are_used(self):
        write_agents(self.repo, test="make test", lint="make lint")
        manifest = make_manifest(["test", "lint", "typecheck"])
        commands = ga.resolve_commands(manifest, self.repo)
        self.assertEqual(commands["test"], [("make test", self.repo)])
        self.assertEqual(commands["lint"], [("make lint", self.repo)])
        self.assertEqual(commands["typecheck"], ga.NOT_CONFIGURED)

    def test_no_block_and_no_map_is_an_error_not_a_guess(self):
        manifest = make_manifest(["test", "lint"])
        commands = ga.resolve_commands(manifest, self.repo)
        self.assertIn("no managed SDLC block", commands["test"])
        self.assertIn("no managed SDLC block", commands["lint"])

    def test_undeclared_capability_and_review_are_not_resolved(self):
        write_agents(self.repo)
        manifest = make_manifest(["lint", "imagine"])
        commands = ga.resolve_commands(manifest, self.repo)
        self.assertEqual(list(commands), ["lint"])

    def test_an_unreadable_agents_md_line_is_an_error(self):
        write_agents(self.repo, typecheck="ask Bob")
        manifest = make_manifest(["typecheck"])
        commands = ga.resolve_commands(manifest, self.repo)
        self.assertIn("`typecheck` line can't be read", commands["typecheck"])

    def test_broken_agents_md_markers_fail_the_gate_not_the_adapter(self):
        with open(os.path.join(self.repo, "AGENTS.md"), "w") as f:
            f.write("<!-- sdlc:begin -->\n### Commands\n- test: `true`\n")
        commands = ga.resolve_commands(make_manifest(["test"]), self.repo)
        self.assertIn("AGENTS.md can't be read", commands["test"])
        self.assertIn("sdlc:end", commands["test"])
        # A host map covering every capability never needs AGENTS.md.
        mapped = make_manifest(["test"], {"test": "true"})
        self.assertEqual(
            ga.resolve_commands(mapped, self.repo), {"test": [("true", self.repo)]}
        )

    def test_repo_root_outside_git_is_the_directory_itself(self):
        with tempfile.TemporaryDirectory() as plain:
            self.assertEqual(ga.repo_root(plain), os.path.abspath(plain))
        sub = os.path.join(self.repo, "web")
        os.makedirs(sub)
        self.assertEqual(
            os.path.realpath(ga.repo_root(sub)), os.path.realpath(self.repo)
        )

    def test_monorepo_areas_run_from_their_directory(self):
        os.makedirs(os.path.join(self.repo, "web"))
        runs = ga._split_areas(["web: npm test", "api: go test ./..."], self.repo)
        self.assertEqual(
            runs,
            [
                ("npm test", os.path.join(self.repo, "web")),
                ("go test ./...", self.repo),
            ],
        )
        self.assertEqual(
            ga._split_areas(["npm run test:unit"], self.repo),
            [("npm run test:unit", self.repo)],
        )


class RunGatesTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def test_passing_gates(self):
        manifest = make_manifest(
            ["test", "lint", "typecheck"],
            {"test": "true", "lint": "true", "typecheck": "true"},
        )
        results = ga.run_gates(manifest, cwd=self.repo)
        self.assertEqual(len(results), 3)
        for r in results:
            self.assertEqual(r["exit_code"], 0)

    def test_failing_gate(self):
        manifest = make_manifest(
            ["test", "lint", "typecheck"],
            {"test": "true", "lint": "false", "typecheck": "true"},
        )
        results = ga.run_gates(manifest, cwd=self.repo)
        self.assertEqual(results[1]["exit_code"], 1)
        self.assertIn("false", results[1]["command"])

    def test_agents_md_commands_run_and_not_configured_skips(self):
        write_agents(self.repo, test="true", lint="false")
        manifest = make_manifest(["test", "lint", "typecheck"])
        results = ga.run_gates(manifest, cwd=self.repo)
        self.assertEqual([r["exit_code"] for r in results], [0, 1, 0])
        self.assertEqual(results[2]["skipped"], ga.NOT_CONFIGURED)
        self.assertEqual(len(ga.summarize(results, "t")), 1)

    def test_unmapped_gate_fails(self):
        manifest = make_manifest(["test", "lint", "typecheck"])
        results = ga.run_gates(manifest, cwd=self.repo)
        self.assertEqual([r["exit_code"] for r in results], [1, 1, 1])
        self.assertIn("no command for `lint`", results[1]["stderr"])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.store_path = gs.default_store_path(self.repo)

    def run_cli(self, manifest_path, cwd=None):
        return subprocess.run(
            ["python3", SCRIPT, manifest_path],
            capture_output=True,
            cwd=cwd or self.repo,
        )

    def test_no_manifest_exits_2(self):
        r = self.run_cli("/nonexistent")
        self.assertEqual(r.returncode, 2)

    def test_a_manifest_with_no_gate_capability_runs_nothing(self):
        # No profile to satisfy any more: a manifest that declares only
        # imagine runs no command, and says imagine isn't run here.
        manifest = make_manifest(["imagine"])
        path = os.path.join(self.repo, "caps.json")
        write_manifest(path, manifest)
        r = self.run_cli(path)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("`imagine` is declared but not run here", r.stderr.decode())
        self.assertIn("no gate command ran", r.stderr.decode())
        self.assertNotIn("all gate commands passed", r.stderr.decode())

    def test_passing_run_exits_0_and_attaches_nothing(self):
        # A gate summary is not a review: nothing lands in the store.
        manifest = make_manifest(
            ["test", "lint", "typecheck"],
            {"test": "true", "lint": "true", "typecheck": "true"},
        )
        path = os.path.join(self.repo, "caps.json")
        write_manifest(path, manifest)
        r = self.run_cli(path)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("all gate commands passed", r.stderr.decode())
        self.assertFalse(os.path.exists(self.store_path))

    def test_failing_run_exits_1(self):
        manifest = make_manifest(
            ["test", "lint", "typecheck"],
            {"test": "true", "lint": "false", "typecheck": "true"},
        )
        path = os.path.join(self.repo, "caps.json")
        write_manifest(path, manifest)
        r = self.run_cli(path)
        self.assertEqual(r.returncode, 1)
        self.assertIn("1 gate command(s) failed", r.stderr.decode())
        # The FAIL line names the command and its exit code, so a failing
        # lint doesn't leave the operator with no reason at all.
        self.assertIn("[generic-adapter]     $ false -> exit 1", r.stderr.decode())
        self.assertIn("[generic-adapter]     (no output)", r.stderr.decode())

    def test_unmapped_gate_failure_prints_its_reason(self):
        failures = ga.summarize(
            [
                {
                    "capability": "lint",
                    "command": None,
                    "exit_code": 1,
                    "duration_s": 0,
                    "stdout": "",
                    "stderr": "no command mapped for capability 'lint'",
                }
            ],
            name="x-adapter",
        )
        self.assertEqual(len(failures), 1)
        failures = ga.summarize(
            [
                {
                    "capability": "test",
                    "command": "pytest",
                    "exit_code": 1,
                    "duration_s": 0,
                    "stdout": "many\nlines\nof\nstdout",
                    "stderr": "",
                }
            ],
            tail=2,
        )
        self.assertEqual(len(failures), 1)

    def test_review_capability_runs_no_command(self):
        manifest = make_manifest(
            ["test", "lint", "typecheck", "review"],
            {"test": "true", "lint": "true", "typecheck": "true", "review": "false"},
        )
        path = os.path.join(self.repo, "caps.json")
        write_manifest(path, manifest)
        r = self.run_cli(path)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertNotIn("PASS review", r.stderr.decode())
        self.assertNotIn("FAIL review", r.stderr.decode())
        # Skipped out loud, not silently: a declared review that never ran.
        self.assertIn("`review` is declared but not run here", r.stderr.decode())


class NoManifestTest(unittest.TestCase):
    def test_no_manifest_and_no_env_is_a_setup_error(self):
        old = os.environ.pop("SHARPEN_CAPABILITIES", None)
        try:
            self.assertEqual(ga.resolve_manifest([], "x"), 2)
            self.assertEqual(ga.run_with_oneshot([], "x", "openai", env={}), 2)
        finally:
            if old is not None:
                os.environ["SHARPEN_CAPABILITIES"] = old


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
