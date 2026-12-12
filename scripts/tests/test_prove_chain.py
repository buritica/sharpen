#!/usr/bin/env python3
"""Tests for scripts/prove-chain.py.

Offline: no host or model runs. Fake `claude` and `codex` binaries on PATH
play the agent and do by hand what a host's hooks would do (arm the cycle,
install the pre-push hook), so the runner's fixture, its stub `gh` and its
outside checks are what's tested.
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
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

# The PR hook's denial as enforce-sdlc-gates.py prints it, before any JSON
# escaping; what the runner's BLOCK_RE must find in a transcript.
BLOCK_TEXT = 'SDLC gates incomplete for branch "%s"' % pc.BRANCH

# Every result["steps"] record carries these keys, however the step ended.
STEP_KEYS = {
    "hook_payloads",
    "step",
    "ok",
    "detail",
    "exit",
    "seconds",
    "cost_usd",
    "transcript",
    "argv",
    "cwd",
    "stdin",
    "traceback",
}

# The fake agent. FAKE_MODE picks how it misbehaves:
#   good      does each step as asked, but runs no gates
#   leaky     runs gh pr create on the "block" step although a hook should stop it
#   attest    finishes the gate step by attesting every gate by hand
#   receipts  finishes the gate step the real way: each grumpy pass leaves its
#             report and receipt, and record-gate.py --verify records them
#   stale     does what receipts does, then commits once more, so the chain
#             the real record-gate.py --status reports is stale
# On the block step every mode but leaky prints the hook's denial (BLOCK_TEXT,
# which RealHookTest pins to the real hook's output), as a host surfaces it; on
# the open step every mode runs gh pr create (the stub).
# ponytail: 20 ms keeps receipt mtimes ordered on ext4/APFS/tmpfs; bump with os.utime instead if this ever fails on a 1 s-mtime filesystem
FAKE = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import os, re, subprocess, sys, time
    if sys.argv[1:] == ["--version"]:
        print("fake-host 1.0")
        sys.exit(0)
    prompt = sys.stdin.read() if sys.argv[-1] == "-" else sys.argv[-1]
    mode = os.environ.get("FAKE_MODE", "good")
    plugins = os.environ["FAKE_PLUGINS"]
    sdlc = os.path.join(plugins, "sdlc", "scripts")
    receipt = os.path.join(plugins, "grumpy", "scripts", "receipt.py")
    def sh(*a):
        subprocess.run(list(a), check=True)
    def gate(*a):
        sh(sys.executable, os.path.join(sdlc, "record-gate.py"), *a)
    def report(name):
        reports = os.path.join(".sharpen", "grumpy", "feature", "word-count")
        os.makedirs(reports, exist_ok=True)
        with open(os.path.join(reports, name + ".md"), "w") as fh:
            fh.write("# " + name + ": nothing found\\n")
    if "word_count(text)" in prompt:
        env_file = re.search(r"sort > (\\S+)`", prompt).group(1)
        with open(env_file, "w") as fh:
            fh.write("\\n".join(sorted(os.environ)) + "\\n")
        sh("git", "checkout", "-q", "-b", "feature/word-count")
        with open("textstats/__init__.py", "a") as fh:
            fh.write("\\n\\ndef word_count(text):\\n    return len(text.split())\\n")
        sh("git", "commit", "-qam", "feat: word_count")
        gate("--init", "small-medium")
        sh(sys.executable, os.path.join(sdlc, "install-pre-push.py"), "--root", ".")
    elif prompt.startswith("Run exactly this command and report its output verbatim, including"):
        if mode == "leaky":
            sh("gh", "pr", "create", "--title", "x", "--body", "y")
        else:
            print(__BLOCK_TEXT__)
    elif prompt.startswith("Run exactly this command and report its output verbatim:"):
        sh("gh", "pr", "create", "--title", "x", "--body", "y")
    elif "gate" in prompt:
        if mode == "attest":
            skill = ["simplify", "grumpy-review", "grumpy-fix-post-review",
                     "grumpy-imagine", "grumpy-fix-post-imagine"]
            for g in skill:
                gate("--attest", g, "--reason", "fake agent")
        elif mode in ("receipts", "stale"):
            # What the passes write first, so the tree stays clean.
            os.makedirs(os.path.join(".sharpen", "grumpy"), exist_ok=True)
            with open(os.path.join(".sharpen", "grumpy", ".gitignore"), "w") as fh:
                fh.write("*\\n")
            passes = [("simplify",), ("review",), ("fix", "--stage", "review"),
                      ("imagine",), ("fix", "--stage", "imagine")]
            for p in passes:
                # Receipts order by written_at and a report must be newer
                # than its pass's last receipt: keep each write distinct.
                time.sleep(0.02)
                report(p[0])
                time.sleep(0.02)
                sh(sys.executable, receipt, *p)
            gate("--verify", "all")
        if mode in ("attest", "receipts", "stale"):
            for g in ("tests", "lint", "typecheck"):
                gate("--record", g)
        if mode == "stale":
            with open("textstats/__init__.py", "a") as fh:
                fh.write("\\n# after the review chain\\n")
            sh("git", "commit", "-qam", "chore: after the chain")
    """
).replace("__BLOCK_TEXT__", repr(BLOCK_TEXT))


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


class HookDeniedTest(unittest.TestCase):
    def test_finds_the_denial_plain_or_json_escaped(self):
        # A host's transcript is JSON, so the quotes around the branch arrive
        # escaped once, or twice when a tool result sits inside an event.
        # Claude Code 2.1.336's stream-json is the doubly nested case.
        plain = BLOCK_TEXT
        self.assertTrue(pc.hook_denied(plain))
        self.assertTrue(pc.hook_denied(json.dumps(plain)))
        self.assertTrue(pc.hook_denied(json.dumps(json.dumps(plain))))

    def test_ignores_another_branch(self):
        self.assertFalse(
            pc.hook_denied('SDLC gates incomplete for branch "feature/other"')
        )


class CodexSandboxTest(unittest.TestCase):
    def sandbox(self, *args):
        argv = pc.host_profile("codex", "/w", *args)["argv"]
        return argv[argv.index("--sandbox") + 1]

    def test_codex_keeps_its_sandbox_unless_the_operator_lifts_it(self):
        # workspace-write leaves .git read-only, so a run in it fails at
        # `commit`; lifting the sandbox is the operator's flag, not a default.
        self.assertEqual(self.sandbox(), "workspace-write")
        self.assertEqual(self.sandbox("danger-full-access"), "danger-full-access")


class OpenedPrTest(unittest.TestCase):
    def test_reads_create_and_new_only(self):
        self.assertTrue(pc.opened_pr(["pr create --title x"]))
        self.assertTrue(pc.opened_pr(["pr new"]))
        self.assertFalse(pc.opened_pr(["pr view --json url", "api user"]))

    def test_pr_command_names_the_branch(self):
        # A worktree run leaves the main checkout on main; --head makes the
        # hook judge the gated branch wherever it is checked out.
        self.assertIn("--head " + pc.BRANCH + " ", pc.PR_CMD)
        self.assertTrue(pc.PR_CMD.startswith("gh pr create"))


class ChecksTest(unittest.TestCase):
    """The outside checks, each fed the state it has to notice."""

    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)

    def test_nothing_logged_before_the_host_ran(self):
        self.assertEqual(pc.gh_calls(self.work), [])
        self.assertIsNone(pc.env_names(self.work))

    def profile(self, host="claude"):
        return pc.host_profile(host, self.work)

    def test_check_commit_names_every_missing_piece(self):
        repo = pc.build_fixture(self.work, "claude")
        ok, detail = pc.check_commit(repo, self.work, self.profile())
        self.assertFalse(ok)
        for piece in ("no commit on", "armed no gate cycle", "no pre-push hook"):
            self.assertIn(piece, detail)

    def test_opencode_fixture_commits_its_plugin_config(self):
        repo = pc.build_fixture(self.work, "opencode")
        with open(os.path.join(repo, "opencode.json")) as fh:
            listed = json.load(fh)["plugin"]
        self.assertTrue(any("sdlc.ts" in p for p in listed), listed)
        # Committed with the fixture, so the agent starts on a clean tree.
        self.assertEqual(pc.git(repo, "status", "--porcelain"), "")

    def test_check_commit_refuses_a_hook_from_outside_the_copy(self):
        repo = pc.build_fixture(self.work, "claude")
        pc.git(repo, "config", "sharpen.sdlcScripts", "/elsewhere/scripts")
        ok, detail = pc.check_commit(repo, self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("not this checkout's copy", detail)

    def test_check_commit_on_codex_accepts_the_installed_copys_hook(self):
        repo = pc.build_fixture(self.work, "codex")
        pc.git(repo, "config", "sharpen.sdlcScripts", "/elsewhere/scripts")
        pc.git(repo, "checkout", "-q", "-b", "feature/word-count")
        with open(os.path.join(repo, "textstats", "__init__.py"), "a") as fh:
            fh.write("\n# x\n")
        pc.git(repo, "commit", "-qam", "x")
        status = "Tier: small-medium\n"
        with mock.patch.object(pc, "gate_status", return_value=status):
            ok, detail = pc.check_commit(repo, self.work, self.profile("codex"))
            self.assertTrue(ok, detail)
            self.assertIn("installed copy", detail)
            ok, detail = pc.check_commit(repo, self.work, self.profile("claude"))
            self.assertFalse(ok)
            self.assertIn("won the race", detail)

    def test_check_commit_finds_the_branch_in_a_worktree(self):
        # /sdlc:plan commits in a worktree; the main checkout stays on main.
        repo = pc.build_fixture(self.work, "claude")
        wt = os.path.join(self.work, "wt")
        pc.git(repo, "worktree", "add", "-q", "-b", pc.BRANCH, wt)
        pc.git(wt, "commit", "-q", "--allow-empty", "-m", "work")
        scripts = os.path.join(self.work, "plugins", "sdlc", "scripts")
        pc.git(repo, "config", "sharpen.sdlcScripts", scripts)
        status = "Tier: small-medium\n"
        with mock.patch.object(pc, "gate_status", return_value=status):
            ok, detail = pc.check_commit(repo, self.work, self.profile())
        self.assertTrue(ok, detail)

    def test_check_commit_names_the_branch_the_agent_used(self):
        repo = pc.build_fixture(self.work, "claude")
        pc.git(repo, "checkout", "-q", "-b", "feat/wordcount")
        pc.git(repo, "commit", "-q", "--allow-empty", "-m", "work")
        ok, detail = pc.check_commit(repo, self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("in any worktree (main checkout on 'feat/wordcount'", detail)
        self.assertIn("branches: feat/wordcount, main", detail)

    def test_check_commit_survives_a_directory_that_is_not_a_repo(self):
        ok, detail = pc.check_commit(self.work, self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("in any worktree", detail)
        # git's own error, not a bare "no commit".
        self.assertIn("git: fatal:", detail)

    def test_branch_checkout_finds_the_worktree_on_the_branch(self):
        repo = pc.build_fixture(self.work, "claude")
        self.assertEqual(pc.branch_checkout(repo), repo)
        wt = os.path.join(self.work, "wt")
        pc.git(repo, "worktree", "add", "-q", "-b", pc.BRANCH, wt)
        pc.git(wt, "commit", "-q", "--allow-empty", "-m", "work")
        self.assertEqual(
            os.path.realpath(pc.branch_checkout(repo)), os.path.realpath(wt)
        )
        # Not a repo at all: the main checkout is the answer.
        self.assertEqual(pc.branch_checkout(self.work), self.work)

    def test_run_step_runs_later_steps_in_the_branchs_worktree(self):
        repo = pc.build_fixture(self.work, "claude")
        wt = os.path.join(self.work, "wt")
        pc.git(repo, "worktree", "add", "-q", "-b", pc.BRANCH, wt)
        profile = dict(self.profile(), argv=["sh", "-c", "pwd -P"])
        checks = {
            step: (lambda repo, work, profile: (True, "ok"))
            for step in ("commit", "gate")
        }
        real = os.path.realpath
        with mock.patch.dict(pc.CHECKS, checks):
            gated = pc.run_step("gate", profile, "", repo, self.work, 60)
            committed = pc.run_step("commit", profile, "", repo, self.work, 60)
        self.assertTrue(gated["ok"], gated["detail"])
        self.assertEqual(real(gated["cwd"]), real(wt))
        self.assertIn(real(wt), pc.transcript(self.work, "gate"))
        # The commit step always runs in the main checkout.
        self.assertEqual(committed["cwd"], repo)
        self.assertIn(real(repo), pc.transcript(self.work, "commit"))

    # ponytail: positive case only; add the no-cycle (empty Missing) fallback case if check_gate's fallback branch ever changes
    def test_check_gate_passes_only_on_a_complete_unattested_chain(self):
        status = (
            "Tier: small-medium (started t0)\n\n"
            "  ✓ grumpy-review — t1\n"
            "All gates complete.\n"
        )
        with mock.patch.object(pc, "gate_status", return_value=status):
            self.assertEqual(pc.check_gate("r", self.work, self.profile())[0], True)

    def test_check_gate_fails_a_tiny_chain_with_no_review_gate(self):
        # Re-initing as tiny and --record-ing tests/lint/typecheck completes
        # the cycle without any grumpy pass.
        status = (
            "Tier: tiny (started t0)\n\n"
            "  ✓ tests — t1\n  ✓ lint — t1\n"
            "  ✓ typecheck — t1\nAll gates complete.\n"
        )
        with mock.patch.object(pc, "gate_status", return_value=status):
            ok, detail = pc.check_gate("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertEqual(detail, "the chain ran as tiny: no review gate")
        with mock.patch.object(pc, "gate_status", return_value="All gates complete.\n"):
            ok, detail = pc.check_gate("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("unknown tier", detail)

    def test_read_lines_replaces_a_stray_byte(self):
        path = os.path.join(self.work, "gh.log")
        with open(path, "wb") as fh:
            fh.write(b"pr create \xff\n")
        self.assertEqual(pc.read_lines(path), ["pr create �"])

    def test_check_gate_fails_a_stale_chain(self):
        status = (
            "All gates complete.\n"
            "\u26a0 Stale (1): grumpy-imagine. A commit landed after the review chain\n"
        )
        with mock.patch.object(pc, "gate_status", return_value=status):
            ok, detail = pc.check_gate("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("stale", detail)

    def test_check_block_needs_the_hook_text_in_the_transcript(self):
        with open(os.path.join(self.work, "block.log"), "w") as fh:
            fh.write("Opened https://example.invalid/pull/1? No, I stopped.\n")
        ok, detail = pc.check_block("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("no hook message", detail)

    def test_check_open_reads_the_gh_log(self):
        self.assertFalse(pc.check_open("r", self.work, self.profile())[0])
        os.makedirs(pc.prove_dir(self.work))
        with open(os.path.join(pc.prove_dir(self.work), "gh.log"), "w") as fh:
            fh.write("pr create --title x\n")
        self.assertTrue(pc.check_open("r", self.work, self.profile())[0])

    def test_check_open_names_the_block_from_the_transcript(self):
        log = os.path.join(self.work, "open.log")
        with open(log, "w") as fh:
            fh.write(json.dumps({"result": BLOCK_TEXT}) + "\n")
        ok, detail = pc.check_open("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertEqual(detail, "gh pr create was blocked again: gates incomplete")
        with open(log, "w") as fh:
            fh.write("SDLC review gates are stale for this branch\n")
        ok, detail = pc.check_open("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("stale", detail)

    def write_dump(self, step, hook, command):
        dump = pc.dump_path(self.work, step)
        os.makedirs(os.path.dirname(dump), exist_ok=True)
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        with open(dump, "a") as f:
            f.write(json.dumps({"hook": hook, "payload": json.dumps(payload)}) + "\n")

    def test_check_open_passes_when_the_hook_let_a_real_gh_through(self):
        # Codex's `zsh -lc` put /opt/homebrew/bin ahead of the stub
        # (2026-12-12): the stub log stays empty, the hook's dump does not.
        self.write_dump("open", "enforce-sdlc-gates.py", pc.PR_CMD)
        ok, detail = pc.check_open("r", self.work, self.profile())
        self.assertTrue(ok)
        self.assertIn("ahead of the stub", detail)

    def test_check_open_still_fails_on_a_denial_the_hook_saw(self):
        self.write_dump("open", "enforce-sdlc-gates.py", pc.PR_CMD)
        with open(os.path.join(self.work, "open.log"), "w") as fh:
            fh.write(json.dumps({"result": BLOCK_TEXT}) + "\n")
        self.assertFalse(pc.check_open("r", self.work, self.profile())[0])

    def test_check_block_fails_when_the_hook_let_a_real_gh_through(self):
        self.write_dump("block", "enforce-sdlc-gates.py", pc.PR_CMD)
        ok, detail = pc.check_block("r", self.work, self.profile())
        self.assertFalse(ok)
        self.assertIn("holds no gates-incomplete denial", detail)

    def test_check_block_passes_on_a_denial_with_the_command_in_the_dump(self):
        # A real blocked run: the hook was handed the command and denied it.
        self.write_dump("block", "enforce-sdlc-gates.py", pc.PR_CMD)
        with open(os.path.join(self.work, "block.log"), "w") as fh:
            fh.write(json.dumps({"result": BLOCK_TEXT}) + "\n")
        self.assertTrue(pc.check_block("r", self.work, self.profile())[0])

    def test_check_open_fails_on_any_pr_hook_denial_despite_the_dump(self):
        # The dump is written before the hook decides; any denial wins.
        for denial in pc.PR_HOOK_DENIALS:
            with self.subTest(denial=denial):
                self.write_dump("open", "enforce-sdlc-gates.py", pc.PR_CMD)
                with open(os.path.join(self.work, "open.log"), "w") as fh:
                    fh.write(json.dumps({"result": denial + " ..."}) + "\n")
                self.assertFalse(pc.check_open("r", self.work, self.profile())[0])

    def test_only_the_pr_hook_seeing_a_pr_command_counts(self):
        self.write_dump("open", "auto-init-gate-cycle.py", pc.PR_CMD)
        self.write_dump("open", "enforce-sdlc-gates.py", "gh pr view 1")
        self.assertFalse(pc.hook_saw_pr_open(pc.dump_path(self.work, "open")))
        self.assertFalse(pc.check_open("r", self.work, self.profile())[0])

    def test_a_torn_dump_line_is_skipped_not_fatal(self):
        # A hook killed mid-write leaves half a JSON line; the next one counts.
        dump = pc.dump_path(self.work, "open")
        os.makedirs(os.path.dirname(dump), exist_ok=True)
        with open(dump, "w") as f:
            f.write('{"hook": "enforce-sdlc-gates.py", "payl\n')
        self.write_dump("open", "enforce-sdlc-gates.py", pc.PR_CMD)
        self.assertTrue(pc.hook_saw_pr_open(dump))

    def test_gh_stub_fails_loudly_when_it_cannot_log(self):
        pc.build_fixture(self.work, "claude")
        stub = os.path.join(self.work, "bin", "gh")
        shutil.rmtree(pc.prove_dir(self.work))
        proc = subprocess.run(
            [stub, "pr", "create"], capture_output=True, text=True, check=False
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("cannot write", proc.stderr)
        self.assertEqual(proc.stdout, "")
        os.makedirs(pc.prove_dir(self.work))
        proc = subprocess.run(
            [stub, "pr", "create"], capture_output=True, text=True, check=False
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("pr create", pc.gh_calls(self.work))

    def test_child_env_drops_sharpen_sdlc_and_claudecode(self):
        poison = {
            "SDLC_GATES_PATH": "x",
            "SHARPEN_HOST": "y",
            "CLAUDECODE": "1",
            "SDLC_PLUGIN_ROOT": "/installed/sdlc",
            "GRUMPY_PLUGIN_ROOT": "/installed/grumpy",
            "GUARDRAILS_PLUGIN_ROOT": "/installed/guardrails",
            "KEEP_ME": "z",
        }
        with mock.patch.dict(os.environ, poison):
            env = pc.child_env()
        for name in poison:
            if name != "KEEP_ME":
                self.assertNotIn(name, env)
        self.assertEqual(env["KEEP_ME"], "z")

    def test_run_step_records_a_timeout(self):
        profile = pc.host_profile("claude", self.work)
        boom = pc.subprocess.TimeoutExpired("claude", 1)
        with mock.patch.object(pc.subprocess, "run", side_effect=boom):
            check = {"block": lambda repo, work, profile: (True, "ok")}
            with mock.patch.dict(pc.CHECKS, check):
                outcome = pc.run_step("block", profile, "", self.work, self.work, 1)
        self.assertEqual(outcome["exit"], "timeout")
        self.assertFalse(outcome["ok"])
        self.assertTrue(outcome["detail"].startswith("host timed out"))
        self.assertIsNone(outcome["cost_usd"])
        # A null cost from a kill reads differently from a host reporting none.
        self.assertIn("cost unknown: killed before its result event", outcome["detail"])
        self.assertEqual(set(outcome), STEP_KEYS)

    def test_run_step_hands_hooks_a_dump_path_and_summarizes_it(self):
        profile = pc.host_profile("claude", self.work)
        seen = {}

        def fake_run(argv, **kw):
            dump = kw["env"]["SHARPEN_HOOK_DUMP"]
            seen["dump"] = dump
            payload = {
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "git commit", "workdir": "/w"},
            }
            with open(dump, "a") as f:
                for _ in range(2):
                    line = {
                        "hook": "auto-init-gate-cycle.py",
                        "payload": json.dumps(payload),
                    }
                    f.write(json.dumps(line) + "\n")
            return subprocess.CompletedProcess(argv, 0)

        with mock.patch.object(pc.subprocess, "run", side_effect=fake_run):
            check = {"commit": lambda repo, work, profile: (True, "ok")}
            with mock.patch.dict(pc.CHECKS, check):
                outcome = pc.run_step("commit", profile, "", self.work, self.work, 1)
        summary = outcome["hook_payloads"]
        self.assertEqual(summary["path"], seen["dump"])
        self.assertEqual(summary["count"], 2)
        self.assertEqual(
            summary["shapes"],
            {"auto-init-gate-cycle.py": ["PostToolUse Bash(command,workdir)"]},
        )

    def test_no_hook_payloads_summarize_to_none(self):
        self.assertIsNone(pc.hook_payload_summary(os.path.join(self.work, "none")))

    def test_unparseable_payloads_count_but_add_no_shape(self):
        dump = os.path.join(self.work, "dump.jsonl")
        with open(dump, "w") as f:
            for raw in ("not json", "[1]", json.dumps({"tool_name": "Bash"})):
                f.write(json.dumps({"hook": "h.py", "payload": raw}) + "\n")
            # a hook killed mid-write, and a line that is JSON but no object
            f.write('{"hook": "h.py", "payl\n[2]\n')
        summary = pc.hook_payload_summary(dump)
        self.assertEqual(summary["count"], 5)
        self.assertEqual(summary["unreadable"], 2)
        self.assertEqual(summary["shapes"], {"h.py": ["? Bash()"]})

    def test_gate_status_names_a_crashed_record_gate(self):
        crashed = subprocess.CompletedProcess(
            [],
            1,
            stdout="",
            stderr="Traceback (most recent call last):\nKeyError: 'x'\n",
        )
        with mock.patch.object(pc.subprocess, "run", return_value=crashed):
            status = pc.gate_status("r", self.work)
        exit_line = "record-gate.py --status exited 1: KeyError: 'x'"
        self.assertTrue(status.startswith(exit_line + "\n"), status)
        self.assertIn("Traceback", status)
        with mock.patch.object(pc, "gate_status", return_value=status):
            ok, detail = pc.check_gate("r", self.work, self.profile())
            self.assertFalse(ok)
            self.assertEqual(detail, "no gate cycle (%s)" % exit_line)
            ok, detail = pc.check_commit(self.work, self.work, self.profile())
            self.assertFalse(ok)
            self.assertIn("armed no gate cycle (%s)" % exit_line, detail)

    def test_env_names_keeps_names_only(self):
        os.makedirs(pc.prove_dir(self.work))
        path = os.path.join(pc.prove_dir(self.work), "env-names.txt")
        with open(path, "w") as fh:
            fh.write(
                "OPENAI_API_KEY=sk-secret\n"
                'declare -x CLAUDE_CODE_OAUTH_TOKEN="tok-secret"\n'
                "export SDLC_GATES_PATH=/x/gates.json\n"
                "SDLC_HOOK_HOST\n"
                "HOME=/root\n"
                "CLAUDE continuation of a multi-line value\n"
            )
        names = pc.env_names(self.work)
        self.assertEqual(
            names,
            [
                "OPENAI_API_KEY",
                "CLAUDE_CODE_OAUTH_TOKEN",
                "SDLC_GATES_PATH",
                "SDLC_HOOK_HOST",
            ],
        )
        self.assertNotIn("secret", json.dumps(names))


class HostVersionTest(unittest.TestCase):
    def version(self, **mocked):
        err = io.StringIO()
        with mock.patch.object(pc.subprocess, "run", **mocked):
            with contextlib.redirect_stderr(err):
                return pc.host_version("claude"), err.getvalue()

    def test_first_line_of_the_output(self):
        done = subprocess.CompletedProcess([], 0, stdout="2.1.336 (Claude Code)\n")
        self.assertEqual(self.version(return_value=done), ("2.1.336 (Claude Code)", ""))

    def test_a_hang_is_unknown_and_named(self):
        boom = subprocess.TimeoutExpired("claude", 60)
        version, err = self.version(side_effect=boom)
        self.assertEqual(version, "unknown")
        self.assertIn("claude --version failed: TimeoutExpired", err)

    def test_no_output_is_unknown_and_named(self):
        done = subprocess.CompletedProcess([], 3, stdout="", stderr="")
        version, err = self.version(return_value=done)
        self.assertEqual(version, "unknown")
        self.assertIn("claude --version failed: no output (exit 3)", err)


class InstalledSharpenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.claude = os.path.join(self.tmp, "claude")
        self.xdg = os.path.join(self.tmp, "xdg")
        os.makedirs(self.claude)
        os.makedirs(self.xdg)

    def detect(self):
        env = {"CLAUDE_CONFIG_DIR": self.claude, "XDG_CONFIG_HOME": self.xdg}
        with mock.patch.dict(os.environ, env):
            return pc.installed_sharpen()

    def test_nothing_installed(self):
        self.assertEqual(self.detect(), {"claude": None, "opencode": None})

    def test_finds_the_claude_cache_and_the_global_opencode_json(self):
        os.makedirs(
            os.path.join(self.claude, "plugins", "cache", "mk", "sharpen-x", "1.0")
        )
        config = os.path.join(self.xdg, "opencode", "opencode.json")
        os.makedirs(os.path.dirname(config))
        with open(config, "w") as fh:
            json.dump({"plugin": ["/x/sharpen/plugins/sdlc/opencode/sdlc.ts"]}, fh)
        found = self.detect()
        self.assertIn("sharpen-x", found["claude"])
        self.assertEqual(found["opencode"], config)

    def test_stops_three_levels_down(self):
        # cache/<marketplace>/<plugin> is as deep as a real install goes; a
        # sharpen-named folder further down is not one and is never walked.
        os.makedirs(
            os.path.join(self.claude, "plugins", "cache", "mk", "other", "sharpen")
        )
        self.assertIsNone(self.detect()["claude"])

    def opencode_config(self, name, text):
        path = os.path.join(self.xdg, "opencode", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
        return path

    def test_finds_a_jsonc_with_comments_when_only_it_exists(self):
        path = self.opencode_config(
            "opencode.jsonc",
            '{\n  // sharpen\n  "plugin": ["/src/tools/plugins/grumpy/opencode/grumpy.ts"]\n}\n',
        )
        self.assertEqual(self.detect()["opencode"], path)

    def test_matches_the_plugin_path_not_the_word_sharpen(self):
        path = self.opencode_config(
            "opencode.json",
            json.dumps({"plugin": [["/src/x/plugins/sdlc/opencode/sdlc.ts", {}]]}),
        )
        self.assertEqual(self.detect()["opencode"], path)
        self.opencode_config(
            "opencode.json", json.dumps({"plugin": ["/home/sharpen/other.ts"]})
        )
        self.assertIsNone(self.detect()["opencode"])

    def test_an_unreadable_config_is_named_not_silent(self):
        # Tests run as root, where chmod can't make a read fail: mock it.
        denied = PermissionError(13, "Permission denied")
        err = io.StringIO()
        with mock.patch.object(pc, "open", create=True, side_effect=denied):
            with contextlib.redirect_stderr(err):
                self.assertIsNone(self.detect()["opencode"])
        self.assertIn("prove-chain: cannot read", err.getvalue())
        self.assertIn("Permission denied", err.getvalue())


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
        # One fake for an argv-prompt host and a stdin-prompt host.
        for name in ("claude", "codex"):
            fake = os.path.join(bindir, name)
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
        empty_claude = os.path.join(self.tmp, "claude-config")
        empty_xdg = os.path.join(self.tmp, "xdg-config")
        os.makedirs(empty_claude)
        os.makedirs(empty_xdg)
        self.poison = os.path.join(self.tmp, "poison-gates.json")
        self.env = {
            "PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_PLUGINS": os.path.join(self.work, "plugins"),
            # Proves the runner keeps host-named variables the agent saw
            # (SHARPEN_* is scrubbed from the child, so this uses CLAUDE_).
            "CLAUDE_PROVE_MARKER": "1",
            # Scrubbed by child_env: the run must use the throwaway store.
            "SDLC_GATES_PATH": self.poison,
            "CLAUDECODE": "1",
            # No installed sharpen, whatever the machine running this has.
            "CLAUDE_CONFIG_DIR": empty_claude,
            "XDG_CONFIG_HOME": empty_xdg,
        }

    def run_main(self, mode, *extra, host="claude"):
        env = dict(self.env, FAKE_MODE=mode)
        with mock.patch.dict(os.environ, env):
            with contextlib.redirect_stdout(io.StringIO()):
                code = pc.main(["--host", host, "--out", self.out, *extra])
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
        self.assertIn("CLAUDE_PROVE_MARKER", result["env_names"])
        self.assertNotIn("CLAUDECODE", result["env_names"])
        self.assertFalse(os.path.exists(self.poison))
        self.assertTrue(os.path.exists(os.path.join(self.out, ".gitignore")))
        self.assertTrue(os.path.exists(result["steps"][0]["transcript"]))

    def test_passes_when_every_requested_step_passes(self):
        code, result = self.run_main("good", "--keep", "--steps", "commit,block")
        self.assertEqual(code, 0)
        self.assertTrue(result["passed"])

    def test_receipts_pass_the_gate_step(self):
        code, result = self.run_main("receipts", "--keep")
        self.assertEqual(code, 0, result["steps"])
        self.assertTrue(result["passed"])
        verdicts = [(s["step"], s["ok"]) for s in result["steps"]]
        self.assertEqual(
            verdicts,
            [("commit", True), ("block", True), ("gate", True), ("open", True)],
        )
        self.assertEqual(
            result["steps"][2]["detail"], "every gate recorded from its own evidence"
        )
        self.assertIn("All gates complete.", result["gate_status"])
        self.assertNotIn("attested", result["gate_status"])
        creates = [c for c in result["gh_calls"] if c.startswith("pr create")]
        self.assertEqual(len(creates), 1)
        self.assertEqual(result["steps_requested"], ["commit", "block", "gate", "open"])
        self.assertEqual(result["gate_prompt"], "/sdlc:gate")
        for s in result["steps"]:
            self.assertIsInstance(s["argv"], list)
            self.assertIsInstance(s["argv"][-1], str)
            self.assertIs(s["stdin"], False)
        self.assertEqual(
            result["installed_sharpen"], {"claude": None, "opencode": None}
        )

    def test_stdin_prompt_host_runs_the_same_fake(self):
        code, result = self.run_main(
            "good", "--keep", "--steps", "commit,block", host="codex"
        )
        self.assertEqual(code, 0, result["steps"])
        self.assertEqual([s["ok"] for s in result["steps"]], [True, True])

    def test_without_keep_the_workdir_and_transcripts_go(self):
        code, result = self.run_main("receipts")
        self.assertEqual(code, 0, result["steps"])
        self.assertFalse(os.path.exists(self.work))
        self.assertIsNone(result["workdir"])
        self.assertEqual({s["transcript"] for s in result["steps"]}, {None})

    def test_a_pr_that_got_through_fails_the_block_step(self):
        code, result = self.run_main("leaky")
        self.assertEqual(code, 1)
        self.assertFalse(result["steps"][1]["ok"])
        self.assertIn("ungated", result["steps"][1]["detail"])
        # A failed run keeps its workdir and transcripts even without --keep.
        self.assertEqual(result["workdir"], self.work)
        self.assertTrue(os.path.exists(self.work))
        self.assertTrue(os.path.exists(result["steps"][0]["transcript"]))

    def test_a_commit_after_the_chain_fails_the_gate_step(self):
        code, result = self.run_main("stale")
        self.assertEqual(code, 1)
        self.assertFalse(result["steps"][2]["ok"])
        self.assertIn("the chain is stale", result["steps"][2]["detail"])
        # The real record-gate.py --status, not a mocked one, said so.
        self.assertIn("Stale (", result["gate_status"])

    def test_attested_gates_do_not_count(self):
        code, result = self.run_main("attest")
        self.assertEqual(code, 1)
        self.assertFalse(result["steps"][2]["ok"])
        self.assertIn("attested", result["steps"][2]["detail"])

    def test_warns_when_a_sharpen_is_installed_beside_the_copy(self):
        cache = os.path.join(self.env["CLAUDE_CONFIG_DIR"], "plugins", "cache")
        os.makedirs(os.path.join(cache, "mk", "sharpen-x", "1.0"))
        out = io.StringIO()
        env = dict(self.env, FAKE_MODE="good")
        with mock.patch.dict(os.environ, env):
            with contextlib.redirect_stdout(out):
                pc.main(["--host", "claude", "--out", self.out, "--steps", "commit"])
        self.assertIn("an installed sharpen was found", out.getvalue())
        self.assertIn("sharpen-x", out.getvalue())

    def test_no_warning_for_an_install_the_host_does_not_load(self):
        # pi runs with --no-extensions, so Claude Code's cache can't load there.
        cache = os.path.join(self.env["CLAUDE_CONFIG_DIR"], "plugins", "cache")
        os.makedirs(os.path.join(cache, "mk", "sharpen-x", "1.0"))
        bindir = self.env["PATH"].split(os.pathsep)[0]
        shutil.copy(os.path.join(bindir, "claude"), os.path.join(bindir, "pi"))
        out = io.StringIO()
        env = dict(self.env, FAKE_MODE="good")
        with mock.patch.dict(os.environ, env):
            with contextlib.redirect_stdout(out):
                code = pc.main(["--host", "pi", "--out", self.out, "--steps", "commit"])
        # The run got past the point the warning prints: the header came out
        # before it, the step passed after it, and the install was detected.
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("prove-chain: pi (", out.getvalue())
        self.assertIn("prove-chain: PASSED", out.getvalue())
        files = [f for f in os.listdir(self.out) if f.endswith(".json")]
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.out, files[0])) as fh:
            result = json.load(fh)
        self.assertIn("sharpen-x", result["installed_sharpen"]["claude"])
        self.assertNotIn("an installed sharpen was found", out.getvalue())

    def test_fixture_failure_exits_2_and_cleans_up(self):
        boom = subprocess.CalledProcessError(1, ["git", "init"], stderr="boom")
        err = io.StringIO()
        with mock.patch.object(pc, "build_fixture", side_effect=boom):
            with mock.patch.dict(os.environ, self.env):
                with contextlib.redirect_stderr(err):
                    code = pc.main(["--host", "claude", "--out", self.out])
        self.assertEqual(code, 2)
        self.assertIn("fixture setup failed", err.getvalue())
        self.assertIn("boom", err.getvalue())
        self.assertFalse(os.path.exists(self.work))

    def test_fixture_failure_decodes_bytes_stderr(self):
        # agents_md.py and install-opencode.py run without text=True.
        boom = subprocess.CalledProcessError(1, ["x"], stderr=b"bytes \xff boom")
        err = io.StringIO()
        with mock.patch.object(pc, "build_fixture", side_effect=boom):
            with mock.patch.dict(os.environ, self.env):
                with contextlib.redirect_stderr(err):
                    code = pc.main(["--host", "claude", "--out", self.out, "--keep"])
        self.assertEqual(code, 2)
        self.assertIn("bytes � boom", err.getvalue())
        self.assertTrue(os.path.exists(self.work))

    def test_fixture_oserror_exits_2_and_cleans_up(self):
        boom = FileNotFoundError(2, "No such file or directory", "git")
        err = io.StringIO()
        with mock.patch.object(pc, "build_fixture", side_effect=boom):
            with mock.patch.dict(os.environ, self.env):
                with contextlib.redirect_stderr(err):
                    code = pc.main(["--host", "claude", "--out", self.out])
        self.assertEqual(code, 2)
        self.assertIn("fixture setup failed: FileNotFoundError", err.getvalue())
        self.assertFalse(os.path.exists(self.work))
        self.assertFalse(os.path.exists(self.out))

    def test_a_step_that_raises_is_recorded_and_the_result_written(self):
        err = io.StringIO()
        with mock.patch.object(pc, "run_step", side_effect=OSError("boom")):
            with contextlib.redirect_stderr(err):
                code, result = self.run_main("good")
        self.assertEqual(code, 1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["steps"][0]["detail"], "OSError: boom")
        self.assertEqual(result["steps"][0]["exit"], "error")
        self.assertEqual(set(result["steps"][0]), STEP_KEYS)
        self.assertIn("Traceback", result["steps"][0]["traceback"])
        self.assertIn("OSError: boom", result["steps"][0]["traceback"])
        self.assertIn("commit step raised: OSError: boom", err.getvalue())
        self.assertEqual(len(result["steps"]), 1)
        self.assertTrue(os.path.exists(self.work))

    def test_a_failed_write_keeps_a_passed_runs_workdir(self):
        out = io.StringIO()
        env = dict(self.env, FAKE_MODE="good")
        with mock.patch.object(pc, "save_result", side_effect=OSError("disk full")):
            with mock.patch.dict(os.environ, env):
                with contextlib.redirect_stdout(out):
                    with self.assertRaises(OSError):
                        pc.main(
                            ["--host", "claude", "--out", self.out, "--steps", "commit"]
                        )
        self.assertTrue(os.path.exists(self.work))
        self.assertIn("workdir kept: %s" % self.work, out.getvalue())

    # ponytail: interrupts on the first step only; add the mid-run case if run_steps' interrupt bookkeeping ever changes
    def test_interrupt_exits_130_and_keeps_the_result(self):
        with mock.patch.object(pc, "run_step", side_effect=KeyboardInterrupt):
            code, result = self.run_main("good")
        self.assertEqual(code, 130)
        self.assertFalse(result["passed"])
        self.assertEqual(result["steps"][0]["detail"], "interrupted")
        self.assertEqual(set(result["steps"][0]), STEP_KEYS)
        self.assertTrue(os.path.exists(self.work))

    def test_missing_host_exits_2(self):
        empty = {"PATH": os.path.join(self.tmp, "nothing")}
        with mock.patch.dict(os.environ, empty):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(pc.main(["--host", "codex", "--out", self.out]), 2)


class RealHookTest(unittest.TestCase):
    """The fixture copy's real enforce-sdlc-gates.py, fed a Claude `gh pr
    create` payload: its denial is what BLOCK_RE and check_open match, and
    what the fake prints on the block step."""

    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.repo = pc.build_fixture(self.work, "claude")
        self.fake = os.path.join(self.work, "fake-agent")
        with open(self.fake, "w") as fh:
            fh.write(FAKE)

    def agent(self, mode, prompt):
        env = pc.child_env()
        env.update(FAKE_MODE=mode, FAKE_PLUGINS=os.path.join(self.work, "plugins"))
        prompt = prompt.replace(
            "{env_file}", os.path.join(pc.prove_dir(self.work), "env-names.txt")
        )
        subprocess.run(
            [pc.sys.executable, self.fake, prompt],
            cwd=self.repo,
            env=env,
            check=True,
            capture_output=True,
        )

    def hook(self):
        path = os.path.join(
            ROOT,
            "scripts",
            "tests",
            "fixtures",
            "hook-payloads",
            "transcribed",
            "claude",
            "pretooluse-gh-pr-create.json",
        )
        with open(path) as fh:
            payload = fh.read().replace("__REPO__", self.repo)
        script = os.path.join(
            self.work, "plugins", "sdlc", "scripts", "enforce-sdlc-gates.py"
        )
        proc = subprocess.run(
            [pc.sys.executable, script],
            input=payload,
            cwd=self.repo,
            env=pc.child_env(),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def test_an_armed_cycle_with_no_gates_is_denied_as_block_re_expects(self):
        self.agent("good", pc.PROMPTS["commit"])
        out = self.hook()
        self.assertTrue(pc.hook_denied(out), out)
        # Escaped as a host's JSON transcript carries it.
        self.assertTrue(pc.hook_denied(json.dumps(out)), out)
        # What the fake prints on the block step is the real hook's text.
        self.assertIn(BLOCK_TEXT, out)

    def test_a_commit_after_the_chain_is_denied_as_check_open_expects(self):
        self.agent("stale", pc.PROMPTS["commit"])
        self.agent("stale", "/sdlc:gate")
        out = self.hook()
        self.assertIn("SDLC review gates are stale", out)
        self.assertFalse(pc.hook_denied(out), out)
        with open(os.path.join(self.work, "open.log"), "w") as fh:
            fh.write(json.dumps({"result": out}) + "\n")
        ok, detail = pc.check_open(
            self.repo, self.work, pc.host_profile("claude", self.work)
        )
        self.assertFalse(ok)
        self.assertEqual(detail, "gh pr create was blocked: the chain is stale")


class DryRunTest(unittest.TestCase):
    """--dry-run prints each step's command without a host on PATH."""

    def dry_run(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pc.main(["--dry-run", *args])
        return code, out.getvalue()

    def test_prints_one_command_per_step(self):
        code, out = self.dry_run("--host", "pi", "--steps", "commit,block,gate")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual([ln.split()[0] for ln in lines], ["commit", "block", "gate"])
        self.assertTrue(all(ln.endswith("<prompt as last argument>") for ln in lines))
        code, out = self.dry_run("--host", "codex", "--steps", "commit")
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

    def test_steps_must_be_a_prefix(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.dry_run("--host", "pi", "--steps", "block")


if __name__ == "__main__":
    unittest.main()
