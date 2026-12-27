# Hook payload fixtures

Full PreToolUse / PostToolUse payloads, one host per directory, replayed through
the real hook scripts by [`../../test_hook_payloads.py`](../../test_hook_payloads.py).
The unit tests elsewhere hand-build minimal payloads (`tool_name` +
`tool_input`); these carry every field a host sends, so a hook that starts
depending on a field one host omits, or choking on one it adds, fails here.

`__REPO__` is replaced with the throwaway repo's path at test time.

## Provenance

Payloads are split by where they came from, and every test failure names the
provenance (`transcribed/codex`, `recorded/codex`):

- **`transcribed/<host>/`**: written by hand from the host's hook reference.
  Everything here today is transcribed.
- **`recorded/<host>/`**: captured from a live session. The first is
  `recorded/codex/posttooluse-git-commit.json`, from Codex 0.175.0's
  `SHARPEN_HOOK_DUMP` capture of a commit in a `/sdlc:plan` worktree
  (2026-12-10): no directory in `tool_input`, the worktree as top-level `cwd`
  (here `__REPO__`), `tool_response` a string. Its ids and output are
  placeholders; the shape and command are as captured. The replay starts the
  hook in `__REPO__` too, so it pins the shape, not the captured topology (the
  hook started in the main checkout); `ToolWorkdirTest` in
  `plugins/sdlc/tests/test_gate.py` pins that. More are expected from a live
  Codex run.

| Host | Transcribed from | Notes |
|---|---|---|
| `claude` | Claude Code hooks reference (input fields for PreToolUse and PostToolUse on `Bash`, and PreToolUse on `Edit`) | `tool_response` is the Bash tool's `{stdout, stderr, interrupted, isImage}` object; it has no `is_error` |
| `codex` | Codex CLI hooks reference, plus the live check in [`plugins/sdlc/README.md`](../../../../plugins/sdlc/README.md#codex-cli-support) that the same `hooks/hooks.json` and `Bash` matcher fire on Codex | `tool_response` is transcribed as a plain string, which also exercises the hooks' non-dict path. `model` and `turn_id` are Codex-only extras. The file edit is `apply_patch`, its shape read from Codex's source (`core/src/tools/handlers/apply_patch.rs`, 2026-12-27) |

pi and OpenCode have no fixtures here: their adapters build the payload
themselves, and [`../../pi/extensions.test.mjs`](../../pi/extensions.test.mjs)
and [`../../opencode/plugins.test.mjs`](../../opencode/plugins.test.mjs) check
that mapping end to end.

## Adding a recorded payload

1. Capture the hook's stdin in a live session: run the host with
   `SHARPEN_HOOK_DUMP=/tmp/payloads.jsonl` set, and each of sdlc's shell-tool
   hooks (auto-init, enforce, block-direct) appends the raw payload it was
   handed (`scripts/prove-chain.py` sets it for each step, under its
   workdir's `hook-payloads/`). The file holds command output too, so the
   hooks create it readable by you only; delete it when done. Do one of
   the transcribed scenarios: `gh pr create`, a hand-stamped skill gate, or a
   `git commit`.
2. Replace the repo path in it with `__REPO__`, and drop anything private
   (session ids can stay; they're random).
3. Save it as `recorded/<host>/<scenario>.json`, using the transcribed file's
   name, so the test knows which decision to expect. A name with no
   transcribed scenario fails the suite.
4. Note the host version in the commit message. Keep the transcribed file:
   the two together show when a host's real payload drifts from its docs.
