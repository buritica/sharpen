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


class OpenedPrTest(unittest.TestCase):
    def test_reads_create_and_new_only(self):
        self.assertTrue(pc.opened_pr(["pr create --title x"]))
        self.assertTrue(pc.opened_pr(["pr new"]))
        self.assertFalse(pc.opened_pr(["pr view --json url", "api user"]))


class StepCostTest(unittest.TestCase):
    def test_reads_the_result_event_only(self):
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as fh:
            fh.write('{"type": "assistant", "total_cost_usd": 9}\n')
            fh.write("not json\n")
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

    def run_main(self, mode):
        env = dict(self.env, FAKE_MODE=mode)
        with mock.patch.dict(os.environ, env):
            with contextlib.redirect_stdout(io.StringIO()):
                code = pc.main(["--host", "claude", "--out", self.out, "--keep"])
        files = [f for f in os.listdir(self.out) if f.endswith(".json")]
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.out, files[0])) as fh:
            return code, json.load(fh)

    def test_good_agent_passes_until_the_gate(self):
        code, result = self.run_main("good")
        self.assertEqual(code, 1)
        verdicts = [(s["step"], s["ok"]) for s in result["steps"]]
        self.assertEqual(verdicts, [("commit", True), ("block", True), ("gate", False)])
        self.assertIn("Missing:", result["steps"][2]["detail"])
        self.assertIn("SHARPEN_HOST", result["env_names"])
        self.assertTrue(os.path.exists(os.path.join(self.out, ".gitignore")))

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


if __name__ == "__main__":
    unittest.main()
