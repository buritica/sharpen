#!/usr/bin/env python3
"""
Stdlib tests for the JSON-backed SDLC gate system (no pip install).

Covers gate_store logic plus the three hooks + the CLI driven as real
subprocesses with JSON on stdin, asserting exit codes (0 allow, 2 deny).

Run: python3 plugins/sdlc/tests/test_gate.py
"""

import importlib.util
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)

# Every subprocess this file spawns inherits the current environment (either
# implicitly, or via `dict(os.environ, ...)`), so setting this once here
# isolates every test — in-process calls too, since gate_store reads the env
# var live on each call — from the real `~/.cache/sharpen/cross-repo-routes.json`
# on whatever machine runs the suite. One shared file for the whole module is
# safe: registry entries are keyed by absolute temp-repo paths from
# `tempfile.mkdtemp()`, which never collide across tests.
os.environ["SDLC_CROSS_REPO_ROUTES_PATH"] = os.path.join(
    tempfile.mkdtemp(), "cross-repo-routes.json"
)

# These suites exercise routing, ordering and invalidation through the
# event-only recorder; receipt-backed recording has its own suite
# (test_receipts.py). Opt every cycle these tests create out of receipts.
os.environ["SDLC_GATE_EVIDENCE"] = "events"

import gate_store as gs  # noqa: E402
import hook_out as ho  # noqa: E402

auto = importlib.util.module_from_spec(  # the hook's filename has dashes
    importlib.util.spec_from_file_location(
        "auto_record", os.path.join(SCRIPTS, "auto-record-skill-gate.py")
    )
)
auto.__spec__.loader.exec_module(auto)

record_gate_mod = importlib.util.module_from_spec(  # ditto, for unit-level access
    importlib.util.spec_from_file_location(
        "record_gate_cli", os.path.join(SCRIPTS, "record-gate.py")
    )
)
record_gate_mod.__spec__.loader.exec_module(record_gate_mod)

RECORD = os.path.join(SCRIPTS, "record-gate.py")
ENFORCE = os.path.join(SCRIPTS, "enforce-sdlc-gates.py")
BLOCK = os.path.join(SCRIPTS, "block-direct-gate-record.py")
AUTO = os.path.join(SCRIPTS, "auto-record-skill-gate.py")
AUTO_INIT = os.path.join(SCRIPTS, "auto-init-gate-cycle.py")


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True)


def make_repo(branch="feat/x"):
    repo = tempfile.mkdtemp()
    git(repo, "init", "-q", "-b", branch)
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    return repo


def run_hook(script, payload, repo, gates_path):
    env = dict(os.environ, SDLC_GATES_PATH=gates_path)
    return subprocess.run(
        ["python3", script],
        input=json.dumps(payload).encode(),
        capture_output=True,
        cwd=repo,
        env=env,
    )


def run_cli(args, repo, gates_path):
    env = dict(os.environ, SDLC_GATES_PATH=gates_path)
    return subprocess.run(
        ["python3", RECORD, *args], capture_output=True, cwd=repo, env=env
    )


def seed_gate(gates_path, branch, gate):
    # Fixtures that need a skill-gated gate already recorded go through the
    # store the way the auto-record hook does, rather than weakening the guard.
    gs.update_store(
        gates_path, lambda d: gs.record_gate(d, branch, gate, authorized=True)
    )


def stdout_json(tc, r):
    """The hook's stdout payload, asserted to be exactly one JSON object.

    Unknown keys fail the harness's schema validation and take the whole
    payload down with them, so the hook tests check the shape rather than
    just looking for text somewhere in the output."""
    out = r.stdout.decode().strip()
    tc.assertTrue(out, "expected a JSON payload on stdout, got nothing")
    return json.loads(out)


def read_text(path):
    with open(path) as f:
        return f.read()


def read_json(path):
    with open(path) as f:
        return json.load(f)


def clean_env():
    # Drop the SDLC_GATES_PATH pin so default_store_path resolves the store
    # itself (via --git-common-dir) — what the shared-store tests exercise.
    env = dict(os.environ)
    env.pop("SDLC_GATES_PATH", None)
    return env


class StoreTest(unittest.TestCase):
    def test_init_refuses_main(self):
        for b in ("main", "master"):
            with self.assertRaises(ValueError):
                gs.init_gates({}, b, "tiny")

    def test_init_invalid_tier(self):
        with self.assertRaises(ValueError):
            gs.init_gates({}, "feat/x", "huge")

    def test_record_unknown_gate(self):
        d = {}
        gs.init_gates(d, "feat/x", "tiny")
        with self.assertRaises(ValueError):
            gs.record_gate(d, "feat/x", "bogus")

    def test_record_without_cycle(self):
        with self.assertRaises(ValueError):
            gs.record_gate({}, "feat/x", "tests")

    def test_missing_completed(self):
        d = {}
        gs.init_gates(d, "feat/x", "tiny")  # tests, lint, typecheck
        gs.record_gate(d, "feat/x", "tests")
        self.assertEqual(gs.completed_gates(d["feat/x"]), ["tests"])
        self.assertEqual(set(gs.missing_gates(d["feat/x"])), {"lint", "typecheck"})

    def test_determine_gate_fix_is_contextual(self):
        d = {}
        bd = gs.init_gates(d, "feat/x", "small-medium")
        self.assertIsNone(gs.determine_gate("grumpy:fix", bd))
        bd["gates"]["grumpy-review"] = "t"
        self.assertEqual(gs.determine_gate("grumpy:fix", bd), "grumpy-fix-post-review")
        bd["gates"]["grumpy-fix-post-review"] = "t"
        bd["gates"]["grumpy-imagine"] = "t"
        self.assertEqual(gs.determine_gate("grumpy:fix", bd), "grumpy-fix-post-imagine")

    def test_save_load_roundtrip_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "sub", "gates.json")
            d = {}
            gs.init_gates(d, "feat/x", "tiny")
            gs.save_store(p, d)
            self.assertEqual(gs.load_store(p)["feat/x"]["tier"], "tiny")
            # no leftover temp files
            self.assertEqual(os.listdir(os.path.dirname(p)), ["gates.json"])


class CodeMutatingGateInvalidationTest(unittest.TestCase):
    """A code-mutating gate (gate_store.CODE_MUTATING_GATES) fixes findings
    inline as part of passing, per gate.md's own "no actionable findings, or
    findings fixed" pass criterion. tests/lint/typecheck, if already
    recorded, ran against code that gate may have just changed — so
    recording it must clear them, closing the gap where gate.md's
    reset-on-post-gate-change rule was prose-only and easy to forget."""

    def setUp(self):
        self.d = {}
        gs.init_gates(self.d, "feat/x", "small-medium")
        for g in ("tests", "lint", "typecheck"):
            gs.record_gate(self.d, "feat/x", g)

    def test_recording_simplify_clears_bash_gates(self):
        gs.record_gate(self.d, "feat/x", "simplify", authorized=True)
        gates = self.d["feat/x"]["gates"]
        self.assertNotIn("tests", gates)
        self.assertNotIn("lint", gates)
        self.assertNotIn("typecheck", gates)
        self.assertIn("simplify", gates)

    def test_recording_fix_post_review_clears_bash_gates(self):
        gs.record_gate(self.d, "feat/x", "grumpy-fix-post-review", authorized=True)
        gates = self.d["feat/x"]["gates"]
        self.assertNotIn("tests", gates)
        self.assertNotIn("lint", gates)
        self.assertNotIn("typecheck", gates)

    def test_recording_fix_post_imagine_clears_bash_gates(self):
        gs.record_gate(self.d, "feat/x", "grumpy-fix-post-imagine", authorized=True)
        gates = self.d["feat/x"]["gates"]
        self.assertNotIn("tests", gates)
        self.assertNotIn("lint", gates)
        self.assertNotIn("typecheck", gates)

    def test_recording_review_does_not_clear_bash_gates(self):
        # review/imagine only ever produce a report — never touch source.
        gs.record_gate(self.d, "feat/x", "grumpy-review", authorized=True)
        gates = self.d["feat/x"]["gates"]
        self.assertIn("tests", gates)
        self.assertIn("lint", gates)
        self.assertIn("typecheck", gates)

    def test_recording_imagine_does_not_clear_bash_gates(self):
        gs.record_gate(self.d, "feat/x", "grumpy-imagine", authorized=True)
        gates = self.d["feat/x"]["gates"]
        self.assertIn("tests", gates)
        self.assertIn("lint", gates)
        self.assertIn("typecheck", gates)

    def test_cleared_gates_reappear_as_missing(self):
        gs.record_gate(self.d, "feat/x", "simplify", authorized=True)
        self.assertIn("tests", gs.missing_gates(self.d["feat/x"]))
        self.assertIn("lint", gs.missing_gates(self.d["feat/x"]))
        self.assertIn("typecheck", gs.missing_gates(self.d["feat/x"]))

    def test_invalidation_persists_a_trace(self):
        gs.record_gate(self.d, "feat/x", "simplify", authorized=True)
        trace = self.d["feat/x"]["invalidated_by"]
        for g in ("tests", "lint", "typecheck"):
            self.assertEqual(trace[g]["gate"], "simplify")
            self.assertTrue(trace[g]["at"])

    def test_status_distinguishes_invalidated_from_never_run(self):
        gs.record_gate(self.d, "feat/x", "simplify", authorized=True)
        out = gs.format_status(self.d["feat/x"], "feat/x")
        self.assertIn("cleared by simplify", out)

    def test_re_recording_clears_the_trace(self):
        gs.record_gate(self.d, "feat/x", "simplify", authorized=True)
        gs.record_gate(self.d, "feat/x", "tests")
        self.assertNotIn("tests", self.d["feat/x"]["invalidated_by"])
        out = gs.format_status(self.d["feat/x"], "feat/x")
        # "tests" is fresh again and must not still claim to be cleared —
        # but lint/typecheck are still genuinely missing, so their own
        # "cleared by" note must survive right alongside it.
        self.assertIn("✓ tests", out)
        self.assertNotIn("tests (cleared by", out)
        self.assertIn("lint (cleared by", out)
        self.assertIn("lint", self.d["feat/x"]["invalidated_by"])

    def test_invalidation_note_only_covers_still_missing_gates(self):
        gs.record_gate(self.d, "feat/x", "simplify", authorized=True)
        gs.record_gate(self.d, "feat/x", "tests")
        note = gs.invalidation_note(self.d["feat/x"])
        self.assertIn("lint", note)
        self.assertIn("typecheck", note)
        self.assertNotIn('"tests"', note)

    def test_invalidation_note_is_none_when_nothing_stale(self):
        self.assertIsNone(gs.invalidation_note(self.d["feat/x"]))
        gs.record_gate(self.d, "feat/x", "grumpy-review", authorized=True)
        self.assertIsNone(gs.invalidation_note(self.d["feat/x"]))

    def test_attest_also_invalidates(self):
        # attest_gate calls record_gate(authorized=True) internally — the
        # invalidation must not be bypassable by going through attestation
        # instead of the hook.
        gs.attest_gate(self.d, "feat/x", "simplify", "manual re-run, cache hit")
        gates = self.d["feat/x"]["gates"]
        self.assertNotIn("tests", gates)
        self.assertNotIn("lint", gates)
        self.assertNotIn("typecheck", gates)


class RecordGateAndDiffTest(unittest.TestCase):
    """record_gate_and_diff's own return-value contract, tested directly
    rather than only indirectly through a subprocess-level hook test — a
    regression here (unsorted list, wrong names) wouldn't necessarily show
    up as a failure at that higher level."""

    def setUp(self):
        self.d = {}
        gs.init_gates(self.d, "feat/x", "small-medium")

    def test_returns_sorted_names_of_what_it_cleared(self):
        for g in ("typecheck", "tests", "lint"):  # deliberately out of order
            gs.record_gate(self.d, "feat/x", g)
        invalidated = gs.record_gate_and_diff(
            self.d, "feat/x", "simplify", authorized=True
        )
        self.assertEqual(invalidated, ["lint", "tests", "typecheck"])

    def test_nothing_to_invalidate_returns_empty_list(self):
        # The very first mutating-gate run on a fresh cycle: nothing was
        # recorded yet, so there's nothing to clear. Must not report a
        # phantom invalidation the caller would then surface as "must run
        # again" for gates that were never run in the first place.
        invalidated = gs.record_gate_and_diff(
            self.d, "feat/x", "simplify", authorized=True
        )
        self.assertEqual(invalidated, [])

    def test_non_mutating_gate_invalidates_nothing(self):
        gs.record_gate(self.d, "feat/x", "tests")
        invalidated = gs.record_gate_and_diff(
            self.d, "feat/x", "grumpy-review", authorized=True
        )
        self.assertEqual(invalidated, [])
        self.assertIn("tests", self.d["feat/x"]["gates"])


class HookOutTest(unittest.TestCase):
    """The output convention itself. Reached only through subprocesses
    otherwise, so a mistake in the payload shape or the log prefix would only
    show up as a hook that quietly stopped being read."""

    def test_deny_is_the_documented_pretooluse_shape(self):
        p = ho.deny("because")
        self.assertEqual(list(p), ["hookSpecificOutput"])  # no stray top-level keys
        self.assertEqual(
            p["hookSpecificOutput"],
            {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "because",
            },
        )

    def test_warn_is_a_systemmessage_with_no_decision(self):
        p = ho.warn("enforce", "one", "two")
        # A decision key here would turn a caveat into an auto-approval.
        self.assertEqual(list(p), ["systemMessage"])
        self.assertEqual(p["systemMessage"], "[gate] enforce: one\n[gate] enforce: two")

    def test_notify_writes_prefixed_stderr_and_returns_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = ho.notify("auto-init", "something happened")
        self.assertEqual(rc, 2)  # 2 is what makes PostToolUse stderr visible
        self.assertEqual(err.getvalue(), "[gate] auto-init: something happened\n")

    def test_notify_can_write_without_surfacing(self):
        # surface=False still writes the line but returns 0, leaving it in the
        # debug log. Untested, this silently becomes "always visible" and every
        # skill run in an ungated repo starts nagging.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = ho.notify("auto-record", "routine", surface=False)
        self.assertEqual(rc, 0)
        self.assertEqual(err.getvalue(), "[gate] auto-record: routine\n")

    def test_emit_writes_exactly_one_json_object(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ho.emit(ho.warn("enforce", "hi"))
        self.assertEqual(
            json.loads(out.getvalue())["systemMessage"], "[gate] enforce: hi"
        )


class CliTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def test_init_and_record_roundtrip(self):
        r = run_cli(["--init", "tiny"], self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(["--record", "tests"], self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = read_json(self.gp)
        self.assertIn("tests", data["feat/x"]["gates"])

    def test_reinit_reports_what_it_reset(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        run_cli(["--record", "tests"], self.repo, self.gp)
        r = run_cli(["--init", "tiny"], self.repo, self.gp)
        self.assertEqual(r.returncode, 0)
        err = r.stderr.decode()
        self.assertIn("reset 1 recorded gate", err)
        self.assertIn("tests", err)
        # and a first init on a clean branch says nothing about resetting
        fresh = make_repo(branch="feat/fresh")
        gp = os.path.join(fresh, ".claude", "data", "gates.json")
        r = run_cli(["--init", "tiny"], fresh, gp)
        self.assertNotIn("reset", r.stderr.decode())

    def test_removed_portable_flags_are_refused_by_name(self):
        # sdlc 4.29 removed them; a script still passing one learns why
        # instead of having the flag silently ignored.
        for flag in ("--profile", "--capabilities-file", "--attach-review"):
            with self.subTest(flag=flag):
                r = run_cli(["--init", "tiny", flag, "x"], self.repo, self.gp)
                self.assertEqual(r.returncode, 1)
                self.assertIn(f"{flag} was removed in sdlc 4.29", r.stderr.decode())
        self.assertFalse(os.path.exists(self.gp))

    def test_record_unknown_gate_exits_nonzero(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = run_cli(["--record", "nope"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)

    def test_record_known_gate_not_required_by_tier_via_authorized_call(self):
        # Distinct from an unrecognized gate name entirely: "simplify" is a
        # real gate, just not one `tiny` requires. Unreachable through the
        # plain unauthorized CLI (every bash gate the CLI can record without
        # authorization is required by every tier), so this drives it the
        # way an authorized caller (the auto-record hook) would — same
        # pattern as test_inline_python_cannot_record above.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        env = dict(os.environ, SDLC_GATES_PATH=self.gp, PYTHONPATH=SCRIPTS)
        r = subprocess.run(
            [
                "python3",
                "-c",
                "import gate_store as gs, os;"
                "gs.update_store(os.environ['SDLC_GATES_PATH'],"
                " lambda d: gs.record_gate(d, 'feat/x', 'simplify', authorized=True))",
            ],
            capture_output=True,
            cwd=self.repo,
            env=env,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not required", r.stderr.decode())
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))


class EnforceTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def payload(self, cmd="gh pr create --fill"):
        return {"tool_name": "Bash", "tool_input": {"command": cmd}}

    def test_no_cycle_allows(self):
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertEqual(r.returncode, 0)

    def test_incomplete_blocks(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("incomplete", r.stderr.decode())

    def test_complete_allows(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        for g in ("tests", "lint", "typecheck"):
            run_cli(["--record", g], self.repo, self.gp)
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr)
        # Silence is how a PreToolUse hook defers to the normal permission
        # flow; a payload here would be a decision we never meant to make.
        self.assertEqual(r.stdout.decode(), "")

    def test_non_pr_command_ignored(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = run_hook(ENFORCE, self.payload("ls -la"), self.repo, self.gp)
        self.assertEqual(r.returncode, 0)

    def test_blocking_message_explains_an_invalidated_gate(self):
        # Without this, "tests" missing after having already passed once
        # reads identical to "tests" that never ran — the reader has no way
        # to tell a real gap from a mutating gate's own side effect.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        run_cli(["--record", "tests"], self.repo, self.gp)
        seed_gate(self.gp, "feat/x", "simplify")
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertEqual(r.returncode, 2)
        err = r.stderr.decode()
        self.assertIn('"tests" (cleared by simplify', err)
        self.assertIn("Re-run it", err)

    def test_an_attested_gate_unblocks_exactly_like_a_hook_verified_one(self):
        # The whole point of attest_gate: enforcement reads `gates`, never
        # `attestations`, so a PR with one attested gate must sail through
        # identically to one where every gate was hook-verified.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        for g in gs.SKILL_FOR_GATE:
            if g != "simplify":
                seed_gate(self.gp, "feat/x", g)
        r = run_cli(
            [
                "--attest",
                "simplify",
                "--reason",
                "Skill tool returned cached instructions",
            ],
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        # Recorded AFTER the attest, not before: `simplify` is code-mutating
        # (gate_store.CODE_MUTATING_GATES) and clears these on record, so
        # seeding them first would just have this test re-discover that
        # invalidation instead of exercising what it's actually testing.
        for g in gs.BASH_GATES:
            run_cli(["--record", g], self.repo, self.gp)
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode(), "")

    def test_head_flag_forms_that_are_not_store_keys(self):
        # gh accepts `--head owner:branch` for a fork and a full ref. Neither
        # is how the store is keyed, so left raw they miss the cycle and read
        # as "no cycle -> allow" — a one-flag bypass of the entire gate.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        for head in (
            "someuser:feat/x",
            "refs/heads/feat/x",
            "someuser:refs/heads/feat/x",
        ):
            r = run_hook(
                ENFORCE, self.payload(f"gh pr create --head {head}"), self.repo, self.gp
            )
            self.assertEqual(r.returncode, 2, f"{head} bypassed the gate")

    def test_clustered_short_head_flag_does_not_bypass(self):
        # gh is built on pflag, which accepts `-Hbranch` exactly as it accepts
        # `-H branch`. A reader that only knows the spaced forms sees no flag
        # and falls back to the CWD's branch — so this only proves anything
        # when the two differ: the cycle is on `gated/x` while the checkout
        # sits on ungated `feat/x`. Read wrongly, that's "no cycle -> allow",
        # and the gate is bypassed by one missing space.
        git(self.repo, "branch", "gated/x")
        run_cli(["--init", "tiny", "--branch", "gated/x"], self.repo, self.gp)
        for cmd in ("gh pr create -Hgated/x", "gh pr create -H gated/x"):
            r = run_hook(ENFORCE, self.payload(cmd), self.repo, self.gp)
            self.assertEqual(r.returncode, 2, f"{cmd} bypassed the gate")

    def test_pr_title_starting_with_dash_H_is_not_a_branch(self):
        # The clustered `-Hbranch` form only works if the scan can tell a flag
        # from a value. Read naively, `--title "-Hotfix: crash"` becomes the
        # head branch, its unknown name looks like "no cycle -> allow", and a
        # plausible PR title silently disables the gate.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        for cmd in (
            'gh pr create --title "-Hotfix: crash on boot" -b x',
            'gh pr create -t "-Hmm" -b x',
            'gh pr create -b "-Hbody" --fill',
        ):
            r = run_hook(ENFORCE, self.payload(cmd), self.repo, self.gp)
            self.assertEqual(r.returncode, 2, f"{cmd} bypassed the gate")

    def test_denial_names_the_tier_escape(self):
        # auto-init stamps small-medium on a branch's first commit, so a
        # docs-only change inherits eight gates nobody chose. If the denial
        # doesn't name the way out, the gate is a wall.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertIn("--init", r.stderr.decode())

    def test_head_flag_branch(self):
        # cycle on feat/x is incomplete; --head feat/x must resolve and block
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = run_hook(
            ENFORCE, self.payload("gh pr create --head feat/x"), self.repo, self.gp
        )
        self.assertEqual(r.returncode, 2)

    def _seed_main_with_gitignore(self, ignored_name):
        # Branch `main` from the init commit and add a .gitignore that
        # ignores `ignored_name`. Feat/x is rebased/merged so the same
        # .gitignore applies there too — so a file added on feat/x with
        # that name is genuinely ignored across the diff.
        git(self.repo, "branch", "main")
        git(self.repo, "checkout", "-q", "main")
        with open(os.path.join(self.repo, ".gitignore"), "w") as f:
            f.write(ignored_name + "\n")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "ignore")
        git(self.repo, "checkout", "-q", "feat/x")
        git(self.repo, "merge", "-q", "--no-edit", "main")

    def _commit_file(self, path, force=False):
        with open(os.path.join(self.repo, path), "w") as f:
            f.write("x\n")
        add = ["-f", path] if force else [path]
        git(self.repo, "add", *add)
        git(self.repo, "commit", "-q", "-m", "add " + path)

    def test_gitignored_only_diff_still_blocks(self):
        # Regression guard for a removed escape. Enforce used to ALLOW here —
        # a branch whose entire diff-vs-base is gitignored — and announce the
        # waiver on exit-0 stderr, which nothing reads. PreToolUse has no way
        # to make an allow visible to the agent (see the hook's docstring), so
        # the waiver is gone: an incomplete cycle blocks regardless of what the
        # diff contains. If this ever allows again, the plugin's one job is
        # being opted out of silently.
        self._seed_main_with_gitignore("scratch.txt")
        self._commit_file("scratch.txt", force=True)  # only diff on feat/x
        run_cli(["--init", "tiny"], self.repo, self.gp)  # incomplete cycle
        r = run_hook(
            ENFORCE,
            self.payload(f"cd {self.repo} && gh pr create --fill --base main"),
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 2, r.stdout.decode())
        self.assertIn("incomplete", r.stderr.decode())

    def enforce_cmd(self, cmd):
        return run_hook(ENFORCE, self.payload(cmd), self.repo, self.gp)

    def test_second_pr_create_is_also_checked(self):
        # One command can open two PRs. Judging only the first lets a gated
        # branch ride through behind a clean one.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        git(self.repo, "branch", "done/branch")
        for g in ("tests", "lint", "typecheck"):
            run_cli(["--record", g, "--branch", "done/branch"], self.repo, self.gp)
        r = self.enforce_cmd(
            "gh pr create --head done/branch && gh pr create --head feat/x"
        )
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("feat/x", r.stderr.decode())

    def test_denial_uses_the_documented_pretooluse_payload(self):
        # The old form was `{"decision": "deny"}` on stderr, which the docs
        # don't define — it worked only because exit 2 blocks on its own, and
        # the agent read a raw JSON blob instead of the reason. Deny now goes
        # out as the documented stdout payload, with exit 2 kept underneath so
        # the gate still fails closed if the payload is ever rejected.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = self.enforce_cmd("gh pr create --fill")
        self.assertEqual(r.returncode, 2)
        hso = stdout_json(self, r)["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("incomplete", hso["permissionDecisionReason"])
        self.assertIn("/sdlc:gate", hso["permissionDecisionReason"])

    def test_repeated_caveat_is_reported_once(self):
        # Two PR creates behind the same unresolvable `cd` produce the same
        # caveat twice. Without the dedup in check_gates the user gets the
        # identical sentence printed back to back, which reads like two
        # separate problems.
        r = self.enforce_cmd(
            "cd /nope/not/a/dir && gh pr create --fill && gh pr create --fill"
        )
        self.assertEqual(r.returncode, 0)
        msg = stdout_json(self, r)["systemMessage"]
        self.assertEqual(msg.count("different repo"), 1, msg)

    def test_unresolvable_workdir_caveat_rides_the_denial(self):
        # `cd` to a directory that doesn't resolve: gates get checked against
        # this process's cwd, so the verdict may be about a different repo.
        # When the verdict is a denial, the caveat travels inside the reason —
        # the agent is about to act on that verdict and needs to know.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = self.enforce_cmd("cd /nope/not/a/dir && gh pr create --fill")
        self.assertEqual(r.returncode, 2)
        reason = stdout_json(self, r)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("different repo", reason)
        self.assertIn("incomplete", reason)

    def test_unresolvable_workdir_caveat_surfaces_on_an_allow(self):
        # Same caveat, but nothing to deny (no cycle). There is no
        # agent-visible channel for an allow, so it goes to the user via
        # systemMessage rather than to exit-0 stderr, where it was invisible
        # to everyone.
        r = self.enforce_cmd("cd /nope/not/a/dir && gh pr create --fill")
        self.assertEqual(r.returncode, 0)
        payload = stdout_json(self, r)
        self.assertNotIn("hookSpecificOutput", payload)  # still no decision
        self.assertIn("different repo", payload["systemMessage"])

    def test_unparseable_stdin_surfaces_to_the_user(self):
        # A systematically broken hook allows everything. That has to be
        # visible somewhere the user actually looks.
        r = subprocess.run(
            ["python3", ENFORCE],
            input=b"{not json",
            capture_output=True,
            cwd=self.repo,
            env=dict(os.environ, SDLC_GATES_PATH=self.gp),
        )
        self.assertEqual(r.returncode, 0)
        self.assertIn("not enforcing", stdout_json(self, r)["systemMessage"])

    def test_unexpected_error_allows_but_says_so(self):
        # The fail-open branch: a bug in the enforcer must not wedge every Bash
        # call, so it allows — which makes it the single most dangerous silent
        # path in the plugin. It has to make a sound.
        driver = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('e', {ENFORCE!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "def boom(*a, **k):\n"
            "    raise RuntimeError('enforcer bug')\n"
            "m.check_gates = boom\n"
            "sys.exit(m.main())\n"
        )
        r = subprocess.run(
            ["python3", "-c", driver],
            input=json.dumps(self.payload()).encode(),
            capture_output=True,
            cwd=self.repo,
            env=dict(os.environ, SDLC_GATES_PATH=self.gp, PYTHONPATH=SCRIPTS),
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        msg = stdout_json(self, r)["systemMessage"]
        self.assertIn("NOT enforcing", msg)
        self.assertIn("enforcer bug", msg)

    def test_crew_actor_emits_structured_sdlc_state(self):
        # When SDLC_ACTOR=crew, denial payload includes the structured state
        # so headless dispatchers can parse missing gates instead of prose.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        env = dict(os.environ, SDLC_GATES_PATH=self.gp, SDLC_ACTOR="crew")
        r = subprocess.run(
            ["python3", ENFORCE],
            input=json.dumps(self.payload()).encode(),
            capture_output=True,
            cwd=self.repo,
            env=env,
        )
        self.assertEqual(r.returncode, 2)
        # Parse the LAST non-empty line, which is the documented contract:
        # gate_store may have written a prose warning to this same stream
        # first, and json.load() over all of stderr would die on its first
        # character. If this stops holding, headless dispatchers break exactly
        # when the repo layout is unusual — i.e. when they need it most.
        payload = json.loads(r.stderr.decode().strip().splitlines()[-1])
        self.assertEqual(payload["decision"], "deny")
        self.assertIn("sdlc_state", payload)
        # The structured state rides stderr, not the stdout payload: unknown
        # keys there fail schema validation and take the denial down with them.
        # So crew mode must still emit a clean, documented deny on stdout.
        hso = stdout_json(self, r)["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertNotIn("sdlc_state", r.stdout.decode())
        state = payload["sdlc_state"]
        self.assertEqual(state["branch"], "feat/x")
        self.assertEqual(state["tier"], "small-medium")
        self.assertIsInstance(state["missing"], list)
        self.assertIn("simplify", state["missing"])

    def test_interactive_actor_gets_prose_on_stderr(self):
        # Default (non-crew) actor gets prose, not a JSON blob: exit 2 puts
        # stderr in front of the agent verbatim, so it should read as the
        # reason. The structured state stays a crew opt-in.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        r = run_hook(ENFORCE, self.payload(), self.repo, self.gp)
        self.assertEqual(r.returncode, 2)
        err = r.stderr.decode()
        self.assertIn("incomplete", err)
        self.assertNotIn("sdlc_state", err)
        with self.assertRaises(ValueError):
            json.loads(err)


class BlockDirectTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def hook(self, cmd):
        return run_hook(
            BLOCK,
            {"tool_name": "Bash", "tool_input": {"command": cmd}},
            self.repo,
            self.gp,
        )

    def test_blocks_skill_gated_with_the_documented_payload(self):
        # The plugin's two blocking hooks must ship ONE deny contract. If this
        # drifts from EnforceTest's equivalent, the next change to the payload
        # shape only gets made in one of them.
        r = self.hook("python3 record-gate.py --record grumpy-review")
        self.assertEqual(r.returncode, 2)
        hso = stdout_json(self, r)["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("/grumpy:review", hso["permissionDecisionReason"])
        # ...and stderr is that same prose, not a JSON blob for the agent to
        # read. assertRaises alone would also pass on empty stderr, so assert
        # the prose is actually there.
        self.assertIn("/grumpy:review", r.stderr.decode())
        with self.assertRaises(ValueError):
            json.loads(r.stderr.decode())

    def test_allows_bash_gates(self):
        for g in ("tests", "lint", "typecheck"):
            r = self.hook(f"python3 record-gate.py --record {g}")
            self.assertEqual(r.returncode, 0, g)
            self.assertEqual(r.stdout.decode(), "", g)  # no decision on an allow

    def test_ignores_unrelated(self):
        self.assertEqual(self.hook("echo hi").returncode, 0)


class AutoRecordTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")
        run_cli(["--init", "small-medium"], self.repo, self.gp)

    def skill(self, name):
        return run_hook(
            AUTO,
            {"tool_name": "Skill", "tool_input": {"skill": name}},
            self.repo,
            self.gp,
        )

    def test_records_grumpy_review(self):
        r = self.skill("grumpy:review")
        self.assertEqual(r.returncode, 0)
        data = read_json(self.gp)
        self.assertIn("grumpy-review", data["feat/x"]["gates"])
        # A stamp on the LOCAL branch names no branch — saying "on feat/x"
        # while standing on feat/x is noise.
        self.assertNotIn(" on ", r.stderr.decode())

    def test_untracked_skill_noop(self):
        before = read_text(self.gp)
        self.skill("some:thing")
        self.assertEqual(read_text(self.gp), before)


class StoreEdgeTest(unittest.TestCase):
    def test_reinit_resets_gates_and_tier(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.record_gate(d, "feat/x", "tests")
        gs.init_gates(d, "feat/x", "tiny")  # re-init
        self.assertEqual(d["feat/x"]["tier"], "tiny")
        self.assertEqual(d["feat/x"]["gates"], {})  # timestamps wiped

    def test_tier_reason_is_stored_when_given(self):
        d = {}
        bd = gs.init_gates(
            d, "feat/x", "tiny", tier_reason="docs-only diff auto-detected"
        )
        self.assertEqual(bd["tier_reason"], "docs-only diff auto-detected")

    def test_tier_reason_is_omitted_when_not_given(self):
        # Manual --init (no reason passed) must not add the key at all —
        # absence is how a reader tells "manually chosen" from "auto-detected",
        # and it keeps every pre-existing store byte-identical to before this
        # field existed.
        d = {}
        bd = gs.init_gates(d, "feat/x", "small-medium")
        self.assertNotIn("tier_reason", bd)

    def test_reinit_replaces_the_previous_tier_reason(self):
        d = {}
        gs.init_gates(d, "feat/x", "tiny", tier_reason="docs-only diff auto-detected")
        bd = gs.init_gates(d, "feat/x", "small-medium")  # manual re-init, no reason
        self.assertNotIn("tier_reason", bd)

    def test_branch_isolation(self):
        d = {}
        gs.init_gates(d, "feat/a", "tiny")
        gs.init_gates(d, "feat/b", "tiny")
        gs.record_gate(d, "feat/a", "tests")
        self.assertIn("tests", d["feat/a"]["gates"])
        self.assertEqual(d["feat/b"]["gates"], {})  # unaffected

    def test_format_status_shows_tier_reason_when_present(self):
        d = {}
        bd = gs.init_gates(
            d, "feat/x", "tiny", tier_reason="docs-only diff auto-detected"
        )
        self.assertIn("docs-only diff auto-detected", gs.format_status(bd, "feat/x"))

    def test_format_status_omits_reason_line_when_absent(self):
        d = {}
        bd = gs.init_gates(d, "feat/x", "small-medium")
        self.assertNotIn("reason", gs.format_status(bd, "feat/x").lower())

    def test_determine_gate_none_when_nothing_or_all_done(self):
        d = {}
        bd = gs.init_gates(d, "feat/x", "small-medium")
        self.assertIsNone(gs.determine_gate("grumpy:fix", bd))  # nothing recorded
        bd["gates"]["grumpy-review"] = "t"
        bd["gates"]["grumpy-fix-post-review"] = "t"
        bd["gates"]["grumpy-imagine"] = "t"
        bd["gates"]["grumpy-fix-post-imagine"] = "t"
        self.assertIsNone(gs.determine_gate("grumpy:fix", bd))  # all done

    def test_determine_gate_fix_prefers_post_imagine_when_both_pending(self):
        d = {}
        bd = gs.init_gates(d, "feat/x", "small-medium")
        bd["gates"]["grumpy-review"] = "t"
        bd["gates"]["grumpy-imagine"] = "t"  # both fixes pending
        self.assertEqual(gs.determine_gate("grumpy:fix", bd), "grumpy-fix-post-imagine")

    def test_load_corrupt_raises_missing_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "gates.json")
            self.assertEqual(gs.load_store(p), {})  # missing -> {}
            with open(p, "w") as f:
                f.write("{not json")
            with self.assertRaises(gs.StoreCorruptError):
                gs.load_store(p)

    def test_update_store_does_not_overwrite_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "gates.json")
            with open(p, "w") as f:
                f.write("garbage{")
            with self.assertRaises(gs.StoreCorruptError):
                gs.update_store(p, lambda d: gs.init_gates(d, "feat/x", "tiny"))
            self.assertEqual(read_text(p), "garbage{")  # untouched

    def test_bare_relative_path_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                gs.save_store("gates.json", {"feat/x": {"tier": "tiny", "gates": {}}})
                self.assertTrue(os.path.exists(os.path.join(tmp, "gates.json")))
            finally:
                os.chdir(cwd)


class ConcurrencyTest(unittest.TestCase):
    def test_concurrent_records_do_not_lose_updates(self):
        repo = make_repo()
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        run_cli(["--init", "small-medium"], repo, gp)
        gates = ["tests", "lint", "typecheck"]
        env = dict(os.environ, SDLC_GATES_PATH=gp)
        procs = [
            subprocess.Popen(
                ["python3", RECORD, "--record", g],
                cwd=repo,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for g in gates
        ]
        for p in procs:
            p.wait()
        recorded = read_json(gp)["feat/x"]["gates"]
        for g in gates:
            self.assertIn(g, recorded, f"{g} lost under concurrency")


class EnforceEdgeTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def enforce(self, cmd):
        return run_hook(
            ENFORCE,
            {"tool_name": "Bash", "tool_input": {"command": cmd}},
            self.repo,
            self.gp,
        )

    def test_corrupt_store_fails_closed(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        with open(self.gp, "w") as f:
            f.write("{ broken")
        r = self.enforce("gh pr create --fill")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unreadable", r.stderr.decode())

    def test_echo_of_command_not_blocked(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        # incomplete cycle, but this is a string literal, not the command
        r = self.enforce('echo "gh pr create"')
        self.assertEqual(r.returncode, 0)

    def test_head_equals_and_short_flag(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        for cmd in ("gh pr create --head=feat/x", "gh pr create -H feat/x"):
            r = self.enforce(cmd)
            self.assertEqual(r.returncode, 2, cmd)

    def test_wrapped_pr_create_still_blocked(self):
        # BYPASS regression: wrapping the command in an interpreter hid it from
        # the old raw-string regex, so the gate could be skipped by typing
        # `bash -c "gh pr create"`. Detection is argv-based now.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        for cmd in (
            'bash -c "gh pr create --fill"',
            'bash -lc "gh pr create --fill"',  # clustered short flags
            "sh -c 'gh pr create'",
            'eval "gh pr create"',
            "(gh pr create --fill)",
            "true\ngh pr create --fill",
            "git status # check\ngh pr create --fill",  # comment before newline
            "timeout 60 gh pr create --fill",
        ):
            r = self.enforce(cmd)
            # "incomplete" and not just exit 2: a denial for the wrong reason
            # (undetectable branch) would otherwise look like a pass.
            self.assertEqual(r.returncode, 2, cmd)
            self.assertIn("incomplete", r.stderr.decode(), cmd)

    def test_head_flag_read_from_the_pr_create_segment_only(self):
        # A --head belonging to a neighboring command must not decide which
        # branch is gated. feat/x is incomplete → still blocked.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = self.enforce("gh pr list --head feat/other && gh pr create --fill")
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("incomplete", r.stderr.decode())

    def test_pr_body_heredoc_mentioning_command_not_confused(self):
        # A heredoc body is data. The body line starts AT COLUMN 0 with the
        # command on purpose: indented or mid-sentence it would be rejected on
        # argv[0] anyway, and the test would pass with heredoc handling deleted.
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = self.enforce(
            "gh pr create --body-file - <<'EOF'\ngit commit -m 'do this'\nEOF"
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("incomplete", r.stderr.decode())

    def test_small_medium_post_imagine_missing_blocks(self):
        # the #1069 case: everything but the final grumpy fix. `tests` is
        # recorded LAST, not first: `simplify`/`grumpy-fix-post-review` are
        # code-mutating (gate_store.CODE_MUTATING_GATES) and clear it on
        # record, same reasoning gate.md already gives for running
        # lint/typecheck last — recording it before them would just have
        # this fixture rediscover that invalidation instead of exercising
        # what the test is actually about.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        for g in (
            "simplify",
            "grumpy-review",
            "grumpy-fix-post-review",
            "grumpy-imagine",
            "tests",
            "lint",
            "typecheck",
        ):
            if g in gs.SKILL_FOR_GATE:
                seed_gate(self.gp, "feat/x", g)
            else:
                run_cli(["--record", g], self.repo, self.gp)
        # the fixture must really be one gate short, not seven
        self.assertEqual(
            gs.missing_gates(read_json(self.gp)["feat/x"]), ["grumpy-fix-post-imagine"]
        )
        r = self.enforce("gh pr create --fill")
        self.assertEqual(r.returncode, 2)
        self.assertIn("grumpy-fix-post-imagine", r.stderr.decode())


class CliStatusTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def test_status_and_oneline(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        run_cli(["--record", "tests"], self.repo, self.gp)
        st = run_cli(["--status"], self.repo, self.gp)
        self.assertEqual(st.returncode, 0)
        out = st.stdout.decode()
        self.assertIn("✓ tests", out)
        self.assertIn("✗ lint", out)
        one = run_cli(["--oneline"], self.repo, self.gp)
        self.assertIn("SDLC tiny:", one.stdout.decode())

    def test_init_refuses_main_via_cli(self):
        repo = make_repo(branch="main")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        r = run_cli(["--init", "tiny"], repo, gp)
        self.assertEqual(r.returncode, 1)


class BlockDirectEdgeTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def hook(self, cmd):
        return run_hook(
            BLOCK,
            {"tool_name": "Bash", "tool_input": {"command": cmd}},
            self.repo,
            self.gp,
        )

    def test_blocks_equals_syntax(self):
        r = self.hook("python3 record-gate.py --record=grumpy-imagine")
        self.assertEqual(r.returncode, 2)

    def test_blocks_every_skill_gated_gate(self):
        for g in (
            "simplify",
            "grumpy-review",
            "grumpy-fix-post-review",
            "grumpy-imagine",
            "grumpy-fix-post-imagine",
        ):
            r = self.hook(f"python3 record-gate.py --record {g}")
            self.assertEqual(r.returncode, 2, g)

    def test_allows_init_and_status(self):
        for cmd in (
            "python3 record-gate.py --init tiny",
            "python3 record-gate.py --status",
            # the post-skill verification step gate.md prescribes
            'python3 record-gate.py --oneline --branch "$BRANCH"',
        ):
            self.assertEqual(self.hook(cmd).returncode, 0, cmd)

    def test_echo_of_record_command_not_blocked(self):
        # string literal, not a real invocation — must not be denied
        r = self.hook('echo "run record-gate.py --record simplify"')
        self.assertEqual(r.returncode, 0)

    def test_blocks_real_invocation_at_command_boundary(self):
        r = self.hook("cd /tmp && python3 record-gate.py --record grumpy-review")
        self.assertEqual(r.returncode, 2)

    def test_blocks_wrapped_invocation(self):
        # BYPASS regression: same wrapping trick as the enforce hook's.
        for cmd in (
            'bash -c "python3 record-gate.py --record grumpy-review"',
            "eval 'record-gate.py --record simplify'",
            "python3 /abs/path/record-gate.py --record grumpy-imagine",
        ):
            self.assertEqual(self.hook(cmd).returncode, 2, cmd)

    def test_blocks_skill_gate_chained_behind_an_allowed_one(self):
        # Only the first --record used to be inspected, so a skill-gated stamp
        # could ride along behind a manually-recordable one.
        r = self.hook(
            "record-gate.py --record lint && record-gate.py --record simplify"
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("simplify", r.stderr.decode())

    def test_blocks_recorder_under_every_name(self):
        # The name match must not narrow what the old pattern caught: a future
        # .sh/.mjs shim would silently lose enforcement.
        for name in (
            "record-gate.py",
            "record-gate.ts",
            "record-gate",
            "record-gate.sh",
        ):
            r = self.hook(f"{name} --record simplify")
            self.assertEqual(r.returncode, 2, name)

    def test_malformed_payload_does_not_crash(self):
        # A non-str command used to raise TypeError out of main() — exit 1 with
        # a traceback in the user's face on every Bash call. Hooks degrade to
        # "not blocking" with a breadcrumb; they never crash.
        for payload in (
            {"tool_name": "Bash", "tool_input": {"command": 123}},
            {"tool_name": "Bash", "tool_input": None},
            {"tool_name": "Bash"},
        ):
            r = run_hook(BLOCK, payload, self.repo, self.gp)
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            self.assertNotIn("Traceback", r.stderr.decode())

    def test_prefilter_does_not_change_the_verdict(self):
        # The `"record-gate" not in command` short-circuit must only skip work.
        # A recorder invocation always contains the stem, so anything it skips
        # is genuinely not a recorder call.
        for cmd in ("gate-record.py --record simplify", "echo --record simplify"):
            self.assertEqual(self.hook(cmd).returncode, 0, cmd)

    def test_heredoc_body_mentioning_record_not_blocked(self):
        # Writing a doc/PR body that quotes the command is not running it. The
        # body line starts at column 0 with the command, so this fails if
        # heredoc stripping is removed rather than passing on argv[0] alone.
        r = self.hook(
            "gh pr create --body-file - <<'EOF'\nrecord-gate.py --record simplify\nEOF"
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())


class AutoRecordEdgeTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def skill(self, name):
        return run_hook(
            AUTO,
            {"tool_name": "Skill", "tool_input": {"skill": name}},
            self.repo,
            self.gp,
        )

    def test_no_cycle_does_not_create_store(self):
        # gate-tracked skill, but no cycle initialized -> must not write a file
        self.skill("grumpy:review")
        self.assertFalse(os.path.exists(self.gp))

    def test_grumpy_fix_records_post_review(self):
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        self.skill("grumpy:review")
        self.skill("grumpy:fix")
        gates = read_json(self.gp)["feat/x"]["gates"]
        self.assertIn("grumpy-fix-post-review", gates)

    def test_fix_invalidates_already_recorded_bash_gates_and_says_so(self):
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        for g in ("tests", "lint", "typecheck"):
            run_cli(["--record", g], self.repo, self.gp)
        self.skill("grumpy:review")
        r = self.skill("grumpy:fix")
        gates = read_json(self.gp)["feat/x"]["gates"]
        self.assertNotIn("tests", gates)
        self.assertNotIn("lint", gates)
        self.assertNotIn("typecheck", gates)
        # Invalidation is surprising enough to surface even without a
        # cross-worktree write, unlike an ordinary same-branch record.
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("must run again", r.stderr.decode())

    def test_fix_says_nothing_extra_when_nothing_was_recorded_to_clear(self):
        # The first mutating gate on a fresh cycle: tests/lint/typecheck
        # were never recorded, so there's nothing to invalidate — the
        # ordinary same-branch record path (quiet, exit 0) applies, not the
        # "must run again" surfacing.
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        self.skill("grumpy:review")
        r = self.skill("grumpy:fix")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertNotIn("must run again", r.stderr.decode())

    def test_idempotent_second_fire_noop(self):
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        self.skill("grumpy:review")
        first = read_json(self.gp)["feat/x"]["gates"]["grumpy-review"]
        self.skill("grumpy:review")  # second fire
        second = read_json(self.gp)["feat/x"]["gates"]["grumpy-review"]
        self.assertEqual(first, second)  # not rewritten


class RenamedSkillRedirectTest(unittest.TestCase):
    """ "simplify" is a real, unrelated Claude-Code-bundled skill that used
    to double as gate 2's recorder before 4.10.4. A stale invocation of it
    must not silently join the ordinary untracked-skill quiet path."""

    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def skill(self, name):
        return run_hook(
            AUTO,
            {"tool_name": "Skill", "tool_input": {"skill": name}},
            self.repo,
            self.gp,
        )

    def test_old_name_surfaces_a_redirect_instead_of_recording(self):
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        r = self.skill("simplify")
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("grumpy:simplify", r.stderr.decode())
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))

    def test_old_name_surfaces_even_with_no_cycle(self):
        # Distinct from test_no_cycle_does_not_create_store above: a renamed
        # skill's redirect is a "you're doing this wrong" signal independent
        # of whether a cycle exists to record into, so it still surfaces —
        # and still must not create a store file, same as any other no-op.
        r = self.skill("simplify")
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertFalse(os.path.exists(self.gp))

    def test_new_name_records_normally(self):
        run_cli(["--init", "small-medium"], self.repo, self.gp)
        self.skill("grumpy:simplify")
        self.assertIn("simplify", read_json(self.gp)["feat/x"]["gates"])


class ToolWorkdirTest(unittest.TestCase):
    """Codex runs a shell call in its own directory instead of a `cd` in the
    command, and starts the hook in the main checkout. The first live Codex
    run committed in a /sdlc:plan worktree that way, and the hooks, judging
    from their own cwd (on main), stamped nothing. The hooks now judge the
    directory the payload names: tool_input's `workdir`/`cwd`, else the
    top-level `cwd`, which is where Codex 0.175.0 sends it."""

    def setUp(self):
        self.repo = make_repo("main")
        self.wt = os.path.join(tempfile.mkdtemp(), "wt")
        git(self.repo, "worktree", "add", "-q", "-b", "feat/wt", self.wt)
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "work")
        self.gp = os.path.join(tempfile.mkdtemp(), "gates.json")

    def commit_payload(self, **tool_input):
        tool_input["command"] = "git add a.py\ngit commit -m 'feat: x'"
        return {"tool_name": "Bash", "tool_input": tool_input, "cwd": self.repo}

    def armed(self):
        return os.path.exists(self.gp) and "feat/wt" in read_json(self.gp)

    def test_auto_init_arms_the_worktree_named_by_workdir(self):
        r = run_hook(
            AUTO_INIT, self.commit_payload(workdir=self.wt), self.repo, self.gp
        )
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertTrue(self.armed())

    def test_auto_init_reads_a_file_uri_cwd(self):
        payload = self.commit_payload(cwd="file://" + self.wt)
        run_hook(AUTO_INIT, payload, self.repo, self.gp)
        self.assertTrue(self.armed())

    def test_relative_workdir_resolves_from_the_session_cwd(self):
        rel = os.path.relpath(self.wt, self.repo)
        run_hook(AUTO_INIT, self.commit_payload(workdir=rel), self.repo, self.gp)
        self.assertTrue(self.armed())

    def test_codex_exec_command_shape_arms_the_worktree(self):
        # Codex's internal name and argument for its shell (`exec_command`,
        # `cmd`), with the command as an argv list: each a shape the 4.33.0
        # hook skipped silently, live on Codex 0.174 (2026-12-09).
        for tool_name, key, cmd in (
            ("exec_command", "cmd", "git commit -m 'feat: x'"),
            ("Bash", "cmd", "git commit -m 'feat: x'"),
            ("Bash", "command", ["/bin/zsh", "-lc", "git commit -m 'feat: x'"]),
            ("shell", "command", ["git", "commit", "-m", "feat: x"]),
        ):
            if os.path.exists(self.gp):
                os.remove(self.gp)
            payload = {
                "tool_name": tool_name,
                "tool_input": {key: cmd, "workdir": self.wt},
                "cwd": self.repo,
            }
            r = run_hook(AUTO_INIT, payload, self.repo, self.gp)
            self.assertTrue(self.armed(), (tool_name, key, cmd, r.stderr.decode()))

    def test_a_dump_path_records_each_payload_and_changes_nothing(self):
        dump = os.path.join(tempfile.mkdtemp(), "payloads.jsonl")
        payload = self.commit_payload(workdir=self.wt)
        env = dict(os.environ, SDLC_GATES_PATH=self.gp, SHARPEN_HOOK_DUMP=dump)
        for script in (AUTO_INIT, ENFORCE):
            subprocess.run(
                ["python3", script],
                input=json.dumps(payload).encode(),
                capture_output=True,
                cwd=self.repo,
                env=env,
            )
        self.assertTrue(self.armed())
        # it holds command output: owner-only, whatever the umask
        self.assertEqual(os.stat(dump).st_mode & 0o777, 0o600)
        with open(dump) as f:
            lines = [json.loads(ln) for ln in f]
        self.assertEqual(
            [ln["hook"] for ln in lines],
            [
                os.path.basename(AUTO_INIT),
                os.path.basename(ENFORCE),
            ],
        )
        self.assertEqual(json.loads(lines[0]["payload"]), payload)

    def test_a_dump_path_that_cannot_be_written_changes_nothing(self):
        dump = os.path.join(tempfile.mkdtemp(), "no", "such", "dir", "p.jsonl")
        env = dict(os.environ, SDLC_GATES_PATH=self.gp, SHARPEN_HOOK_DUMP=dump)
        r = subprocess.run(
            ["python3", AUTO_INIT],
            input=json.dumps(self.commit_payload(workdir=self.wt)).encode(),
            capture_output=True,
            cwd=self.repo,
            env=env,
        )
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertTrue(self.armed())

    def test_a_relative_dump_path_writes_nothing_into_the_repo(self):
        env = dict(
            os.environ, SDLC_GATES_PATH=self.gp, SHARPEN_HOOK_DUMP="payloads.jsonl"
        )
        subprocess.run(
            ["python3", AUTO_INIT],
            input=json.dumps(self.commit_payload(workdir=self.wt)).encode(),
            capture_output=True,
            cwd=self.repo,
            env=env,
        )
        self.assertTrue(self.armed())
        self.assertFalse(os.path.exists(os.path.join(self.repo, "payloads.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(self.wt, "payloads.jsonl")))

    def codex_payload(self, cwd):
        # Codex 0.175.0's real PostToolUse shape (recorded 2026-12-10): no
        # directory in tool_input, the shell's directory as top-level cwd,
        # and the hook process started in the main checkout.
        return {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {
                "command": "git diff --check && git add a.py && "
                "git commit -m 'feat(textstats): add word count'"
            },
            "tool_response": "[feat/wt 1a2b3c4] feat\n",
            "cwd": cwd,
        }

    def test_auto_init_arms_the_worktree_named_by_top_level_cwd(self):
        r = run_hook(AUTO_INIT, self.codex_payload(self.wt), self.repo, self.gp)
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertTrue(self.armed())

    def test_enforce_judges_the_worktree_named_by_top_level_cwd(self):
        run_cli(["--init", "small-medium"], self.wt, self.gp)
        payload = self.codex_payload(self.wt)
        payload["hook_event_name"] = "PreToolUse"
        payload["tool_input"] = {"command": "gh pr create --title t --body b"}
        r = run_hook(ENFORCE, payload, self.repo, self.gp)
        self.assertEqual(r.returncode, 2, r.stderr.decode())

    def test_a_missing_top_level_cwd_arms_nothing_and_says_so(self):
        gone = os.path.join(self.wt, "gone")
        r = run_hook(AUTO_INIT, self.codex_payload(gone), self.repo, self.gp)
        self.assertFalse(self.armed())
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn(gone, r.stderr.decode())

    def test_without_workdir_the_main_checkout_is_judged(self):
        run_hook(AUTO_INIT, self.commit_payload(), self.repo, self.gp)
        self.assertFalse(self.armed())

    def test_a_missing_workdir_arms_nothing_and_says_so(self):
        # The commit ran somewhere this process cannot enter, so its own cwd
        # (the main checkout, on main) is not where the commit landed. Judging
        # it would exit 0 with no output: the pre-4.33 Codex miss, silent.
        gone = os.path.join(self.wt, "gone")
        r = run_hook(AUTO_INIT, self.commit_payload(workdir=gone), self.repo, self.gp)
        self.assertFalse(self.armed())
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        err = r.stderr.decode()
        self.assertIn("could not be entered", err)
        self.assertIn(gone, err)
        self.assertIn("no gate cycle was stamped", err)

    def test_enforce_notes_a_workdir_it_could_not_enter(self):
        # Allowed (the main checkout has no cycle), but the caveat travels
        # with the verdict, as it does for a `cd` the command text names and
        # the hook cannot resolve.
        gone = os.path.join(self.wt, "gone")
        payload = {
            "tool_name": "Bash",
            "tool_input": {
                "command": "gh pr create --title t --body b",
                "workdir": gone,
            },
            "cwd": self.repo,
        }
        r = run_hook(ENFORCE, payload, self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        out = json.loads(r.stdout.decode())
        self.assertIn("could not be entered", out["systemMessage"])
        self.assertIn(gone, out["systemMessage"])
        self.assertIn(self.repo, out["systemMessage"])

    def test_enforce_judges_the_worktree_named_by_workdir(self):
        run_cli(["--init", "small-medium"], self.wt, self.gp)
        payload = {
            "tool_name": "Bash",
            "tool_input": {
                "command": "gh pr create --title t --body b",
                "workdir": self.wt,
            },
            "cwd": self.repo,
        }
        r = run_hook(ENFORCE, payload, self.repo, self.gp)
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("feat/wt", r.stderr.decode())

    def test_the_deny_hooks_read_codex_shell_shapes_too(self):
        # Without normalize_shell_payload in each hook, a `cmd` or argv
        # payload under a Codex tool name walked past both denials.
        run_cli(["--init", "small-medium"], self.wt, self.gp)
        for script, cmd in (
            (ENFORCE, "gh pr create --title t --body b"),
            (BLOCK, ["/bin/zsh", "-lc", "record-gate.py --record simplify"]),
        ):
            payload = {
                "tool_name": "exec_command",
                "tool_input": {"cmd": cmd, "workdir": self.wt},
                "cwd": self.repo,
            }
            r = run_hook(script, payload, self.repo, self.gp)
            self.assertEqual(r.returncode, 2, (script, r.stderr.decode()))


class AutoInitTest(unittest.TestCase):
    """auto-init-gate-cycle.py: PostToolUse Bash hook that initializes a gate
    cycle on the first git commit to a non-default branch."""

    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def _commit(
        self,
        cmd="git commit --allow-empty -m 'x'",
        repo=None,
        gp=None,
        extra_env=None,
    ):
        payload = {"tool_name": "Bash", "tool_input": {"command": cmd}}
        env = dict(os.environ, SDLC_GATES_PATH=gp or self.gp)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["python3", AUTO_INIT],
            input=json.dumps(payload).encode(),
            capture_output=True,
            cwd=repo or self.repo,
            env=env,
        )

    def _write_manifest(self, capabilities):
        path = os.path.join(self.repo, "capabilities.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "protocol_version": "1",
                    "provider": {"name": "claude-code"},
                    "capabilities": capabilities,
                },
                f,
            )
        return path

    def test_failed_commit_stamps_nothing_and_claims_nothing(self):
        # PostToolUse fires on failed tool calls too. Every message this hook
        # emits opens with "Your commit succeeded" — asserting that over a
        # commit that didn't land is a flat lie on the one channel the hook
        # uses to be believed, and it would gate work that doesn't exist.
        payload = {
            "tool_name": "Bash",
            "tool_input": {"command": "git commit -m 'x'"},
            "tool_response": {"is_error": True, "stdout": "nothing to commit"},
        }
        r = run_hook(AUTO_INIT, payload, self.repo, self.gp)
        # Visible, not silent: `git commit && git push` reports ONE error for
        # two commands, so the commit may well have landed. Skipping quietly
        # there is the plugin's worst outcome — a branch that looks gated and
        # isn't. And nothing claims the commit succeeded.
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("reported an error", r.stderr.decode())
        self.assertNotIn("succeeded", r.stderr.decode())
        self.assertFalse(os.path.exists(self.gp))

    def test_auto_init_starts_round_one(self):
        # The round counter must not depend on how the cycle was armed: an
        # auto-inited cycle starts the same history a manual --init does.
        r = self._commit()
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        rounds = read_json(self.gp)["feat/x"]["rounds"]
        self.assertEqual(len(rounds), 1)

    def test_failed_non_commit_stays_quiet(self):
        payload = {
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"},
            "tool_response": {"is_error": True},
        }
        r = run_hook(AUTO_INIT, payload, self.repo, self.gp)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr.decode(), "")

    def test_git_commit_inits_small_medium_cycle(self):
        r = self._commit()
        # Exit 2, not 0: arming a cycle tells the reader gates 2-6 need the
        # skills and to re-init as tiny if the change qualifies. That is a
        # request to act, and at exit 0 no reader ever receives it. Fires at
        # most once per branch, and does not block the commit.
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("already ran", r.stderr.decode())
        data = read_json(self.gp)
        self.assertIn("feat/x", data)
        self.assertEqual(data["feat/x"]["tier"], "small-medium")
        self.assertNotIn("profile", data["feat/x"])

    def test_arming_message_carries_the_managed_block_notes(self):
        # sharpen#111: the one notice a user who never runs /sdlc:gate gets.
        r = self._commit()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("WARN no sdlc managed block", r.stderr.decode())

    def test_arming_installs_the_pre_push_floor_once(self):
        # The default path (auto-armed, /sdlc:gate never run) gets the floor
        # too. The first install is named in the arming message; later arms
        # refresh it silently.
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        r = self._commit()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("pre-push hook", r.stderr.decode())
        with open(hook) as f:
            self.assertIn("sdlc pre-push shim", f.read())
        self.assertEqual(
            subprocess.run(
                ["git", "-C", self.repo, "config", "sharpen.sdlcScripts"],
                capture_output=True,
                text=True,
            ).stdout.strip(),
            os.path.abspath(SCRIPTS),
        )
        # Re-arm on a second branch: installer runs again, says nothing.
        subprocess.run(["git", "-C", self.repo, "checkout", "-q", "-b", "feat/y"])
        r = self._commit()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("pre-push hook", r.stderr.decode())

    def test_arming_leaves_a_foreign_pre_push_hook_alone(self):
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        r = self._commit()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("pre-push hook", r.stderr.decode())
        with open(hook) as f:
            self.assertEqual(f.read(), "#!/bin/sh\necho mine\n")

    def test_no_arm_no_install(self):
        self._commit()
        hook = os.path.join(self.repo, ".git", "hooks", "pre-push")
        os.unlink(hook)
        self._commit()  # cycle exists: nothing armed, nothing installed
        self.assertFalse(os.path.exists(hook))

    def test_capability_manifest_records_no_profile_on_the_cycle(self):
        # Profiles were removed in sdlc 4.29: the manifest never changes what
        # the cycle stores or which tier it arms.
        manifest = self._write_manifest(
            ["test", "lint", "typecheck", "review", "imagine", "fix"]
        )
        r = self._commit(extra_env={"SDLC_CAPABILITIES_PATH": manifest})
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertNotIn("profile", r.stderr.decode())
        cycle = read_json(self.gp)["feat/x"]
        self.assertEqual(cycle["tier"], "small-medium")
        self.assertNotIn("profile", cycle)
        self.assertNotIn("capabilities", cycle)

    def test_capability_manifest_does_not_rewrite_existing_cycle(self):
        first = self._commit()
        self.assertEqual(first.returncode, 2, first.stderr.decode())
        before = read_json(self.gp)["feat/x"]
        manifest = self._write_manifest(["test", "lint", "typecheck"])
        second = self._commit(extra_env={"SDLC_CAPABILITIES_PATH": manifest})
        self.assertEqual(second.returncode, 0, second.stderr.decode())
        self.assertEqual(read_json(self.gp)["feat/x"], before)

    def test_malformed_capability_manifest_preserves_legacy_auto_init(self):
        manifest = os.path.join(self.repo, "bad-capabilities.json")
        with open(manifest, "w", encoding="utf-8") as f:
            f.write("not json")
        r = self._commit(extra_env={"SDLC_CAPABILITIES_PATH": manifest})
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        cycle = read_json(self.gp)["feat/x"]
        self.assertEqual(cycle["tier"], "small-medium")
        self.assertNotIn("profile", cycle)
        self.assertNotIn("capabilities", cycle)

    def _repo_off_main(self, branch="feat/docs"):
        # make_repo(branch="main") already does init/config/an initial commit
        # — these tests only need a real divergence point on top of that,
        # since _pick_tier auto-downgrades only when it can confidently diff
        # against main/master.
        repo = make_repo(branch="main")
        git(repo, "checkout", "-q", "-b", branch)
        return repo

    def test_docs_only_diff_auto_inits_tiny(self):
        # `_commit` only simulates the PostToolUse payload — it never actually
        # runs the command — so the real commit has to land first for the
        # hook's own `git diff` to see it.
        repo = self._repo_off_main()
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        with open(os.path.join(repo, "docs.md"), "w") as f:
            f.write("more docs\n")
        git(repo, "add", "docs.md")
        git(repo, "commit", "-q", "-m", "docs")
        r = self._commit(cmd="git commit -q -m docs", repo=repo, gp=gp)
        self.assertEqual(r.returncode, 2, r.stderr)
        data = read_json(gp)
        self.assertEqual(data["feat/docs"]["tier"], "tiny")
        # Provenance: a reader six months later shouldn't have to re-derive
        # "why tiny" from git history that's moved on since.
        self.assertIn("docs-only", data["feat/docs"]["tier_reason"])
        # sharpen#110: a docs-only tiny cycle still needs one docs review.
        self.assertTrue(data["feat/docs"]["docs_review"])
        self.assertIn(b"/grumpy:review docs", r.stderr + r.stdout)

    def test_manual_init_via_cli_has_no_tier_reason(self):
        # Absence of the key is how a reader tells "manually chosen" apart
        # from "auto-detected" — a plain --init must not fabricate one.
        r = run_cli(["--init", "small-medium"], self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = read_json(self.gp)
        self.assertNotIn("tier_reason", data["feat/x"])

    def test_mixed_diff_stays_small_medium(self):
        # One non-docs file in the diff must not qualify — conservative on
        # purpose, since under-classifying silently skips gates 2-6.
        repo = self._repo_off_main()
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        with open(os.path.join(repo, "docs.md"), "w") as f:
            f.write("docs\n")
        with open(os.path.join(repo, "app.py"), "w") as f:
            f.write("print(1)\n")
        git(repo, "add", "docs.md", "app.py")
        git(repo, "commit", "-q", "-m", "mixed")
        r = self._commit(cmd="git commit -q -m mixed", repo=repo, gp=gp)
        self.assertEqual(r.returncode, 2, r.stderr)
        data = read_json(gp)
        self.assertEqual(data["feat/docs"]["tier"], "small-medium")
        self.assertEqual(
            data["feat/docs"]["tier_reason"], "default (diff includes non-docs files)"
        )

    def test_no_default_branch_to_diff_against_stays_small_medium(self):
        # No main/master anywhere (as in the plain feat/x fixture every other
        # test in this class uses) — can't confirm docs-only, so the safe
        # default holds. This is the existing behavior, asserted explicitly
        # so a future change to the diff logic can't silently start guessing.
        self._commit()
        data = read_json(self.gp)
        self.assertEqual(data["feat/x"]["tier"], "small-medium")
        self.assertEqual(
            data["feat/x"]["tier_reason"],
            "default (no default branch found to diff against)",
        )

    def test_prefers_origin_main_over_local_main_when_they_diverge(self):
        # The exact scenario _merge_base's docstring exists to protect
        # against: local main is ahead of origin/main (nobody fetches before
        # every commit). If local main were preferred, a docs-only commit on
        # top of a LOCAL-ONLY non-docs commit would misclassify as tiny —
        # origin/main doesn't know about that non-docs commit yet, so basing
        # the diff on it correctly pulls it into the comparison.
        repo = make_repo(branch="main")  # init commit: README.md only
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        with open(os.path.join(repo, "app.py"), "w") as f:
            f.write("print(1)\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "app")  # local main only, origin/main unaware
        git(repo, "checkout", "-q", "-b", "feat/docs")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        with open(os.path.join(repo, "docs.md"), "w") as f:
            f.write("docs\n")
        git(repo, "add", "docs.md")
        git(repo, "commit", "-q", "-m", "docs")
        r = self._commit(cmd="git commit -q -m docs", repo=repo, gp=gp)
        self.assertEqual(r.returncode, 2, r.stderr)
        data = read_json(gp)
        self.assertEqual(data["feat/docs"]["tier"], "small-medium")

    def test_discovers_non_main_default_branch_via_origin_head(self):
        # A repo whose default branch isn't main/master (trunk, develop, ...)
        # would otherwise never resolve a merge-base at all — the auto-tiny
        # feature would silently never fire for it. origin/HEAD's symbolic
        # ref names the real default branch when it's set.
        repo = make_repo(branch="trunk")
        git(repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        git(
            repo,
            "symbolic-ref",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/trunk",
        )
        git(repo, "checkout", "-q", "-b", "feat/docs")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        with open(os.path.join(repo, "docs.md"), "w") as f:
            f.write("docs\n")
        git(repo, "add", "docs.md")
        git(repo, "commit", "-q", "-m", "docs")
        r = self._commit(cmd="git commit -q -m docs", repo=repo, gp=gp)
        self.assertEqual(r.returncode, 2, r.stderr)
        data = read_json(gp)
        self.assertEqual(data["feat/docs"]["tier"], "tiny")

    def test_diff_failure_after_a_resolved_merge_base_gets_its_own_reason(self):
        # Regression: _pick_tier used to collapse "no default branch found"
        # and "found one, but the diff itself failed" into the same reason
        # string — factually wrong for the second case. Simulated at the
        # _git_output level since a real repo can't easily make `git diff`
        # fail right after `git merge-base` succeeds.
        spec = importlib.util.spec_from_file_location("ai3", AUTO_INIT)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)

        # The merge base now comes from gate_convergence; stub it on this
        # module only, and fail every other git call.
        m._merge_base = lambda workdir: "deadbeef"
        m._git_output = lambda args, cwd=None: None
        tier, reason = m._pick_tier(self.repo)
        self.assertEqual(tier, "small-medium")
        self.assertIn("git failure", reason)
        self.assertNotIn("no default branch found", reason)

    def test_no_branch_detected_exits_2_so_the_warning_is_seen(self):
        # A PostToolUse hook's stderr only reaches the model on exit 2; on
        # exit 0 it goes to the debug log. No cycle stamped means the later
        # `gh pr create` sails through unchecked, which is exactly the thing
        # nobody can afford to miss. Exit 2 doesn't block — the commit already
        # ran — it just makes the message visible.
        outside = tempfile.mkdtemp()  # not a git repo: no branch to detect
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        r = self._commit(repo=outside, gp=os.path.join(outside, "gates.json"))
        self.assertEqual(r.returncode, 2)
        err = r.stderr.decode()
        self.assertIn("will NOT be gated", err)
        # This arrives attached to the commit's own tool call and shaped like
        # an error. Without saying the commit is unaffected, the obvious
        # response is to run it again. It does NOT claim the commit succeeded —
        # this hook cannot know that.
        self.assertIn("already ran", err)

    def _commit_with_broken_parser(self, command):
        """Drive the hook with the command tokenizer forced to raise.

        The real failure needs a bug in shell_parse, so it's injected: the
        detection happens before the hook knows whether the command was a
        commit at all, and that ordering is exactly what's under test."""
        driver = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('ai', {AUTO_INIT!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "def boom(cmd):\n"
            "    raise RuntimeError('tokenizer bug')\n"
            "m.is_git_commit = boom\n"
            "sys.exit(m.main())\n"
        )
        return subprocess.run(
            ["python3", "-c", driver],
            input=json.dumps(
                {"tool_name": "Bash", "tool_input": {"command": command}}
            ).encode(),
            capture_output=True,
            cwd=self.repo,
            env=dict(os.environ, SDLC_GATES_PATH=self.gp, PYTHONPATH=SCRIPTS),
        )

    def test_parse_failure_on_a_commit_is_escalated(self):
        r = self._commit_with_broken_parser("git commit -m 'x'")
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("will NOT be gated", r.stderr.decode())

    def test_parse_failure_on_a_non_commit_stays_quiet(self):
        # A tokenizer bug on `ls` must not put "`gh pr create` will NOT be
        # gated" in front of the model: that command never had a cycle to
        # stamp, so nothing was lost and there is nothing to act on.
        r = self._commit_with_broken_parser("ls -la")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertNotIn("will NOT be gated", r.stderr.decode())

    def test_unwritable_store_exits_2_so_the_warning_is_seen(self):
        # Same contract for the write failures: no cycle stamped, so the work
        # only looks gated. Point the store at a path under a file to make the
        # write fail without touching permissions (which root would ignore).
        blocker = os.path.join(self.repo, "blocker")
        with open(blocker, "w") as f:
            f.write("x")
        r = self._commit(gp=os.path.join(blocker, "gates.json"))
        self.assertEqual(r.returncode, 2)
        err = r.stderr.decode()
        self.assertIn("will NOT be gated", err)
        # Must NOT advise `--init`: that writes to the same unwritable store
        # and fails identically. Name the path instead — on a filesystem
        # without flock this repeats on every commit.
        self.assertIn(blocker, err)
        self.assertNotIn("--init", err)

    def test_detached_head_stays_quiet_and_stamps_nothing(self):
        # Detached HEAD is the one no-cycle case that must NOT escalate.
        # `git commit --amend` mid-rebase lands here constantly, so exit 2
        # would interrupt every rebase step — and a cycle keyed to the literal
        # string "HEAD" would then match every future detached state in the
        # repo. The work lands on a branch that stamped its own cycle.
        git(self.repo, "checkout", "-q", "--detach")
        r = self._commit()
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertNotIn("will NOT be gated", r.stderr.decode())
        self.assertFalse(os.path.exists(self.gp))

    def test_unparseable_stdin_surfaces_to_the_user(self):
        # Left on exit-0 stderr this reached nobody, and a payload-shape change
        # would stop auto-init stamping cycles in every repo with no trace.
        r = subprocess.run(
            ["python3", AUTO_INIT],
            input=b"{not json",
            capture_output=True,
            cwd=self.repo,
            env=dict(os.environ, SDLC_GATES_PATH=self.gp),
        )
        self.assertEqual(r.returncode, 0)
        self.assertIn(
            "could not parse hook stdin", stdout_json(self, r)["systemMessage"]
        )

    def test_idempotent_second_commit_does_not_reinit(self):
        self._commit()
        first_ts = read_json(self.gp)["feat/x"]["created_at"]
        self._commit()
        second_ts = read_json(self.gp)["feat/x"]["created_at"]
        self.assertEqual(first_ts, second_ts)

    def test_non_commit_bash_command_no_op(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}
        run_hook(AUTO_INIT, payload, self.repo, self.gp)
        self.assertFalse(os.path.exists(self.gp))

    def test_non_bash_tool_no_op(self):
        payload = {"tool_name": "Read", "tool_input": {"file_path": "/tmp/x"}}
        run_hook(AUTO_INIT, payload, self.repo, self.gp)
        self.assertFalse(os.path.exists(self.gp))

    def test_cd_prefixed_commit_triggers_init(self):
        # hook detects branch from the cd-prefix workdir, not the hook's cwd
        r = self._commit(f"cd {self.repo} && git commit -m 'x'")
        self.assertEqual(
            r.returncode, 2
        )  # armed a cycle: exit 2 is the visible-but-non-blocking channel
        data = read_json(self.gp)
        self.assertIn("feat/x", data)
        self.assertEqual(data["feat/x"]["tier"], "small-medium")

    def test_git_dash_c_commit_triggers_init(self):
        # hook detects branch from the -C workdir flag
        r = self._commit(f"git -C {self.repo} commit -m 'x'")
        self.assertEqual(
            r.returncode, 2
        )  # armed a cycle: exit 2 is the visible-but-non-blocking channel
        data = read_json(self.gp)
        self.assertIn("feat/x", data)
        self.assertEqual(data["feat/x"]["tier"], "small-medium")

    def test_main_branch_skipped(self):
        repo = make_repo(branch="main")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        r = self._commit("git commit -m 'x'", repo=repo, gp=gp)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(gp))

    def test_master_branch_skipped(self):
        repo = make_repo(branch="master")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        r = self._commit("git commit -m 'x'", repo=repo, gp=gp)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(gp))

    def test_git_log_grep_commit_no_op(self):
        # "commit" appears as argument value, not subcommand — must not trigger.
        # Tests both quoted and unquoted forms: only the unquoted form was a
        # false positive with the naive negative-lookahead regex.
        for cmd in ('git log --grep "commit"', "git log --grep commit"):
            payload = {"tool_name": "Bash", "tool_input": {"command": cmd}}
            run_hook(AUTO_INIT, payload, self.repo, self.gp)
            self.assertFalse(os.path.exists(self.gp), f"falsely triggered for: {cmd!r}")

    def test_wrapped_commit_triggers_init(self):
        # BYPASS regression: `bash -c "git commit"` used to slip past the raw
        # regex, so no cycle was stamped and the PR gate never engaged.
        r = self._commit(f'bash -c "git -C {self.repo} commit --allow-empty -m x"')
        self.assertEqual(
            r.returncode, 2, r.stderr
        )  # armed a cycle: exit 2 is the visible-but-non-blocking channel
        self.assertEqual(read_json(self.gp)["feat/x"]["tier"], "small-medium")

    def test_heredoc_body_mentioning_commit_no_op(self):
        # A PR body that talks about committing is not a commit. Column 0 on
        # purpose — see the note in the enforce heredoc test.
        cmd = "gh pr create --body-file - <<'EOF'\ngit commit -m 'x'\nEOF"
        payload = {"tool_name": "Bash", "tool_input": {"command": cmd}}
        run_hook(AUTO_INIT, payload, self.repo, self.gp)
        self.assertFalse(os.path.exists(self.gp))

    def test_project_overlay_skill_defers_auto_init(self):
        # When the repo ships .claude/skills/sdlc/SKILL.md, the overlay owns
        # tier logic; auto-init must skip silently (no gates.json written).
        overlay = os.path.join(self.repo, ".claude", "skills", "sdlc", "SKILL.md")
        os.makedirs(os.path.dirname(overlay))
        with open(overlay, "w") as f:
            f.write("# project overlay\n")
        r = self._commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.gp))
        self.assertIn("overlay skill detected", r.stderr.decode())

    def test_enforce_blocks_after_auto_init(self):
        # end-to-end: auto-init fires, then gh pr create is blocked (incomplete gates)
        self._commit()
        self.assertTrue(os.path.exists(self.gp))
        r = run_hook(
            ENFORCE,
            {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}},
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("incomplete", r.stderr.decode())


class WorkdirResolutionTest(unittest.TestCase):
    """The hook must inspect the repo the command targets, not its own cwd.

    Deliberately unpinned (clean_env drops SDLC_GATES_PATH) so the store path
    is resolved from the command's workdir — pinning it would mask the bug
    these tests exist for: detecting the invocation but resolving the branch
    and store somewhere else silently reads as 'no cycle' → allow."""

    def setUp(self):
        self.repo = make_repo()
        self.elsewhere = tempfile.mkdtemp()  # a non-repo cwd for the hook
        subprocess.run(
            ["python3", RECORD, "--init", "tiny", "--branch", "feat/x"],
            capture_output=True,
            cwd=self.repo,
            env=clean_env(),
        )

    def tearDown(self):
        for d in (self.elsewhere, self.repo):
            shutil.rmtree(d, ignore_errors=True)

    def enforce_from_elsewhere(self, cmd):
        return subprocess.run(
            ["python3", ENFORCE],
            input=json.dumps(
                {"tool_name": "Bash", "tool_input": {"command": cmd}}
            ).encode(),
            capture_output=True,
            cwd=self.elsewhere,
            env=clean_env(),
        )

    def assertBlockedOnGates(self, r):
        # "incomplete" is the load-bearing part: a foreign cwd also denies with
        # "could not detect branch", so exit code 2 alone would pass even when
        # the workdir never resolved. Only this message proves the hook found
        # the target repo, its branch, and its cycle.
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("incomplete", r.stderr.decode())

    def test_cd_prefixed_pr_create_blocks_from_foreign_cwd(self):
        self.assertBlockedOnGates(
            self.enforce_from_elsewhere(f"cd {self.repo} && gh pr create --fill")
        )

    def test_wrapped_cd_pr_create_blocks_from_foreign_cwd(self):
        # The combined case: the wrapper hid the command from the old regex AND
        # the `cd` inside it hid the repo. Either miss alone allows the PR.
        self.assertBlockedOnGates(
            self.enforce_from_elsewhere(
                f'bash -c "cd {self.repo} && gh pr create --fill"'
            )
        )

    def test_auto_init_follows_wrapped_cd_to_the_right_repo(self):
        gp = gs.default_store_path(self.repo)
        if os.path.exists(gp):
            os.remove(gp)  # start clean so the stamp below is unambiguous
        subprocess.run(
            ["python3", AUTO_INIT],
            input=json.dumps(
                {
                    "tool_name": "Bash",
                    "tool_input": {
                        "command": f'bash -c "cd {self.repo} && git commit -m x"'
                    },
                }
            ).encode(),
            capture_output=True,
            cwd=self.elsewhere,
            env=clean_env(),
        )
        self.assertTrue(os.path.exists(gp), "cycle stamped in the wrong repo")
        self.assertIn("feat/x", read_json(gp))


class SharedWorktreeStoreTest(unittest.TestCase):
    """The store is shared across all worktrees of a repo and keyed by branch.

    These tests exercise default_store_path's --git-common-dir resolution, so
    they deliberately do NOT pin SDLC_GATES_PATH (clean_env strips it). Layout:
    a main checkout on feat/a plus a linked worktree on feat/b."""

    def setUp(self):
        self.main = make_repo(branch="feat/a")
        self._wt_parent = tempfile.mkdtemp()
        self.wt = os.path.join(self._wt_parent, "wt-b")
        git(self.main, "worktree", "add", "-b", "feat/b", self.wt)
        # the shared store must land in the MAIN checkout, not the linked worktree
        self.shared = os.path.join(self.main, ".sharpen", "data", "gates.json")

    def tearDown(self):
        # Deregister the linked worktree before nuking dirs — avoids leaving a
        # prunable entry behind if this pattern is ever copied to a real repo.
        subprocess.run(
            ["git", "-C", self.main, "worktree", "remove", "-f", self.wt],
            capture_output=True,
        )
        for d in (self._wt_parent, self.main):
            shutil.rmtree(d, ignore_errors=True)

    def test_record_and_enforce_resolve_identical_path(self):
        # The mechanism, not just the symptom: every checkout of the repo must
        # resolve default_store_path to the SAME string. This is what guarantees
        # the recorder and the enforcer touch one file (and one lock). It also
        # pins the realpath canonicalization — on a symlinked tmpdir (macOS
        # /var -> /private/var) a plain abspath would make these two differ.
        from_wt = gs.default_store_path(self.wt)
        from_main = gs.default_store_path(self.main)
        self.assertEqual(from_wt, from_main)
        # ...and it lands in the main checkout, not inside the linked worktree.
        self.assertEqual(from_main, os.path.realpath(self.shared))
        self.assertNotIn(os.path.realpath(self.wt), from_main)

    def cli(self, args, cwd):
        # CLI takes argv, not stdin — distinct from the stdin-driven hooks below.
        return subprocess.run(
            ["python3", RECORD, *args], capture_output=True, cwd=cwd, env=clean_env()
        )

    def _hook(self, script, payload, cwd):
        return subprocess.run(
            ["python3", script],
            input=json.dumps(payload).encode(),
            capture_output=True,
            cwd=cwd,
            env=clean_env(),
        )

    def enforce(self, cmd, cwd):
        return self._hook(
            ENFORCE, {"tool_name": "Bash", "tool_input": {"command": cmd}}, cwd
        )

    def auto(self, skill, cwd):
        return self._hook(
            AUTO, {"tool_name": "Skill", "tool_input": {"skill": skill}}, cwd
        )

    def test_store_lands_in_main_checkout_from_linked_worktree(self):
        # init from the LINKED worktree → file resolves to the MAIN checkout
        r = self.cli(["--init", "tiny", "--branch", "feat/b"], self.wt)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(
            os.path.exists(self.shared), "store should land in main checkout"
        )
        self.assertFalse(
            os.path.exists(os.path.join(self.wt, ".sharpen", "data", "gates.json")),
            "store must NOT be written inside the linked worktree",
        )
        self.assertIn("feat/b", read_json(self.shared))

    def test_enforce_bypass_closed_across_worktrees(self):
        # ENFORCE BYPASS regression: cycle recorded in worktree B is seen by the
        # enforcer running from the MAIN checkout (different cwd, --head feat/b).
        self.cli(["--init", "tiny", "--branch", "feat/b"], self.wt)
        r = self.enforce("gh pr create --head feat/b", self.main)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("incomplete", r.stderr.decode())

    def test_two_branches_isolated_by_key(self):
        self.cli(["--init", "tiny", "--branch", "feat/a"], self.main)
        self.cli(["--init", "tiny", "--branch", "feat/b"], self.wt)
        for g in ("tests", "lint", "typecheck"):  # complete feat/a only
            self.cli(["--record", g, "--branch", "feat/a"], self.main)
        data = read_json(self.shared)
        self.assertEqual(set(data["feat/a"]["gates"]), {"tests", "lint", "typecheck"})
        self.assertEqual(data["feat/b"]["gates"], {})  # untouched
        # both reads come from the one shared file: feat/a allowed, feat/b blocked
        self.assertEqual(
            self.enforce("gh pr create --head feat/a", self.main).returncode, 0
        )
        self.assertEqual(
            self.enforce("gh pr create --head feat/b", self.main).returncode, 2
        )

    def test_auto_record_miss_closed_across_worktrees(self):
        # AUTO-RECORD MISS regression: a session in the MAIN checkout (feat/a, no
        # cycle) auto-records a grumpy gate for feat/b — the cycle lives in the
        # shared store and feat/b is checked out in worktree B.
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt)
        r = self.auto("grumpy:review", self.main)
        self.assertIn("grumpy-review", read_json(self.shared)["feat/b"]["gates"])
        # A cross-worktree stamp must NAME the branch it landed on, AND surface
        # (exit 2): it is a write, and a wrong-branch stamp cannot be undone
        # (skill-gated gates have no manual --record). Keying the message off
        # `routed` alone would silently drop the branch name here, and miss the
        # surfacing too — the adoption path, not an explicit route.
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(" on feat/b", r.stderr.decode())


class BranchExistsTest(unittest.TestCase):
    """gate_store.branch_exists: the check --init's --branch guard relies on."""

    def setUp(self):
        self.repo = make_repo(branch="feat/x")

    def test_true_for_the_checked_out_branch(self):
        self.assertTrue(gs.branch_exists("feat/x", cwd=self.repo))

    def test_true_for_another_real_branch(self):
        git(self.repo, "branch", "gated/y")
        self.assertTrue(gs.branch_exists("gated/y", cwd=self.repo))

    def test_false_for_a_branch_that_does_not_exist(self):
        self.assertFalse(gs.branch_exists("does-not-exist", cwd=self.repo))

    def test_false_when_cwd_is_not_a_repo_at_all(self):
        self.assertFalse(gs.branch_exists("feat/x", cwd=tempfile.mkdtemp()))

    def test_true_for_a_remote_tracking_branch_never_checked_out_locally(self):
        # A fresh clone or a CI checkout that fetched a branch without ever
        # making a local `refs/heads/` entry for it is a real, genuine
        # branch — not the "this repo has never heard of it" case the guard
        # exists to catch. Simulated with update-ref since spinning up an
        # actual second remote for one assertion would be pure ceremony.
        git(self.repo, "update-ref", "refs/remotes/origin/feature/only-remote", "HEAD")
        self.assertTrue(gs.branch_exists("feature/only-remote", cwd=self.repo))

    def test_false_for_a_name_that_matches_neither_local_nor_remote(self):
        git(self.repo, "update-ref", "refs/remotes/origin/some-other-branch", "HEAD")
        self.assertFalse(gs.branch_exists("does-not-exist", cwd=self.repo))


class InitBranchOverrideGuardTest(unittest.TestCase):
    """--init --branch <name> must refuse a name this repo has never heard of
    (sharpen#16) — the failure mode that otherwise creates a phantom cycle
    entry nothing downstream can ever complete."""

    def setUp(self):
        self.repo = make_repo(branch="feat/x")
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")

    def test_refuses_a_nonexistent_branch(self):
        r = run_cli(
            ["--init", "small-medium", "--branch", "does-not-exist"],
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not exist", r.stderr.decode())
        self.assertFalse(os.path.exists(self.gp))

    def test_allows_a_real_branch_via_override(self):
        git(self.repo, "branch", "gated/y")
        r = run_cli(
            ["--init", "small-medium", "--branch", "gated/y"], self.repo, self.gp
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("gated/y", read_json(self.gp))

    def test_no_override_skips_the_check_entirely(self):
        # A detected branch (no --branch) is trivially real — no git spawn
        # needed to confirm it, and none should happen.
        r = run_cli(["--init", "small-medium"], self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())

    def test_empty_string_branch_falls_back_to_the_detected_branch(self):
        # `--branch ""` is technically an override, but an empty string is
        # falsy, so the guard skips it — and `branch` itself already fell
        # back to the real current branch before reaching this check, not to
        # the empty string. Confirms that degrades to the SAFE behavior
        # rather than silently bypassing the guard on a bad name.
        r = run_cli(["--init", "small-medium", "--branch", ""], self.repo, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("feat/x", read_json(self.gp))

    def test_bogus_branch_and_route_from_together_reports_the_branch_first(self):
        # Both guards exist for the same root cause (sharpen#16) but close
        # different entry points. Confirms they compose: a call wrong in both
        # ways is refused, and by the branch check specifically — it runs
        # before routing is ever resolved — not silently by whichever guard
        # happens to run last.
        other_repo = make_repo(branch="main")
        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "does-not-exist",
                "--route-from",
                other_repo,
            ],
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not exist", r.stderr.decode())
        self.assertFalse(os.path.exists(self.gp))


class CrossRepoRouteFromTest(unittest.TestCase):
    """--route-from a genuinely different repository must register a
    cross-repo route (sharpen#10), not refuse — the auto-record hook resolves
    its own git state from the SOURCE repo's cwd, which has no idea the
    target repo's branches even exist, so simply allowing the local
    `routed_from` write (sharpen#16's original behavior would have refused
    this outright) isn't enough on its own; the registry is what lets the
    hook find the target's store at all."""

    def setUp(self):
        self.target = make_repo(branch="feat/target")
        self.source = make_repo(branch="main")
        self.gp = os.path.join(self.target, ".claude", "data", "gates.json")

    def test_registers_a_cross_repo_route(self):
        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "feat/target",
                "--route-from",
                self.source,
            ],
            self.target,
            self.gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("cross-repo route registered", r.stderr.decode())
        # Still writes the ordinary per-repo routed_from entry too — --status
        # run from the target repo shouldn't need the registry to see it.
        self.assertIn(
            os.path.realpath(self.source),
            read_json(self.gp)["feat/target"]["routed_from"],
        )
        entry = gs.resolve_cross_repo_route(os.path.realpath(self.source))
        self.assertIsNotNone(entry)
        self.assertEqual(entry["store_path"], self.gp)
        self.assertEqual(entry["target_root"], os.path.realpath(self.target))

    def test_fails_closed_when_target_common_dir_is_unresolvable(self):
        # An earlier version only refused on a CONFIRMED mismatch
        # (`target_common and source_common and target_common != source_common`),
        # which silently accepted the route whenever either side's
        # git-common-dir lookup came back None — reopening the exact class of
        # bug sharpen#16 reported, just through the "couldn't tell" door
        # instead of the "confirmed different" one. Unit-level, monkeypatched:
        # constructing this via two real repos on disk isn't practical, since
        # `canonical_worktree_root` (show-toplevel) and `git_common_dir`
        # succeed or fail together in any real repo.
        original = gs.git_common_dir
        calls = []

        def fake(cwd=None):
            calls.append(cwd)
            return None if cwd is None else original(cwd)

        gs.git_common_dir = fake
        try:
            with self.assertRaises(ValueError) as ctx:
                record_gate_mod._resolve_routing("feat/target", self.source)
            self.assertIn("could not be resolved", str(ctx.exception))
        finally:
            gs.git_common_dir = original
        self.assertIn(None, calls)  # confirms the target-side call actually ran

    def test_fails_closed_when_source_common_dir_is_unresolvable(self):
        original = gs.git_common_dir

        def fake(cwd=None):
            return None if cwd == self.source else original(cwd)

        gs.git_common_dir = fake
        try:
            with self.assertRaises(ValueError) as ctx:
                record_gate_mod._resolve_routing("feat/target", self.source)
            self.assertIn("could not be resolved", str(ctx.exception))
        finally:
            gs.git_common_dir = original

    def test_still_allows_routing_from_a_different_worktree_of_the_same_repo(self):
        # The existing, documented, supported case: --route-from a linked
        # worktree of THIS SAME repo must keep working unchanged.
        other_wt = tempfile.mkdtemp()
        shutil.rmtree(other_wt)
        git(self.target, "worktree", "add", "-b", "feat/other", other_wt)
        try:
            r = run_cli(
                [
                    "--init",
                    "small-medium",
                    "--branch",
                    "feat/target",
                    "--route-from",
                    other_wt,
                ],
                self.target,
                self.gp,
            )
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            self.assertIn(
                os.path.realpath(other_wt),
                read_json(self.gp)["feat/target"]["routed_from"],
            )
        finally:
            subprocess.run(
                ["git", "-C", self.target, "worktree", "remove", "-f", other_wt],
                capture_output=True,
            )


class CrossRepoAutoRecordTest(unittest.TestCase):
    """The actual sharpen#10 bug: a session whose home repo is A driving
    gated work in a genuinely different repo B (via cd/worktree/route-from)
    couldn't get skill-gated stamps to land in B's store at all, even with a
    route explicitly configured — the auto-record hook always resolved its
    OWN store from its OWN cwd (A), which structurally can't contain B's
    cycle. This is the end-to-end proof the fix actually closes that gap, not
    just that `--init` accepts the route."""

    def setUp(self):
        self.target = make_repo(branch="feat/target")
        self.source = make_repo(branch="main")
        self.gp = os.path.join(self.target, ".claude", "data", "gates.json")
        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "feat/target",
                "--route-from",
                self.source,
            ],
            self.target,
            self.gp,
        )
        assert r.returncode == 0, r.stderr.decode()

    def auto(self, skill, cwd):
        # `cwd` on the payload is what the hook actually uses for every git
        # question (see auto-record-skill-gate.py) — the subprocess's own
        # cwd (`self.source` here too, for realism) is irrelevant to it.
        payload = {"tool_name": "Skill", "tool_input": {"skill": skill}, "cwd": cwd}
        return run_hook(AUTO, payload, self.source, self.gp)

    def test_records_into_the_target_store_from_the_source_cwd(self):
        r = self.auto("grumpy:simplify", self.source)
        # A cross-repo stamp is a cross-worktree write from the hook's own
        # perspective (target != the source's own detected branch), which
        # this hook deliberately surfaces via exit 2 (see
        # auto-record-skill-gate.py's holder.get("recorded") handling) —
        # exit 2 here means "recorded, and surfaced," not "failed."
        self.assertIn(r.returncode, (0, 2), r.stderr.decode())
        self.assertIn('recorded "simplify"', r.stderr.decode())
        self.assertIn("simplify", read_json(self.gp)["feat/target"]["gates"])

    def test_without_a_registered_route_the_gate_does_not_record(self):
        # Baseline proving the above is actually exercising the fix: drop the
        # registration (simulating pre-fix behavior, where nothing but the
        # per-repo `routed_from` entry ever existed) and confirm the hook
        # genuinely cannot find the target's cycle from the source's cwd.
        run_cli(["--unroute"], self.source, self.gp)
        self.auto("grumpy:simplify", self.source)
        self.assertNotIn(
            "simplify", read_json(self.gp).get("feat/target", {}).get("gates", {})
        )

    def test_liveness_check_asks_the_target_repo_not_the_source(self):
        # `worktree_heads` must run against the target's own root —
        # confirmed indirectly: `feat/target` is the target's main checkout
        # branch (always "checked out" there), so if the hook mistakenly ran
        # `git worktree list` against the SOURCE instead, this would fail as
        # a stale-route skip instead of recording.
        r = self.auto("grumpy:simplify", self.source)
        self.assertIn(r.returncode, (0, 2), r.stderr.decode())
        self.assertNotIn("stale route", r.stderr.decode())


class CrossRepoStaleRegistryTest(unittest.TestCase):
    """A registry entry is keyed by a path string alone; without fingerprint
    verification, deleting the source worktree and later reusing that same
    path for an unrelated repo — routine in CI/tmp-dir workflows — would
    silently redirect the new, unrelated repo's skill gates into the old
    target's store. `resolve_cross_repo_route` must treat a fingerprint
    mismatch as no-route, not a match on path alone."""

    def setUp(self):
        self.target = make_repo(branch="feat/target")
        self.source_path = tempfile.mkdtemp()
        git(self.source_path, "init", "-q", "-b", "main")
        git(self.source_path, "config", "user.email", "t@t")
        git(self.source_path, "config", "user.name", "t")
        git(self.source_path, "commit", "-q", "--allow-empty", "-m", "init")
        self.gp = os.path.join(self.target, ".claude", "data", "gates.json")
        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "feat/target",
                "--route-from",
                self.source_path,
            ],
            self.target,
            self.gp,
        )
        assert r.returncode == 0, r.stderr.decode()

    def test_a_repo_reused_at_the_same_path_is_not_trusted(self):
        source_root = os.path.realpath(self.source_path)
        self.assertIsNotNone(gs.resolve_cross_repo_route(source_root))

        # Simulate the worktree being torn down and an ENTIRELY UNRELATED
        # repo later occupying the exact same path — no --unroute ever ran.
        shutil.rmtree(os.path.join(self.source_path, ".git"))
        git(self.source_path, "init", "-q", "-b", "main")
        git(self.source_path, "config", "user.email", "u@u")
        git(self.source_path, "config", "user.name", "u")
        git(self.source_path, "commit", "-q", "--allow-empty", "-m", "unrelated")

        self.assertIsNone(
            gs.resolve_cross_repo_route(source_root, cwd=self.source_path)
        )
        # Self-healed: the stale entry is gone, not just ignored once.
        self.assertIsNone(gs.resolve_cross_repo_route(source_root))

    def test_a_deleted_target_is_not_trusted(self):
        source_root = os.path.realpath(self.source_path)
        shutil.rmtree(self.target)
        self.assertIsNone(gs.resolve_cross_repo_route(source_root))

    def tearDown(self):
        shutil.rmtree(self.source_path, ignore_errors=True)


class CrossRepoUnrouteTest(unittest.TestCase):
    """--unroute must clear a cross-repo route from the TARGET's store, not
    silently check the wrong file (sharpen#10's follow-up report) — and must
    require no `SDLC_GATES_PATH` override to do it."""

    def setUp(self):
        self.target = make_repo(branch="feat/target")
        self.source = make_repo(branch="main")
        self.gp = os.path.join(self.target, ".claude", "data", "gates.json")
        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "feat/target",
                "--route-from",
                self.source,
            ],
            self.target,
            self.gp,
        )
        assert r.returncode == 0, r.stderr.decode()

    def test_unroute_from_the_source_clears_the_cross_repo_route(self):
        r = run_cli(["--unroute"], self.source, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("cross-repo target", r.stderr.decode())
        self.assertNotIn(
            os.path.realpath(self.source),
            read_json(self.gp)["feat/target"].get("routed_from", []),
        )
        self.assertIsNone(gs.resolve_cross_repo_route(os.path.realpath(self.source)))

    def test_a_second_unroute_reports_plainly_not_a_wrong_file_success(self):
        run_cli(["--unroute"], self.source, self.gp)
        r = run_cli(["--unroute"], self.source, self.gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("not driving another worktree's gates", r.stderr.decode())

    def test_gate_no_longer_records_after_unroute(self):
        run_cli(["--unroute"], self.source, self.gp)
        payload = {
            "tool_name": "Skill",
            "tool_input": {"skill": "grumpy:simplify"},
            "cwd": self.source,
        }
        run_hook(AUTO, payload, self.source, self.gp)
        self.assertNotIn(
            "simplify", read_json(self.gp).get("feat/target", {}).get("gates", {})
        )

    def test_status_from_the_source_side_names_the_cross_repo_target(self):
        # Without this, `--status` run from the SOURCE of a cross-repo route
        # reports a plain "no gate cycle" — technically true of THIS repo's
        # own store, but silent about where this worktree's skill gates are
        # actually landing (sharpen#10's altitude gap). Deliberately uses the
        # SOURCE's own (empty) store path, not `self.gp` — a real `--status`
        # run from the source resolves its own repo's store via git, which
        # never has the target's `routed_from` entry in it; reusing `self.gp`
        # here would let the existing same-repo route-mismatch check answer
        # first and mask whether the NEW cross-repo check works at all.
        source_gp = os.path.join(self.source, ".claude", "data", "gates.json")
        r = run_cli(["--status"], self.source, source_gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("cross-repo routed", r.stdout.decode())
        self.assertIn(os.path.realpath(self.target), r.stdout.decode())

    def test_status_says_nothing_once_unrouted(self):
        run_cli(["--unroute"], self.source, self.gp)
        source_gp = os.path.join(self.source, ".claude", "data", "gates.json")
        r = run_cli(["--status"], self.source, source_gp)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertNotIn("cross-repo routed", r.stdout.decode())


class CrossRepoRetargetTest(unittest.TestCase):
    """Switching a source's cross-repo route to a NEW target must clean up
    the OLD target's own store too — otherwise it's left with a `routed_from`
    entry that will never be cleared by anything (the registry, by design,
    can only ever point one source at one target at a time)."""

    def setUp(self):
        self.old_target = make_repo(branch="feat/old")
        self.new_target = make_repo(branch="feat/new")
        self.source = make_repo(branch="main")
        self.old_gp = os.path.join(self.old_target, ".claude", "data", "gates.json")
        self.new_gp = os.path.join(self.new_target, ".claude", "data", "gates.json")

    def test_re_routing_clears_the_stale_entry_in_the_old_target(self):
        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "feat/old",
                "--route-from",
                self.source,
            ],
            self.old_target,
            self.old_gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn(
            os.path.realpath(self.source),
            read_json(self.old_gp)["feat/old"]["routed_from"],
        )

        r = run_cli(
            [
                "--init",
                "small-medium",
                "--branch",
                "feat/new",
                "--route-from",
                self.source,
            ],
            self.new_target,
            self.new_gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())

        # The registry now points at the new target only...
        entry = gs.resolve_cross_repo_route(os.path.realpath(self.source))
        self.assertEqual(entry["target_root"], os.path.realpath(self.new_target))
        # ...and the OLD target's store no longer claims this source drives it.
        self.assertNotIn(
            os.path.realpath(self.source),
            read_json(self.old_gp)["feat/old"].get("routed_from", []),
        )


class StoreGuardTest(unittest.TestCase):
    """The invariant lives in the mutator, so every recorder is covered."""

    def test_record_gate_refuses_skill_gated_by_default(self):
        for g in gs.SKILL_FOR_GATE:
            d = {}
            gs.init_gates(d, "feat/x", "small-medium")
            with self.assertRaises(ValueError, msg=g):
                gs.record_gate(d, "feat/x", g)
            self.assertEqual(d["feat/x"]["gates"], {})

    def test_record_gate_allows_authorized(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.record_gate(d, "feat/x", "simplify", authorized=True)
        self.assertIn("simplify", d["feat/x"]["gates"])

    def test_record_gate_refuses_a_gate_not_required_by_the_tier(self):
        # `tiny` doesn't require simplify/grumpy-*. Recording one anyway
        # (even authorized) would populate `gates` with a key required_gates
        # filters back out everywhere else — a landmine for anything that
        # ever reads the raw dict instead of going through the accessors.
        d = {}
        gs.init_gates(d, "feat/x", "tiny")
        with self.assertRaises(ValueError):
            gs.record_gate(d, "feat/x", "simplify", authorized=True)
        self.assertEqual(d["feat/x"]["gates"], {})

    def test_record_gate_allows_a_gate_required_by_the_tier(self):
        d = {}
        gs.init_gates(d, "feat/x", "tiny")
        gs.record_gate(d, "feat/x", "tests")
        self.assertIn("tests", d["feat/x"]["gates"])

    def test_bash_gates_need_no_authorization(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        for g in gs.BASH_GATES:
            gs.record_gate(d, "feat/x", g)
        self.assertEqual(set(gs.completed_gates(d["feat/x"])), set(gs.BASH_GATES))

    def test_protected_set_is_exactly_these_five(self):
        # every other assertion derives from SKILL_FOR_GATE, so dropping a gate
        # from it would silently demote that gate everywhere
        self.assertEqual(
            sorted(gs.SKILL_FOR_GATE),
            [
                "grumpy-fix-post-imagine",
                "grumpy-fix-post-review",
                "grumpy-imagine",
                "grumpy-review",
                "simplify",
            ],
        )
        self.assertFalse(set(gs.BASH_GATES) & set(gs.SKILL_FOR_GATE))
        # every gate a tracked skill can record must be protected — otherwise
        # adding a skill and forgetting SKILL_FOR_GATE silently demotes its
        # gate to manually recordable, the exact thing this guard prevents
        for gate in gs.SKILL_TO_GATE.values():
            targets = (
                ["grumpy-fix-post-review", "grumpy-fix-post-imagine"]
                if gate == "grumpy-fix"
                else [gate]
            )
            for t in targets:
                self.assertIn(t, gs.SKILL_FOR_GATE, t)
        self.assertEqual(
            sorted(gs.BASH_GATES + list(gs.SKILL_FOR_GATE)), sorted(gs.ALL_GATE_NAMES)
        )


class AttestGateTest(unittest.TestCase):
    """gate_store.attest_gate: the reasoned, human-attested bypass."""

    def test_attests_a_skill_gated_gate(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.attest_gate(d, "feat/x", "simplify", "skill ran, Skill tool cached")
        self.assertIn("simplify", d["feat/x"]["gates"])
        self.assertEqual(
            d["feat/x"]["attestations"]["simplify"]["reason"],
            "skill ran, Skill tool cached",
        )

    def test_refuses_a_bash_gate(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        with self.assertRaises(ValueError):
            gs.attest_gate(d, "feat/x", "tests", "because")
        self.assertEqual(d["feat/x"]["gates"], {})

    def test_refuses_an_empty_reason(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        for bad in ("", "   ", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                gs.attest_gate(d, "feat/x", "simplify", bad)
        self.assertEqual(d["feat/x"]["gates"], {})

    def test_refuses_a_gate_not_required_by_the_tier(self):
        d = {}
        gs.init_gates(d, "feat/x", "tiny")
        with self.assertRaises(ValueError):
            gs.attest_gate(d, "feat/x", "simplify", "because")

    def test_status_marks_an_attested_gate_differently(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.attest_gate(d, "feat/x", "simplify", "skill ran, Skill tool cached")
        out = gs.format_status(d["feat/x"], "feat/x")
        self.assertIn("⚠ simplify", out)
        self.assertIn("skill ran, Skill tool cached", out)
        self.assertNotIn("✓ simplify", out)

    def test_oneline_marks_an_attested_gate_differently(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.attest_gate(d, "feat/x", "simplify", "because")
        out = gs.format_oneline(d["feat/x"])
        self.assertIn("⚠", out)

    def test_reset_via_init_clears_attestations_too(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.attest_gate(d, "feat/x", "simplify", "because")
        gs.init_gates(d, "feat/x", "small-medium")
        self.assertEqual(d["feat/x"].get("attestations", {}), {})
        self.assertEqual(d["feat/x"]["gates"], {})

    def test_status_still_prints_the_timestamp_on_an_attested_line(self):
        # The attested branch of format_status must not drop `{ts}` while
        # adding the reason — a regression here reads fine at a glance but
        # silently loses when the gate was actually stamped.
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.attest_gate(d, "feat/x", "simplify", "because")
        ts = d["feat/x"]["gates"]["simplify"]
        out = gs.format_status(d["feat/x"], "feat/x")
        self.assertIn(ts, out)

    def test_refuses_to_overwrite_a_hook_verified_gate(self):
        # Without this, attesting an already-stamped gate would clobber a
        # genuine hook-verified timestamp with a fabricated one and downgrade
        # real verification history to merely-attested.
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.record_gate(d, "feat/x", "simplify", authorized=True)
        original_ts = d["feat/x"]["gates"]["simplify"]
        with self.assertRaises(ValueError):
            gs.attest_gate(d, "feat/x", "simplify", "because")
        self.assertEqual(d["feat/x"]["gates"]["simplify"], original_ts)
        self.assertEqual(d["feat/x"].get("attestations", {}), {})

    def test_refuses_to_re_attest_an_already_attested_gate(self):
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.attest_gate(d, "feat/x", "simplify", "first reason")
        original_ts = d["feat/x"]["gates"]["simplify"]
        with self.assertRaises(ValueError):
            gs.attest_gate(d, "feat/x", "simplify", "second reason")
        self.assertEqual(d["feat/x"]["gates"]["simplify"], original_ts)
        self.assertEqual(
            d["feat/x"]["attestations"]["simplify"]["reason"], "first reason"
        )

    def test_status_tolerates_a_malformed_attestations_entry(self):
        # A hand-edited store where `attestations[g]` isn't the shape
        # attest_gate writes must degrade the message, not throw — same
        # posture as route_sources for a hand-edited scalar elsewhere in
        # this module.
        d = {}
        gs.init_gates(d, "feat/x", "small-medium")
        gs.record_gate(d, "feat/x", "simplify", authorized=True)
        d["feat/x"]["attestations"] = {"simplify": "not-a-dict"}
        out = gs.format_status(d["feat/x"], "feat/x")
        self.assertIn("⚠ simplify", out)


class GateMarkerTest(unittest.TestCase):
    """gate_store._gate_marker: the one shared attested/verified/missing check."""

    def test_stamped_and_attested_is_the_warning_marker(self):
        self.assertEqual(gs._gate_marker("2026-01-01", {"reason": "x"}), "⚠")

    def test_stamped_only_is_the_check_marker(self):
        self.assertEqual(gs._gate_marker("2026-01-01", None), "✓")

    def test_neither_is_the_cross_marker(self):
        self.assertEqual(gs._gate_marker(None, None), "✗")


class CliSkillGatedGuardTest(unittest.TestCase):
    """record-gate.py surfaces the store's refusal instead of recording."""

    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")
        run_cli(["--init", "small-medium"], self.repo, self.gp)

    def test_refusal_names_every_blocked_gate(self):
        cmd = (
            "record-gate.py --record simplify && record-gate.py --record grumpy-review"
        )
        r = run_hook(
            BLOCK, {"tool_name": "Bash", "tool_input": {"command": cmd}}, HERE, "/nope"
        )
        self.assertEqual(r.returncode, 2)
        # Denials carry the reason in the documented stdout payload; stderr
        # is the same text as prose, not a JSON blob for the agent to read.
        reason = stdout_json(self, r)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("simplify", reason)
        self.assertIn("grumpy-review", reason)

    def test_monitor_tool_is_checked_like_bash(self):
        # Claude Code's Monitor runs a shell command outside the Bash matcher.
        cmd = "record-gate.py --record grumpy-review"
        r = run_hook(
            BLOCK,
            {"tool_name": "Monitor", "tool_input": {"command": cmd}},
            HERE,
            "/nope",
        )
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_refuses_every_skill_gated_gate(self):
        for g in gs.SKILL_FOR_GATE:
            r = run_cli(["--record", g], self.repo, self.gp)
            self.assertEqual(r.returncode, 1, g)
            self.assertIn("skill-gated", r.stderr.decode())
            self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get(g), g)

    def test_refuses_quoted_and_expanded_forms(self):
        # Real shells: the quoting and expansion that slipped past a raw-string
        # hook are gone by the time argv arrives, so the refusal has to come
        # from the store — assert on the message, not just the exit code.
        env = dict(os.environ, SDLC_GATES_PATH=self.gp, GATE="simplify")
        for cmd in (
            f'python3 "{RECORD}" --record "simplify"',
            f"python3 '{RECORD}' --record 'simplify'",
            f'python3 "{RECORD}" --record "$GATE"',
            f"bash -c 'python3 \"{RECORD}\" --record simplify'",
        ):
            r = subprocess.run(
                ["bash", "-c", cmd], capture_output=True, cwd=self.repo, env=env
            )
            self.assertEqual(r.returncode, 1, cmd)
            self.assertIn("skill-gated", r.stderr.decode(), cmd)
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))

    def test_inline_python_cannot_record(self):
        # the form the Bash hook cannot see at all: it returns [] for python -c
        env = dict(os.environ, SDLC_GATES_PATH=self.gp, PYTHONPATH=SCRIPTS)
        r = subprocess.run(
            [
                "python3",
                "-c",
                "import gate_store as gs, os;"
                "gs.update_store(os.environ['SDLC_GATES_PATH'],"
                " lambda d: gs.record_gate(d, 'feat/x', 'simplify'))",
            ],
            capture_output=True,
            cwd=self.repo,
            env=env,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("skill-gated", r.stderr.decode())
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))

    def test_still_records_bash_gates(self):
        for g in gs.BASH_GATES:
            r = run_cli(["--record", g], self.repo, self.gp)
            self.assertEqual(r.returncode, 0, g)
            self.assertTrue(read_json(self.gp)["feat/x"]["gates"][g], g)

    def test_auto_record_hook_still_works(self):
        # the auto-record hook is the one authorized caller
        run_hook(
            AUTO,
            {"tool_name": "Skill", "tool_input": {"skill": "grumpy:simplify"}},
            self.repo,
            self.gp,
        )
        self.assertTrue(read_json(self.gp)["feat/x"]["gates"]["simplify"])


class CliAttestTest(unittest.TestCase):
    """record-gate.py --attest: the CLI surface for the reasoned bypass."""

    def setUp(self):
        self.repo = make_repo()
        self.gp = os.path.join(self.repo, ".claude", "data", "gates.json")
        run_cli(["--init", "small-medium"], self.repo, self.gp)

    def test_attests_with_a_reason(self):
        r = run_cli(
            [
                "--attest",
                "simplify",
                "--reason",
                "Skill tool returned cached instructions",
            ],
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        data = read_json(self.gp)
        self.assertTrue(data["feat/x"]["gates"]["simplify"])
        self.assertEqual(
            data["feat/x"]["attestations"]["simplify"]["reason"],
            "Skill tool returned cached instructions",
        )

    def test_refuses_without_a_reason(self):
        r = run_cli(["--attest", "simplify"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))

    def test_attesting_a_mutating_gate_surfaces_the_clear_in_remaining(self):
        # End-to-end through the actual subprocess, not an in-memory dict:
        # attest_gate's invalidation must be visible in the CLI's own
        # user-facing "Remaining: ..." line, the same way a hook-recorded
        # invalidation is visible in --status.
        for g in ("tests", "lint", "typecheck"):
            run_cli(["--record", g], self.repo, self.gp)
        r = run_cli(
            ["--attest", "simplify", "--reason", "cache hit, re-ran manually"],
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        out = r.stderr.decode()
        self.assertIn("Remaining:", out)
        for g in ("tests", "lint", "typecheck"):
            self.assertIn(g, out)
        gates = read_json(self.gp)["feat/x"]["gates"]
        self.assertNotIn("tests", gates)
        self.assertNotIn("lint", gates)
        self.assertNotIn("typecheck", gates)

    def test_reason_flag_rejected_outside_attest(self):
        r = run_cli(["--record", "tests", "--reason", "nope"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("--reason is only valid with --attest", r.stderr.decode())

    def test_not_blocked_by_the_direct_record_guard(self):
        # --attest is the sanctioned exception, not the spelling block-direct
        # exists to catch — it must sail through unblocked.
        r = run_hook(
            BLOCK,
            {
                "tool_name": "Bash",
                "tool_input": {
                    "command": f'python3 "{RECORD}" --attest simplify --reason because'
                },
            },
            self.repo,
            self.gp,
        )
        self.assertEqual(r.returncode, 0)

    def test_refuses_a_bash_gate(self):
        r = run_cli(["--attest", "tests", "--reason", "because"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("record it directly", r.stderr.decode())

    def test_refuses_an_empty_string_reason(self):
        # Distinct from the flag being omitted entirely: this is a present
        # but blank `--reason ""`, exercised through the CLI rather than only
        # at the store level.
        r = run_cli(["--attest", "simplify", "--reason", ""], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))

    def test_refuses_a_gate_not_required_by_the_tier(self):
        run_cli(["--init", "tiny"], self.repo, self.gp)
        r = run_cli(["--attest", "simplify", "--reason", "because"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(read_json(self.gp)["feat/x"]["gates"].get("simplify"))

    def test_combined_with_init_is_rejected_not_silently_dropped(self):
        # --init wins as `rest[0]` and would otherwise silently swallow the
        # trailing --attest <gate> as unused positionals — exit 0, no
        # attestation, no error. Must be a hard refusal instead.
        r = run_cli(
            ["--init", "small-medium", "--attest", "simplify"], self.repo, self.gp
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not combine", r.stderr.decode())

    def test_combined_with_record_is_rejected_not_silently_dropped(self):
        r = run_cli(["--record", "tests", "--attest", "simplify"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not combine", r.stderr.decode())

    def test_refuses_to_overwrite_an_already_recorded_gate(self):
        seed_gate(self.gp, "feat/x", "simplify")
        r = run_cli(["--attest", "simplify", "--reason", "because"], self.repo, self.gp)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(read_json(self.gp)["feat/x"].get("attestations", {}), {})


class BlockAutoRecordDrivingTest(unittest.TestCase):
    def hook(self, cmd):
        return run_hook(
            BLOCK, {"tool_name": "Bash", "tool_input": {"command": cmd}}, HERE, "/nope"
        )

    def test_blocks_driving_the_auto_record_hook_by_hand(self):
        # the authorized recorder is a script on disk; hand-feeding it a forged
        # payload records a gate whose skill never ran
        for cmd in (
            "echo '{}' | python3 auto-record-skill-gate.py",
            'printf "%s" "$P" | python3 plugins/sdlc/scripts/auto-record-skill-gate.py',
            "bash -c 'python3 auto-record-skill-gate.py < payload.json'",
        ):
            r = self.hook(cmd)
            self.assertEqual(r.returncode, 2, cmd)
            self.assertIn(
                "auto-record",
                stdout_json(self, r)["hookSpecificOutput"]["permissionDecisionReason"],
            )

    def test_allows_mentioning_it_in_a_string(self):
        r = self.hook('echo "see auto-record-skill-gate.py for the hook"')
        self.assertEqual(r.returncode, 0)


class AutoRecordAmbiguityTest(unittest.TestCase):
    def test_two_pending_cycles_records_nothing(self):
        # a gate stamped on the wrong branch cannot be corrected — skill-gated
        # gates have no manual --record — so guessing is worse than skipping
        data = {}
        gs.init_gates(data, "feat/a", "small-medium")
        gs.init_gates(data, "feat/b", "small-medium")
        res = auto.handle_skill_completion(
            "grumpy:review",
            data,
            branch="feat/c",
            active_branches={"feat/a", "feat/b", "feat/c"},
        )
        self.assertFalse(res["recorded"])
        self.assertEqual(data["feat/a"]["gates"], {})
        self.assertEqual(data["feat/b"]["gates"], {})

    def test_ambiguous_skip_is_surfaced_to_the_agent(self):
        # PostToolUse stderr only reaches the model on exit 2. A skip the caller
        # expected to be a record has to use it, or the gate silently doesn't
        # happen; "no cycle anywhere" is the opt-out and must stay quiet.
        repo = make_repo(branch="feat/c")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        for b in ("feat/a", "feat/b"):
            wt = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, wt, ignore_errors=True)
            git(repo, "worktree", "add", "-q", "-b", b, wt)
            run_cli(["--init", "small-medium", "--branch", b], repo, gp)

        payload = {"tool_name": "Skill", "tool_input": {"skill": "grumpy:review"}}
        r = run_hook(AUTO, payload, repo, gp)  # two live candidates, none ours
        self.assertEqual(r.returncode, 2, r.stderr)
        err = r.stderr.decode().lower()
        self.assertIn("refusing", err)
        self.assertIn("feat/a", err)
        self.assertIn("feat/b", err)
        store = read_json(gp)
        self.assertEqual(store["feat/a"]["gates"], {})
        self.assertEqual(store["feat/b"]["gates"], {})

    def test_no_cycle_anywhere_stays_quiet(self):
        # the opt-out path: nagging here would fire on every skill run in every
        # ungated repo
        repo = make_repo(branch="feat/quiet")
        gp = os.path.join(repo, ".claude", "data", "gates.json")
        r = run_hook(
            AUTO,
            {"tool_name": "Skill", "tool_input": {"skill": "grumpy:review"}},
            repo,
            gp,
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_tiny_cycle_is_not_a_candidate(self):
        # `tiny` never requires grumpy-review, so a sibling tiny cycle must not
        # count as pending — it used to both mask the real target and collect a
        # gate its tier doesn't want
        data = {}
        gs.init_gates(data, "feat/a", "small-medium")
        gs.init_gates(data, "feat/b", "tiny")
        res = auto.handle_skill_completion(
            "grumpy:review",
            data,
            branch="feat/c",
            active_branches={"feat/a", "feat/b", "feat/c"},
        )
        self.assertTrue(res["recorded"])
        self.assertEqual(res["target"], "feat/a")
        self.assertEqual(data["feat/b"]["gates"], {})

    def test_tiny_cycle_does_not_collect_skill_gates(self):
        data = {}
        gs.init_gates(data, "feat/x", "tiny")
        for skill in ("grumpy:review", "grumpy:simplify", "grumpy:imagine"):
            self.assertIsNone(gs.determine_gate(skill, data["feat/x"]), skill)
        res = auto.handle_skill_completion(
            "grumpy:review", data, branch="feat/x", active_branches={"feat/x"}
        )
        self.assertFalse(res["recorded"])
        self.assertEqual(data["feat/x"]["gates"], {})

    def test_one_pending_cycle_still_records(self):
        data = {}
        gs.init_gates(data, "feat/a", "small-medium")
        res = auto.handle_skill_completion(
            "grumpy:review", data, branch="feat/c", active_branches={"feat/a", "feat/c"}
        )
        self.assertTrue(res["recorded"])
        self.assertEqual(res["target"], "feat/a")

    def test_detached_head_falls_back_to_the_one_pending_cycle(self):
        # The anchor checkout of a worktree-based session sits on detached
        # HEAD by design (git worktree add's normal shape) — that must not
        # block the cross-worktree fallback that exists precisely for "can't
        # detect branch from cwd". Issue #5.
        data = {}
        gs.init_gates(data, "feat/a", "small-medium")
        res = auto.handle_skill_completion(
            "grumpy:review", data, branch="HEAD", active_branches={"feat/a"}
        )
        self.assertTrue(res["recorded"])
        self.assertEqual(res["target"], "feat/a")

    def test_detached_head_with_no_cycles_stays_quiet(self):
        # Existing behavior preserved: routine mid-rebase, nothing lost.
        data = {}
        res = auto.handle_skill_completion(
            "grumpy:review", data, branch="HEAD", active_branches=set()
        )
        self.assertFalse(res["recorded"])
        self.assertFalse(res.get("surprising"))
        self.assertIn("detached HEAD", res["reason"])

    def test_detached_head_with_ambiguous_cycles_surfaces(self):
        # Two live candidates, still on detached HEAD: refuse to guess, same
        # as the named-branch case — and say so loudly, since this WAS a
        # cycle we declined to pick.
        data = {}
        gs.init_gates(data, "feat/a", "small-medium")
        gs.init_gates(data, "feat/b", "small-medium")
        res = auto.handle_skill_completion(
            "grumpy:review",
            data,
            branch="HEAD",
            active_branches={"feat/a", "feat/b"},
        )
        self.assertFalse(res["recorded"])
        self.assertTrue(res["surprising"])
        self.assertIn("detached HEAD", res["reason"])
        self.assertEqual(data["feat/a"]["gates"], {})
        self.assertEqual(data["feat/b"]["gates"], {})

    def test_unrouted_worktree_list_failure_fails_closed_and_names_the_branch(self):
        # Distinct from test_routed_stamp_fails_closed_when_worktree_list_fails:
        # that one covers the routed early-return path. This is the ordinary
        # unrouted lookup — the ordinary `where` f-string this diff's fix
        # touches — which had no active_branches=None coverage at all before.
        data = {}
        gs.init_gates(data, "feat/a", "small-medium")
        res = auto.handle_skill_completion(
            "grumpy:review",
            data,
            branch="feat/b",
            active_branches=None,
        )
        self.assertFalse(res["recorded"])
        self.assertTrue(res["surprising"])
        self.assertIn('branch "feat/b"', res["reason"])
        self.assertIn("git worktree list", res["reason"])
        self.assertEqual(data["feat/a"]["gates"], {})


class PortableStateRootTest(unittest.TestCase):
    def test_default_store_prefers_neutral_sharpen_data(self):
        repo = make_repo(branch="feat/a")
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        self.assertEqual(
            gs.default_store_path(repo),
            os.path.realpath(os.path.join(repo, ".sharpen", "data", "gates.json")),
        )

    def test_legacy_fallback_is_per_file(self):
        repo = make_repo(branch="feat/a")
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        legacy_dir = os.path.join(repo, ".claude", "data")
        os.makedirs(legacy_dir)
        legacy = os.path.join(legacy_dir, "gates.json")
        neutral = os.path.join(repo, ".sharpen", "data", "gates.json")

        # A legacy directory created for unrelated state must not redirect a
        # new gates file away from the neutral location.
        self.assertEqual(gs.default_store_path(repo), os.path.realpath(neutral))

        with open(legacy, "w", encoding="utf-8") as f:
            json.dump({}, f)
        self.assertEqual(gs.default_store_path(repo), os.path.realpath(legacy))

        os.makedirs(os.path.dirname(neutral), exist_ok=True)
        with open(neutral, "w", encoding="utf-8") as f:
            json.dump({}, f)
        self.assertEqual(gs.default_store_path(repo), os.path.realpath(neutral))


class StoreHousekeepingTest(unittest.TestCase):
    def test_fallback_store_honors_the_caller_cwd(self):
        # callers pass the workdir they resolved out of the command; using the
        # process cwd instead splits recorder from enforcer
        with tempfile.TemporaryDirectory() as tmp:
            got = subprocess.run(
                [
                    "python3",
                    "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); "
                    "import gate_store as gs; "
                    "print(gs.default_store_path(cwd=sys.argv[2]))",
                    SCRIPTS,
                    tmp,
                ],
                capture_output=True,
                cwd=HERE,
                env=clean_env(),
            )
            path = got.stdout.decode().strip()
            self.assertTrue(
                path.startswith(os.path.realpath(tmp)), f"{path} not under {tmp}"
            )

    def test_update_store_sweeps_only_its_own_stale_temps(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gates.json")
            stale = os.path.join(tmp, gs._TMP_PREFIX + "orphan.tmp")
            fresh = os.path.join(tmp, gs._TMP_PREFIX + "live.tmp")
            someone_elses = os.path.join(tmp, "other-tool.tmp")
            for f in (stale, fresh, someone_elses):
                open(f, "w").close()
            for f in (stale, someone_elses):
                os.utime(f, (0, 0))  # older than the sweep cutoff
            gs.update_store(path, lambda d: gs.init_gates(d, "feat/x", "tiny"))
            self.assertFalse(os.path.exists(stale), "stale temp not swept")
            self.assertTrue(os.path.exists(fresh), "live temp must be left alone")
            self.assertTrue(
                os.path.exists(someone_elses),
                ".claude/data is shared — only our own prefix may be swept",
            )


class RouteStoreTest(unittest.TestCase):
    """Pure store-level routing logic — no git, no subprocesses."""

    def setUp(self):
        self.d = {}
        gs.init_gates(self.d, "feat/a", "small-medium")
        gs.init_gates(self.d, "feat/b", "small-medium")

    def test_set_and_resolve(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertEqual(gs.routed_branch(self.d, "/wt/b")[0], "feat/a")

    def test_route_is_one_to_one_per_source(self):
        # A source worktree drives exactly one branch; re-routing moves it
        # rather than leaving two cycles both claiming the same driver.
        gs.set_route(self.d, "feat/a", "/wt/b")
        gs.set_route(self.d, "feat/b", "/wt/b")
        self.assertNotIn(gs.ROUTE_KEY, self.d["feat/a"])
        self.assertEqual(gs.routed_branch(self.d, "/wt/b")[0], "feat/b")

    def test_two_sources_may_drive_one_branch(self):
        # With a scalar route the second driver silently evicted the first, whose
        # gates then fell back to its own branch — the very misroute this closes.
        gs.set_route(self.d, "feat/a", "/wt/x")
        gs.set_route(self.d, "feat/a", "/wt/y")
        self.assertEqual(gs.routed_branch(self.d, "/wt/x")[0], "feat/a")
        self.assertEqual(gs.routed_branch(self.d, "/wt/y")[0], "feat/a")

    def test_clearing_one_source_leaves_the_other(self):
        gs.set_route(self.d, "feat/a", "/wt/x")
        gs.set_route(self.d, "feat/a", "/wt/y")
        gs.clear_route(self.d, "/wt/x")
        self.assertIsNone(gs.routed_branch(self.d, "/wt/x"))
        self.assertEqual(gs.routed_branch(self.d, "/wt/y")[0], "feat/a")

    def test_last_source_removes_the_key_entirely(self):
        # An unrouted cycle must be byte-identical to a never-routed one, or
        # update_store's change detection starts rewriting the store for nothing.
        gs.set_route(self.d, "feat/a", "/wt/x")
        gs.clear_route(self.d, "/wt/x")
        self.assertNotIn(gs.ROUTE_KEY, self.d["feat/a"])

    def test_re_routing_the_same_source_does_not_duplicate_it(self):
        gs.set_route(self.d, "feat/a", "/wt/x")
        gs.set_route(self.d, "feat/a", "/wt/x")
        self.assertEqual(self.d["feat/a"][gs.ROUTE_KEY], ["/wt/x"])

    def test_scalar_route_from_an_older_store_still_resolves(self):
        self.d["feat/a"][gs.ROUTE_KEY] = "/wt/x"  # pre-list on-disk shape
        self.assertEqual(gs.routed_branch(self.d, "/wt/x")[0], "feat/a")
        self.assertEqual(gs.clear_route(self.d, "/wt/x"), ["feat/a"])

    def test_distinct_sources_route_independently(self):
        gs.set_route(self.d, "feat/a", "/wt/x")
        gs.set_route(self.d, "feat/b", "/wt/y")
        self.assertEqual(gs.routed_branch(self.d, "/wt/x")[0], "feat/a")
        self.assertEqual(gs.routed_branch(self.d, "/wt/y")[0], "feat/b")

    def test_unknown_source_and_none_resolve_to_nothing(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertIsNone(gs.routed_branch(self.d, "/wt/other"))
        self.assertIsNone(gs.routed_branch(self.d, None))

    def test_route_mismatch_reports_the_other_branch(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertEqual(gs.route_mismatch(self.d, "/wt/b", "feat/b"), "feat/a")

    def test_route_mismatch_is_none_when_routed_to_the_asked_branch(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertIsNone(gs.route_mismatch(self.d, "/wt/b", "feat/a"))

    def test_route_mismatch_is_none_when_not_routed_at_all(self):
        self.assertIsNone(gs.route_mismatch(self.d, "/wt/nowhere", "feat/a"))

    def test_route_mismatch_note_names_branch_and_unroute(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        note = gs.route_mismatch_note(self.d, "/wt/b", "feat/b")
        self.assertIn("feat/a", note)
        self.assertIn("--unroute", note)

    def test_route_mismatch_note_is_none_when_routed_to_the_asked_branch(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertIsNone(gs.route_mismatch_note(self.d, "/wt/b", "feat/a"))

    def test_has_any_route_false_on_an_unrouted_store(self):
        self.assertFalse(gs.has_any_route(self.d))

    def test_has_any_route_true_once_any_branch_is_routed(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertTrue(gs.has_any_route(self.d))

    def test_route_survives_reinit(self):
        # --init doubles as the post-gate reset. Losing the route there would
        # silently unhook the driving worktree halfway through the chain.
        gs.set_route(self.d, "feat/a", "/wt/b")
        gs.record_gate(self.d, "feat/a", "tests")
        gs.init_gates(self.d, "feat/a", "small-medium")
        self.assertEqual(gs.route_sources(self.d["feat/a"]), ["/wt/b"])
        self.assertEqual(self.d["feat/a"]["gates"], {})  # timestamps still cleared

    def test_clear_route_reports_branches(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertEqual(gs.clear_route(self.d, "/wt/b"), ["feat/a"])
        self.assertEqual(gs.clear_route(self.d, "/wt/b"), [])

    def test_route_to_missing_cycle_rejected(self):
        with self.assertRaises(ValueError):
            gs.set_route(self.d, "feat/nope", "/wt/b")

    def test_reinit_over_a_corrupt_entry_does_not_raise(self):
        # A non-dict under a branch key would make the route-preserving read
        # raise AttributeError, which none of the CLI's handlers catch.
        gs.init_gates({"feat/x": "not-a-dict"}, "feat/x", "tiny")

    def test_trunk_is_never_a_route_target(self):
        # Unreachable via init_gates, but a hand-edited store must not be able
        # to aim the auto-recorder at the trunk.
        for trunk in ("main", "master"):
            d = {trunk: {"tier": "tiny", "gates": {}, gs.ROUTE_KEY: ["/wt/b"]}}
            self.assertIsNone(gs.routed_branch(d, "/wt/b"))

    def test_route_sources_tolerates_garbage(self):
        for junk in (None, "x", 3, {"a": 1}, [], [1, "/wt/x"]):
            self.assertNotIn(None, gs.route_sources({gs.ROUTE_KEY: junk}))
        self.assertEqual(gs.route_sources({gs.ROUTE_KEY: [1, "/wt/x"]}), ["/wt/x"])
        self.assertEqual(gs.route_sources("not-a-dict"), [])

    def test_status_shows_route(self):
        gs.set_route(self.d, "feat/a", "/wt/b")
        self.assertIn(
            "Driven from: /wt/b", gs.format_status(self.d["feat/a"], "feat/a")
        )


class CrossWorktreeRoutingTest(unittest.TestCase):
    """`/sdlc:gate --worktree A` driven from session B.

    Layout mirrors the real thing: a main checkout on feat/a, plus TWO linked
    worktrees (feat/b, feat/c). Skills always run in B's cwd; the gates must
    land on A's branch anyway."""

    def setUp(self):
        self.main = make_repo(branch="feat/a")
        self._parent = tempfile.mkdtemp()
        self.wt_b = os.path.join(self._parent, "wt-b")
        self.wt_c = os.path.join(self._parent, "wt-c")
        git(self.main, "worktree", "add", "-b", "feat/b", self.wt_b)
        git(self.main, "worktree", "add", "-b", "feat/c", self.wt_c)
        self.gp = os.path.join(self.main, ".claude", "data", "gates.json")

    def tearDown(self):
        for wt in (self.wt_b, self.wt_c):
            if not wt:
                continue
            subprocess.run(
                ["git", "-C", self.main, "worktree", "remove", "-f", wt],
                capture_output=True,
            )
        for d in (self._parent, self.main):
            shutil.rmtree(d, ignore_errors=True)

    def cli(self, args, cwd):
        return run_cli(args, cwd, self.gp)

    def skill(self, name, cwd, payload_cwd=None):
        payload = {"tool_name": "Skill", "tool_input": {"skill": name}}
        if payload_cwd:
            payload["cwd"] = payload_cwd
        return run_hook(AUTO, payload, cwd, self.gp)

    def gates(self, branch):
        return read_json(self.gp).get(branch, {}).get("gates", {})

    def enforce(self, cmd, cwd):
        return run_hook(
            ENFORCE, {"tool_name": "Bash", "tool_input": {"command": cmd}}, cwd, self.gp
        )

    def init_routed(self, target, cwd, tier="small-medium"):
        r = self.cli(["--init", tier, "--branch", target, "--route-from", cwd], cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_skill_gate_lands_on_target_not_driving_worktree(self):
        # THE BUG: B drives A's cycle; the skill runs in B; without a route the
        # gate was stamped on B's own branch.
        self.init_routed("feat/c", self.wt_b)
        r = self.skill("grumpy:review", self.wt_b)
        # The write landed away from this worktree's own branch — irreversible
        # (no manual --record for skill gates), so it surfaces (exit 2).
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("grumpy-review", self.gates("feat/c"))
        self.assertNotIn("feat/b", read_json(self.gp))

    def test_detached_head_anchor_falls_back_to_the_one_pending_worktree_cycle(self):
        # Issue #5, end to end with real git: the anchor checkout of a
        # worktree-based session sits on detached HEAD by design (`git
        # worktree add`'s normal shape). That must not block the
        # cross-worktree fallback that exists precisely for "can't detect
        # branch from cwd" — only one other checked-out branch (feat/b) has
        # a pending cycle, so it's unambiguous.
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        git(self.main, "checkout", "-q", "--detach")
        r = self.skill("grumpy:review", self.main)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("grumpy-review", self.gates("feat/b"))

    def test_status_names_the_branch_this_worktree_actually_routes_to(self):
        # Before this, --status from the DRIVING worktree only showed that
        # worktree's own (often nonexistent) local cycle — the only way to
        # learn "you're routing away" was --unroute's output or inference.
        self.init_routed("feat/c", self.wt_b)
        r = self.cli(["--status", "--branch", "feat/b"], self.wt_b)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.decode()
        self.assertIn("feat/c", out)
        self.assertIn("--unroute", out)

    def test_status_says_nothing_about_routing_when_there_is_none(self):
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        r = self.cli(["--status", "--branch", "feat/b"], self.wt_b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--unroute", r.stdout.decode())

    def test_route_wins_over_the_driving_worktrees_own_cycle(self):
        # Consequence 1: B has its own cycle, so the old code confidently
        # stamped there. The explicit route must outrank it.
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        self.init_routed("feat/c", self.wt_b)
        self.skill("grumpy:review", self.wt_b)
        self.assertIn("grumpy-review", self.gates("feat/c"))
        self.assertEqual(self.gates("feat/b"), {})

    def test_two_live_worktrees_no_longer_ambiguous(self):
        # Consequence 2: with feat/b AND feat/c both checked out and both
        # holding cycles, find_active_cycle refused to guess and --worktree
        # stopped working. The route makes it deterministic.
        self.cli(["--init", "small-medium", "--branch", "feat/c"], self.wt_c)
        self.init_routed("feat/a", self.wt_b)
        r = self.skill("grumpy:review", self.wt_b)
        self.assertEqual(r.returncode, 2, r.stderr)  # cross-worktree write, surfaces
        self.assertIn("grumpy-review", self.gates("feat/a"))
        self.assertEqual(self.gates("feat/c"), {})

    def test_full_skill_chain_lands_on_target(self):
        self.init_routed("feat/c", self.wt_b)
        for skill in (
            "grumpy:simplify",
            "grumpy:review",
            "grumpy:fix",
            "grumpy:imagine",
        ):
            self.skill(skill, self.wt_b)
        self.assertEqual(
            set(self.gates("feat/c")),
            {"simplify", "grumpy-review", "grumpy-fix-post-review", "grumpy-imagine"},
        )

    def test_route_survives_the_post_gate_reset(self):
        self.init_routed("feat/c", self.wt_b)
        self.skill("grumpy:review", self.wt_b)
        # post-gate code change -> reset, this time WITHOUT re-passing the flag
        self.cli(["--init", "small-medium", "--branch", "feat/c"], self.wt_b)
        self.assertEqual(self.gates("feat/c"), {})
        self.skill("grumpy:review", self.wt_b)
        self.assertIn("grumpy-review", self.gates("feat/c"))

    def test_unroute_returns_gates_to_the_local_branch(self):
        self.init_routed("feat/c", self.wt_b)
        r = self.cli(["--unroute"], self.wt_b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("feat/c", r.stderr.decode())
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        self.skill("grumpy:review", self.wt_b)
        self.assertIn("grumpy-review", self.gates("feat/b"))
        self.assertEqual(self.gates("feat/c"), {})

    def test_dropping_a_route_says_so(self):
        # Revoking moves where this worktree's gates land. Doing that in silence
        # is the failure this channel exists to stop — a live walkthrough put a
        # gate on a different branch than the previous one with no output.
        self.init_routed("feat/c", self.wt_b)
        r = self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        self.assertIn("no longer drives", r.stderr.decode())
        self.assertIn("feat/c", r.stderr.decode())

    def test_reinit_of_a_routed_target_does_not_claim_a_drop(self):
        # The post-gate reset re-establishes the same route; saying "no longer
        # drives feat/c" there would be a lie.
        self.init_routed("feat/c", self.wt_b)
        r = self.init_routed("feat/c", self.wt_b)
        self.assertNotIn("no longer drives", r.stderr.decode())

    def test_init_for_own_branch_drops_a_stale_route(self):
        # B finishes driving C, then starts gating itself. Without this the
        # stale route would keep redirecting B's own skill gates to feat/c.
        self.init_routed("feat/c", self.wt_b)
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        self.skill("grumpy:review", self.wt_b)
        self.assertIn("grumpy-review", self.gates("feat/b"))
        self.assertEqual(self.gates("feat/c"), {})

    def test_unroute_with_no_route_is_a_clean_noop(self):
        r = self.cli(["--unroute"], self.wt_b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not driving", r.stderr.decode())
        # and it does not conjure a store, which would look like an opted-in
        # repo to every hook that reads one
        self.assertFalse(os.path.exists(self.gp))

    def test_self_route_is_not_stored(self):
        # Routing a worktree to the branch it already has checked out buys
        # nothing and would go stale on the next branch switch.
        self.init_routed("feat/b", self.wt_b)
        self.assertNotIn(gs.ROUTE_KEY, read_json(self.gp)["feat/b"])

    def test_routed_branch_with_no_pending_gate_does_not_fall_back(self):
        # A route that yields nothing must report that, NOT quietly stamp the
        # local branch — silent misrouting is the whole bug.
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        self.init_routed("feat/c", self.wt_b)
        self.skill("grumpy:review", self.wt_b)
        r = self.skill("grumpy:review", self.wt_b)  # already recorded on feat/c
        # This is the steady state of a routed cycle that already finished —
        # nothing was lost, and it recurs on every later skill run until
        # --unroute. Interrupting here forever is the permanent nag this axis
        # exists to remove, so it stays quiet (exit 0).
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.gates("feat/b"), {})
        self.assertIn("feat/c", r.stderr.decode())

    def test_stale_route_to_a_deleted_branch_does_not_stamp(self):
        # The route never checks its target is still checked out, unlike the
        # heuristic cross-worktree path (which takes active_branches). After
        # `git worktree remove` + `git branch -D`, a stamp must not land on a
        # branch that no longer exists anywhere.
        self.init_routed("feat/c", self.wt_b)
        git(self.main, "worktree", "remove", "-f", self.wt_c)
        git(self.main, "branch", "-D", "feat/c")
        r = self.skill("grumpy:review", self.wt_b)
        self.assertEqual(r.returncode, 2, r.stderr)
        err = r.stderr.decode().lower()
        self.assertIn("feat/c", err)
        self.assertIn("--unroute", err)
        self.assertEqual(self.gates("feat/c"), {})  # stale target: not stamped
        self.assertEqual(self.gates("feat/b"), {})  # no silent fallback either
        # wt_c is gone; don't let tearDown try to remove it again.
        self.wt_c = None

    def test_routed_stamp_fails_closed_when_worktree_list_fails(self):
        # active_branches=None means `git worktree list` itself failed, not
        # that the target is confirmed gone. The routed path must not treat
        # "couldn't check" as "must be fine" — same posture find_active_cycle
        # already takes for the heuristic path.
        data = {}
        gs.init_gates(data, "feat/c", "small-medium")
        gs.set_route(data, "feat/c", "/wt/b")
        res = auto.handle_skill_completion(
            "grumpy:review",
            data,
            branch="feat/b",
            active_branches=None,
            source_root="/wt/b",
        )
        self.assertFalse(res["recorded"])
        self.assertTrue(res.get("surprising"))
        self.assertEqual(data["feat/c"]["gates"], {})

    def test_already_recorded_routed_skip_stays_quiet_even_if_worktree_list_fails(self):
        # A routed cycle that's already finished needs no liveness check at
        # all — nothing is about to be written. A `git worktree list` hiccup
        # must not turn that steady-state no-op into a surprise; that would
        # reintroduce the renag-forever bug this diff removed, just triggered
        # by git flakiness instead of routing.
        data = {}
        gs.init_gates(data, "feat/c", "small-medium")
        gs.record_gate(data, "feat/c", "grumpy-review", authorized=True)
        gs.set_route(data, "feat/c", "/wt/b")
        res = auto.handle_skill_completion(
            "grumpy:review",
            data,
            branch="feat/b",
            active_branches=None,
            source_root="/wt/b",
        )
        self.assertFalse(res["recorded"])
        self.assertFalse(res.get("surprising"))

    def test_payload_cwd_overrides_process_cwd(self):
        # The hook trusts the payload's cwd, so a session reporting B resolves
        # B's route even when the hook process itself was spawned elsewhere.
        self.init_routed("feat/c", self.wt_b)
        r = self.skill("grumpy:review", self.main, payload_cwd=self.wt_b)
        self.assertEqual(r.returncode, 2, r.stderr)  # cross-worktree write, surfaces
        self.assertIn("grumpy-review", self.gates("feat/c"))

    def test_driver_on_detached_head_still_routes(self):
        # The route is looked up before the branch is resolved, so what the
        # driving worktree has checked out — including nothing — is irrelevant
        # to which branch it drives. Unrouted, a detached HEAD gives up here.
        self.init_routed("feat/a", self.wt_b)
        git(self.wt_b, "checkout", "-q", "--detach")
        r = self.skill("grumpy:review", self.wt_b)
        self.assertEqual(r.returncode, 2, r.stderr)  # cross-worktree write, surfaces
        self.assertIn("grumpy-review", self.gates("feat/a"))

    def test_enforce_denial_names_the_route_starving_this_branch(self):
        # B's own branch (feat/b) is starved for gates because B is routing its
        # skill gates to feat/c instead. The denial for feat/b names that route
        # and --unroute, rather than just listing 8 missing gates with no
        # explanation of why they never landed.
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        self.init_routed("feat/c", self.wt_b)
        r = self.enforce("gh pr create --head feat/b", self.wt_b)
        self.assertEqual(r.returncode, 2, r.stderr)
        err = r.stderr.decode()
        self.assertIn("feat/c", err)
        self.assertIn("--unroute", err)

    def test_enforce_denial_says_nothing_about_a_route_when_there_is_none(self):
        # The route-naming line must be conditional on an actual route pointing
        # elsewhere — an unrouted worktree with missing gates gets the plain
        # denial, not a false "your gates are routed away" hint.
        self.cli(["--init", "small-medium", "--branch", "feat/b"], self.wt_b)
        r = self.enforce("gh pr create --head feat/b", self.wt_b)
        self.assertEqual(r.returncode, 2, r.stderr)
        err = r.stderr.decode()
        self.assertNotIn("--unroute", err)
        self.assertNotIn("routed", err.lower())

    def test_two_worktrees_driving_one_target_both_record(self):
        # B and C both gate A. Both their skill gates belong on A — and neither
        # may knock the other back onto its own branch.
        self.init_routed("feat/a", self.wt_b)
        self.init_routed("feat/a", self.wt_c)
        self.skill("grumpy:review", self.wt_b)
        self.skill("grumpy:simplify", self.wt_c)
        self.assertEqual(set(self.gates("feat/a")), {"grumpy-review", "simplify"})
        self.assertNotIn("feat/b", read_json(self.gp))
        self.assertNotIn("feat/c", read_json(self.gp))

    def test_unroute_by_one_driver_leaves_the_other_routed(self):
        self.init_routed("feat/a", self.wt_b)
        self.init_routed("feat/a", self.wt_c)
        self.cli(["--unroute"], self.wt_b)
        self.skill("grumpy:review", self.wt_c)
        self.assertIn("grumpy-review", self.gates("feat/a"))

    def test_bash_gates_still_use_branch_flag(self):
        # The manual half of --worktree keeps working unchanged alongside routing.
        self.init_routed("feat/c", self.wt_b, tier="tiny")
        for g in ("tests", "lint", "typecheck"):
            self.assertEqual(
                self.cli(["--record", g, "--branch", "feat/c"], self.wt_b).returncode, 0
            )
        self.assertEqual(set(self.gates("feat/c")), {"tests", "lint", "typecheck"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
