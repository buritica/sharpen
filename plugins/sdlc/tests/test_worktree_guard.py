#!/usr/bin/env python3
"""The opt-in worktree guard: `git config sharpen.requireWorktree true` makes
worktree-guard.py deny an agent's edits and commits in the main checkout. Every
case runs the real hook on a real repo, with the payload shape each host sends.
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"
)
GUARD = os.path.join(SCRIPTS, "worktree-guard.py")
KEY = "sharpen.requireWorktree"


class GuardRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = dict(
            os.environ, GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig")
        )
        self.repo = os.path.join(self.tmp, "repo")
        self.git("init", "-q", "-b", "main", self.repo, cwd=self.tmp)
        self.git("config", "--global", "user.email", "t@t")
        self.git("config", "--global", "user.name", "t")
        self.git("config", "--global", "protocol.file.allow", "always")
        self.write(".gitignore", "*.log\n.claude/worktrees/\n")
        self.write("src/app.py", "x = 1\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")
        self.git("config", KEY, "true")
        self.wt = os.path.join(self.repo, ".claude", "worktrees", "a")
        self.git("worktree", "add", "-q", "-b", "feature/a", self.wt)

    def git(self, *args, cwd=None):
        subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            env=self.env,
            check=True,
            capture_output=True,
        )

    def write(self, rel, text):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def hook(self, tool, tool_input, cwd=None, process_cwd=None):
        cwd = cwd or self.repo
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": cwd}
        return subprocess.run(
            [sys.executable, GUARD],
            input=json.dumps(payload),
            cwd=process_cwd or cwd,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def denied(self, *args, **kw):
        r = self.hook(*args, **kw)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("git worktree add", r.stderr)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return r.stderr

    def allowed(self, *args, **kw):
        r = self.hook(*args, **kw)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def noticed(self, command, **kw):
        r = self.hook("Bash", {"command": command}, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["systemMessage"]


class Edits(GuardRepo):
    def test_each_hosts_edit_shape_is_denied_in_the_main_checkout(self):
        app = os.path.join(self.repo, "src", "app.py")
        for tool, tool_input in (
            ("Edit", {"file_path": app}),
            ("Write", {"file_path": os.path.join(self.repo, "new", "dir", "f.py")}),
            ("NotebookEdit", {"notebook_path": app}),
            ("edit", {"filePath": app}),
            ("Write", {"path": "src/app.py"}),
        ):
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertIn(self.repo, self.denied(tool, tool_input))

    def test_apply_patch_is_judged_by_every_file_it_names(self):
        body = "*** Begin Patch\n*** Add File: x.log\n+a\n*** {}\n*** End Patch"
        for line in (
            "Update File: src/app.py",
            "Delete File: src/app.py",
            "Move to: src/b.py",
        ):
            for key in ("command", "patchText"):
                with self.subTest(line=line, key=key):
                    self.denied("apply_patch", {key: body.format(line)})
        self.allowed("apply_patch", {"command": body.format("Add File: y.log")})

    def test_a_linked_worktree_is_allowed(self):
        self.allowed("Edit", {"file_path": os.path.join(self.wt, "src", "app.py")})
        self.allowed("Write", {"path": "src/new.py"}, cwd=self.wt)
        # Codex: the hook starts in the main checkout, the payload names the worktree.
        patch = "*** Begin Patch\n*** Update File: src/app.py\n*** End Patch"
        self.allowed(
            "apply_patch", {"command": patch}, cwd=self.wt, process_cwd=self.repo
        )

    def test_the_main_checkout_is_denied_from_a_worktree_session(self):
        self.denied(
            "Edit", {"file_path": os.path.join(self.repo, "src/app.py")}, cwd=self.wt
        )

    def test_ignored_files_git_internals_and_outside_paths_are_allowed(self):
        for path in (
            os.path.join(self.repo, "out", "run.log"),
            os.path.join(self.repo, ".git", "info", "exclude"),
            os.path.join(self.tmp, "elsewhere", "f.py"),
        ):
            with self.subTest(path=path):
                self.allowed("Write", {"file_path": path})

    def test_a_tracked_file_matching_an_ignore_rule_is_denied(self):
        self.write("kept.log", "x\n")
        self.git("add", "-f", "kept.log")
        self.denied("Edit", {"file_path": os.path.join(self.repo, "kept.log")})

    def test_a_symlink_is_judged_by_its_target(self):
        link = os.path.join(self.tmp, "link.py")
        os.symlink(os.path.join(self.repo, "src", "app.py"), link)
        self.denied("Edit", {"file_path": link})

    def test_a_submodule_follows_the_repo_that_holds_it(self):
        lib = os.path.join(self.tmp, "lib")
        self.git("init", "-q", "-b", "main", lib, cwd=self.tmp)
        self.git("commit", "-q", "--allow-empty", "-m", "x", cwd=lib)
        for checkout in (self.repo, self.wt):
            self.git("submodule", "add", "-q", lib, "lib", cwd=checkout)
        self.denied("Write", {"file_path": os.path.join(self.repo, "lib", "f.py")})
        self.allowed("Write", {"file_path": os.path.join(self.wt, "lib", "f.py")})


class Commits(GuardRepo):
    def test_commits_in_the_main_checkout_are_denied_on_any_branch(self):
        self.denied("Bash", {"command": "git commit -m x"})
        self.git("checkout", "-q", "-b", "feature/b")
        self.denied("Bash", {"command": "git add . && git commit -m x"})
        self.denied("Bash", {"command": f"git -C {self.repo} commit"}, cwd=self.wt)
        self.denied("Bash", {"command": f"cd {self.repo} && git commit"}, cwd=self.wt)

    def test_commits_in_a_worktree_are_allowed(self):
        self.allowed("Bash", {"command": "git commit -m x"}, cwd=self.wt)
        self.allowed("Bash", {"command": f"cd {self.wt} && git commit -m x"})
        self.allowed(
            "Bash", {"command": "git commit"}, cwd=self.wt, process_cwd=self.repo
        )

    def test_every_cd_counts_from_where_the_last_one_left_off(self):
        for command in (
            f"cd {self.wt} && cd src && git commit",
            f"cd {self.wt} && (cd {self.repo} && true) && git commit",
            f"cd {self.wt} && git -C . commit",
            f"cd -P -- {self.wt} && git commit",
            f"pushd {self.wt} && git commit",
            f'cd {self.wt} && cd "$(git rev-parse --show-toplevel)" && git commit',
        ):
            with self.subTest(command=command):
                self.allowed("Bash", {"command": command})
        for command in (
            'cd "$(git rev-parse --show-toplevel)" && git commit',
            f"cd {self.repo}/src && cd ../src && git commit",
            f"(cd {self.wt} && true) && git commit",
            f"cd {self.wt} && git commit; cd {self.repo} && git commit",
            f"cd {self.wt} && cd $OLDPWD && cd {self.repo} && git commit",
        ):
            with self.subTest(command=command):
                self.denied("Bash", {"command": command})

    def test_a_directory_the_text_cannot_name_is_allowed_with_a_notice(self):
        for command in ('cd "$DIR" && git commit', "cd - && cd src && git commit"):
            with self.subTest(command=command):
                self.assertIn("which directory", self.noticed(command))
        self.allowed("Bash", {"command": 'cd "$DIR" && git commit'}, cwd=self.wt)
        self.git("config", KEY, "false")
        self.allowed("Bash", {"command": 'cd "$DIR" && git commit'})

    def test_a_worktree_that_is_gone_is_judged_where_the_shell_stays(self):
        gone = f"cd {self.wt}-gone\ngit add -A\ngit commit -m x"
        self.denied("Bash", {"command": gone})
        self.allowed("Bash", {"command": gone}, cwd=self.wt)
        self.allowed("Bash", {"command": "git init n && cd n && git commit"})

    def test_a_vanished_session_directory_is_named_in_the_notice(self):
        self.git("config", KEY, "maybe")
        said = self.noticed("git commit", cwd="/nope", process_cwd=self.repo)
        self.assertIn("'/nope' could not be", said)

    def test_the_message_fits_the_state_of_the_checkout(self):
        commit = {"command": "git commit"}
        self.assertNotIn("That checkout is on", self.denied("Bash", commit))
        self.git("checkout", "-q", "-b", "feature/b")
        self.assertIn("That checkout is on feature/b", self.denied("Bash", commit))
        self.write("src/app.py", "x = 2\n")
        self.git("commit", "-qam", "b")
        self.git("checkout", "-q", "main")
        self.write("src/app.py", "x = 3\n")
        self.git("commit", "-qam", "main")
        for doing in ("merge", "rebase", "cherry-pick"):
            with (
                self.subTest(doing=doing),
                contextlib.suppress(subprocess.CalledProcessError),
            ):
                self.git(doing, "feature/b")
            self.assertIn(f"`git {doing} --abort`", self.denied("Bash", commit))
            self.git(doing, "--abort")

    def test_the_commands_in_the_message_work(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("remote", "add", "origin", self.repo)
        said = self.denied("Bash", {"command": "git commit"})
        script = "".join(x + "\n" for x in said.splitlines() if x.startswith("  "))
        script = script.replace("<prefix>/<name>", "fix/n").replace("<name>", "n")
        subprocess.run(
            ["sh", "-ec", script],
            cwd=self.tmp,
            env=self.env,
            check=True,
            capture_output=True,
        )
        new = os.path.join(self.repo, ".claude", "worktrees", "n", "src", "app.py")
        self.assertTrue(os.path.exists(new))
        self.allowed("Edit", {"file_path": new})

    def test_monitor_runs_shell_commands_too(self):
        self.denied("Monitor", {"command": "git commit -m x"})

    def test_a_directory_that_cannot_be_entered_is_named_in_the_denial(self):
        tool_input = {"command": "git commit", "workdir": "/nope"}
        self.assertIn("'/nope' could not be", self.denied("Bash", tool_input))

    def test_a_worktree_the_same_command_creates_is_allowed(self):
        self.allowed(
            "Bash",
            {"command": "git worktree add ../new && cd ../new && git commit -m x"},
        )

    def test_other_shell_commands_are_allowed(self):
        self.allowed("Bash", {"command": "git log --grep commit; echo git commit"})


class Setting(GuardRepo):
    def test_off_and_unset_allow(self):
        edit = {"file_path": os.path.join(self.repo, "src", "app.py")}
        self.git("config", KEY, "false")
        self.allowed("Edit", edit)
        self.git("config", "--unset", KEY)
        self.allowed("Edit", edit)
        self.allowed("Bash", {"command": "git commit -m x"})

    def test_a_global_setting_covers_every_repo(self):
        self.git("config", "--unset", KEY)
        self.git("config", "--global", KEY, "true")
        self.denied("Bash", {"command": "git commit -m x"})

    def test_an_unreadable_setting_allows_and_says_so(self):
        self.git("config", KEY, "maybe")
        self.assertIn(KEY, self.noticed("git commit"))

    def test_a_repo_git_cannot_read_allows_and_says_so(self):
        with open(os.path.join(self.repo, ".git", "config"), "a") as f:
            f.write("[broken\n")
        self.assertIn("git can't read the repo", self.noticed("git commit"))

    def test_a_repo_with_no_commits_is_left_alone(self):
        self.git("config", "--global", KEY, "true")
        new = os.path.join(self.tmp, "new")
        self.git("init", "-q", new)
        self.allowed("Write", {"file_path": os.path.join(new, "f.py")})
        self.allowed("Bash", {"command": "git commit -m x"}, cwd=new)

    def test_hooks_json_runs_the_guard_on_every_tool_that_writes(self):
        with open(os.path.join(os.path.dirname(SCRIPTS), "hooks", "hooks.json")) as f:
            pre = json.load(f)["hooks"]["PreToolUse"]
        tools = ("Bash", "Monitor", "Write", "Edit", "NotebookEdit", "apply_patch")
        for name in (*tools, "Read"):
            runs = [
                h["command"]
                for group in pre
                if re.fullmatch(group["matcher"], name)
                for h in group["hooks"]
                if "worktree-guard.py" in h["command"]
            ]
            with self.subTest(tool=name):
                self.assertEqual(len(runs), int(name in tools))

    def test_a_malformed_payload_allows(self):
        for tool_input in (None, [], {"file_path": 3}, {"command": None}):
            with self.subTest(tool_input=tool_input):
                self.assertEqual(self.hook("Edit", tool_input).returncode, 0)

    def test_the_message_names_the_recorded_default_branch(self):
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git(
            "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"
        )
        self.assertIn("origin/trunk", self.denied("Bash", {"command": "git commit"}))

    def test_the_message_only_names_a_base_that_exists(self):
        commit = {"command": "git commit"}
        self.assertIn("<name> HEAD", self.denied("Bash", commit))
        self.assertNotIn("git fetch", self.denied("Bash", commit))
        self.git("update-ref", "refs/remotes/origin/master", "HEAD")
        said = self.denied("Bash", commit)
        self.assertIn("git fetch origin && ", said)
        self.assertIn("<name> origin/master", said)


if __name__ == "__main__":
    unittest.main()
