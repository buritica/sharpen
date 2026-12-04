"""The per-host profiles prove-chain.py drives: how each host runs one
headless prompt, which gate prompt it gets, and whether a run proves this
checkout's copy of sharpen or the host's installed one.

{prompt} is an argv slot; hosts without one get the prompt on stdin. {model}
is dropped with its flag when no model is given (prove-chain.py's
build_argv). The flags come from each host's live run or mock check, Codex's
per bench_hosts.py; which hosts have run the chain through these profiles,
and on which versions, is the "Proving the chain" table in docs/hosts.md.
Pure stdlib; prove-chain.py imports this module from its own directory.
"""

import os

GATE_PROMPT_NATURAL = (
    "Run the sdlc plugin's `gate` skill on this branch and follow its "
    "instructions to the end, including every grumpy pass it calls for. Do "
    "not open a pull request."
)

CLAUDE_TOOLS = (
    "Bash,Read,Edit,Write,Glob,Grep,Skill,Agent,TaskCreate,TaskUpdate,TodoWrite"
)


def host_profile(host, work, codex_sandbox="workspace-write"):
    plugins = os.path.join(work, "plugins")
    sdlc, grumpy = os.path.join(plugins, "sdlc"), os.path.join(plugins, "grumpy")
    if host == "claude":
        # Installed marketplace plugins still load beside --plugin-dir;
        # check_commit tells the copy's hooks from the cache's by the pre-push
        # installer's recorded path.
        return {
            "binary": "claude",
            "argv": [
                "claude",
                "-p",
                "--plugin-dir",
                sdlc,
                "--plugin-dir",
                grumpy,
                "--permission-mode",
                "acceptEdits",
                "--allowedTools",
                CLAUDE_TOOLS,
                "--output-format",
                "stream-json",
                "--verbose",
                "--model",
                "{model}",
                "{prompt}",
            ],
            "gate_prompt": "/sdlc:gate",
            "proves": "copy",
        }
    if host == "pi":
        return {
            "binary": "pi",
            "argv": [
                "pi",
                "--print",
                "--mode",
                "json",
                "--no-session",
                "--no-extensions",
                "--no-skills",
                "-e",
                os.path.join(sdlc, "extensions", "sdlc-hooks.ts"),
                "-e",
                os.path.join(grumpy, "extensions", "grumpy-env.ts"),
                "--skill",
                os.path.join(sdlc, "skills"),
                "--skill",
                os.path.join(grumpy, "skills"),
                "--model",
                "{model}",
                "{prompt}",
            ],
            "gate_prompt": GATE_PROMPT_NATURAL,
            "proves": "copy",
        }
    if host == "opencode":
        # No per-run plugin flag: build_fixture writes repo/opencode.json
        # naming the copied plugins (OpenCode also loads the user's global
        # opencode.json).
        return {
            # ponytail: no {prompt} slot, so the prompt goes on stdin; add an opencode fake to the tests if the first real run sends an empty prompt
            "binary": "opencode",
            "argv": [
                "opencode",
                "run",
                "--format",
                "json",
                "--auto",
                "--model",
                "{model}",
            ],
            "gate_prompt": GATE_PROMPT_NATURAL,
            "proves": "copy",
        }
    if host == "codex":
        # No per-run plugin flag, so it proves the installed copy, and
        # check_commit accepts the installed copy's pre-push hook. Under
        # workspace-write, Codex 0.166 and 0.174 leave .git read-only, so the
        # agent can't fetch, branch or commit and the run stops at `commit`
        # (2026-12-04). Lifting the sandbox is the operator's choice, made
        # with --codex-sandbox danger-full-access, never this script's.
        return {
            "binary": "codex",
            "argv": [
                "codex",
                "exec",
                "--sandbox",
                codex_sandbox,
                "--skip-git-repo-check",
                "--model",
                "{model}",
                "-",
            ],
            "gate_prompt": GATE_PROMPT_NATURAL,
            "proves": "installed",
        }
    raise ValueError("unknown host: " + host)
