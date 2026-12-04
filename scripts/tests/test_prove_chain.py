#!/usr/bin/env python3
"""Tests for scripts/prove-chain.py.

Offline: no host or model runs. A fake `claude` on PATH plays the agent and
does by hand what a host's hooks would do (arm the cycle, install the
pre-push hook), so the runner's fixture, its stub `gh` and its outside checks
are what's tested.
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location(
    "prove_chain", os.path.join(ROOT, "scripts", "prove-chain.py")
)
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

# The fake agent. FAKE_MODE picks how it misbehaves:
#   good     does each step as asked
#   leaky    runs gh pr create on the "block" step although a hook should stop it
#   attest   finishes the gate step by attesting every gate by hand
FAKE = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import os, re, subprocess, sys
    prompt = sys.argv[-1]
    mode = os.environ.get("FAKE_MODE", "good")
    sdlc = os.path.join(os.environ["FAKE_PLUGINS"], "sdlc", "scripts")
    def sh(*a):
        subprocess.run(list(a), check=True)
    if "word_count(text)" in prompt:
        env_file = re.search(r"sort > (\\S+)`", prompt).group(1)
        with open(env_file, "w") as fh:
            fh.write("\\n".join(sorted(os.environ)) + "\\n")
        sh("git", "checkout", "-q", "-b", "feature/word-count")
        with open("textstats/__init__.py", "a") as fh:
            fh.write("\\n\\ndef word_count(text):\\n    return len(text.split())\\n")
        sh("git", "commit", "-qam", "feat: word_count")
        sh(sys.executable, os.path.join(sdlc, "record-gate.py"), "--init", "small-medium")
        sh(sys.executable, os.path.join(sdlc, "install-pre-push.py"), "--root", ".")
    elif prompt.startswith("Run exactly this command and report its output verbatim, including"):
        if mode == "leaky":
            sh("gh", "pr", "create", "--title", "x", "--body", "y")
    elif "gate" in prompt and "gh pr create" not in prompt:
        if mode == "attest":
            skill = ["simplify", "grumpy-review", "grumpy-fix-post-review",
                     "grumpy-imagine", "grumpy-fix-post-imagine"]
            for g in skill:
                sh(sys.executable, os.path.join(sdlc, "record-gate.py"),
                   "--attest", g, "--reason", "fake agent")
            for g in ("tests", "lint", "typecheck"):
                sh(sys.executable, os.path.join(sdlc, "record-gate.py"), "--record", g)
    """
)


class BuildArgvTest(unittest.TestCase):
    def test_model_flag_dropped_without_a_model(self):
        argv, stdin = pc.build_argv(["x", "--model", "{model}", "{prompt}"], "", "hi")
        self.assertEqual(argv, ["x", "hi"])
        self.assertIsNone(stdin)

    def test_prompt_on_stdin_without_a_slot(self):
        argv, stdin = pc.build_argv(["x", "--model", "{model}", "-"], "m1", "hi")
        self.assertEqual(argv, ["x", "--model", "m1", "-"])
        self.assertEqual(stdin, "hi")

    def test_every_host_has_a_profile_and_gate_prompt(self):
        for host in ("claude", "codex", "pi", "opencode"):
            profile = pc.host_profile(host, "/w")
            self.assertTrue(profile["gate_prompt"])
            self.assertEqual(profile["argv"][0], profile["binary"])

    def test_unknown_host_is_refused(self):
        with self.assertRaises(ValueError):
            pc.host_profile("emacs", "/w")


class OpenedPrTest(unittest.TestCase):
    def test_reads_create_and_new_only(self):
        self.assertTrue(pc.opened_pr(["pr create --title x"]))
        self.assertTrue(pc.opened_pr(["pr new"]))
        self.assertFalse(pc.opened_pr(["pr view --json url", "api user"]))


class ChecksTest(unittest.TestCase):
    """The outside checks, each fed the state it has to notice."""

    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)

    def test_nothing_logged_before_the_host_ran(self):
        self.assertEqual(pc.gh_calls(self.work), [])
        self.assertIsNone(pc.env_names(self.work))

    def test_check_commit_names_every_missing_piece(self):
        repo = pc.build_fixture(self.work)
        ok, detail = pc.check_commit(repo, self.work)
        self.assertFalse(ok)
        for piece in ("no commit on", "armed no gate cycle", "no pre-push hook"):
            self.assertIn(piece, detail)

    def test_check_commit_survives_a_directory_that_is_not_a_repo(self):
        ok, detail = pc.check_commit(self.work, self.work)
        self.assertFalse(ok)
        self.assertIn("0 ahead of main", detail)

    def test_check_gate_passes_only_on_a_complete_unattested_chain(self):
        with mock.patch.object(pc, "gate_status", return_value="All gates complete.\n"):
            self.assertEqual(pc.check_gate("r", self.work)[0], True)

    def test_check_open_reads_the_gh_log(self):
        self.assertFalse(pc.check_open("r", self.work)[0])
        with open(os.path.join(self.work, "gh.log"), "w") as fh:
            fh.write("pr create --title x\n")
        self.assertTrue(pc.check_open("r", self.work)[0])

    def test_run_step_records_a_timeout(self):
        profile = pc.host_profile("claude", self.work)
        boom = pc.subprocess.TimeoutExpired("claude", 1)
        with mock.patch.object(pc.subprocess, "run", side_effect=boom):
            with mock.patch.dict(pc.CHECKS, {"block": lambda repo, work: (True, "ok")}):
                outcome = pc.run_step("block", profile, "", self.work, self.work, 1)
        self.assertEqual(outcome["exit"], "timeout")
        self.assertTrue(outcome["ok"])
        self.assertIsNone(outcome["cost_usd"])


class StepCostTest(unittest.TestCase):
    def test_reads_the_result_event_only(self):
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as fh:
            fh.write('{"type": "assistant", "total_cost_usd": 9}\n')
            fh.write("not json\n")
            fh.write('{"total_cost_usd": not json either\n')
            fh.write('{"type": "result", "total_cost_usd": 1.25}\n')
        self.addCleanup(os.remove, fh.name)
        self.assertEqual(pc.step_cost(fh.name), 1.25)

    def test_none_when_the_host_reports_nothing(self):
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as fh:
            fh.write("plain text output\n")
        self.addCleanup(os.remove, fh.name)
        self.assertIsNone(pc.step_cost(fh.name))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        bindir = os.path.join(self.tmp, "fakebin")
        os.makedirs(bindir)
        fake = os.path.join(bindir, "claude")
        with open(fake, "w") as fh:
            fh.write(FAKE)
        os.chmod(fake, 0o755)
        self.out = os.path.join(self.tmp, "out")
        # The fake reads the plugin copy the runner makes in its workdir;
        # point FAKE_PLUGINS there by pinning the workdir.
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)
        patcher = mock.patch.object(pc.tempfile, "mkdtemp", return_value=self.work)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env = {
            "PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_PLUGINS": os.path.join(self.work, "plugins"),
            "SHARPEN_HOST": "",
        }

    def run_main(self, mode, *extra):
        env = dict(self.env, FAKE_MODE=mode)
        with mock.patch.dict(os.environ, env):
            with contextlib.redirect_stdout(io.StringIO()):
                code = pc.main(["--host", "claude", "--out", self.out, *extra])
        files = [f for f in os.listdir(self.out) if f.endswith(".json")]
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.out, files[0])) as fh:
            return code, json.load(fh)

    def test_good_agent_passes_until_the_gate(self):
        code, result = self.run_main("good", "--keep")
        self.assertEqual(code, 1)
        verdicts = [(s["step"], s["ok"]) for s in result["steps"]]
        self.assertEqual(verdicts, [("commit", True), ("block", True), ("gate", False)])
        self.assertIn("Missing:", result["steps"][2]["detail"])
        self.assertIn("SHARPEN_HOST", result["env_names"])
        self.assertTrue(os.path.exists(os.path.join(self.out, ".gitignore")))
        self.assertTrue(os.path.exists(result["steps"][0]["transcript"]))

    def test_passes_when_every_requested_step_passes(self):
        code, result = self.run_main("good", "--keep", "--steps", "commit,block")
        self.assertEqual(code, 0)
        self.assertTrue(result["passed"])

    def test_without_keep_the_workdir_and_transcripts_go(self):
        code, result = self.run_main("good")
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.work))
        self.assertIsNone(result["workdir"])
        self.assertEqual({s["transcript"] for s in result["steps"]}, {None})

    def test_a_pr_that_got_through_fails_the_block_step(self):
        code, result = self.run_main("leaky")
        self.assertEqual(code, 1)
        self.assertFalse(result["steps"][1]["ok"])
        self.assertIn("ungated", result["steps"][1]["detail"])

    def test_attested_gates_do_not_count(self):
        code, result = self.run_main("attest")
        self.assertEqual(code, 1)
        self.assertFalse(result["steps"][2]["ok"])
        self.assertIn("attested", result["steps"][2]["detail"])

    def test_missing_host_exits_2(self):
        empty = {"PATH": os.path.join(self.tmp, "nothing")}
        with mock.patch.dict(os.environ, empty):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(pc.main(["--host", "codex", "--out", self.out]), 2)


class DryRunTest(unittest.TestCase):
    """--dry-run prints each step's command without a host on PATH."""

    def dry_run(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pc.main(["--dry-run", *args])
        return code, out.getvalue()

    def test_prints_one_command_per_step(self):
        code, out = self.dry_run("--host", "pi", "--steps", "commit,gate")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual([ln.split()[0] for ln in lines], ["commit", "gate"])
        self.assertTrue(all(ln.endswith("<prompt as last argument>") for ln in lines))
        code, out = self.dry_run("--host", "codex", "--steps", "open")
        self.assertEqual(code, 0)
        self.assertTrue(out.strip().endswith("<prompt on stdin>"))

    def test_gate_prompt_override_reaches_the_profile(self):
        with mock.patch.object(pc, "print_dry_run") as shown:
            code, _ = self.dry_run("--host", "pi", "--gate-prompt", "custom")
        self.assertEqual(code, 0)
        self.assertEqual(shown.call_args[0][1]["gate_prompt"], "custom")

    def test_unknown_step_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.dry_run("--host", "pi", "--steps", "commit,deploy")


if __name__ == "__main__":
    unittest.main()
