"""What the hooks were handed during a prove-chain step, read back from the
file SHARPEN_HOOK_DUMP names (plugins/sdlc/scripts/hook_out.py writes it).
Pure stdlib; prove-chain.py imports this module from its own directory.
"""

import json
import re

# The command the prompts ask for, `gh pr create`, and gh's built-in alias
# `gh pr new`, which the PR hook also treats as opening a PR.
# ponytail: searched over the raw payload, so a description field naming the command counts too; match tool_input's command instead if a step ever passes on a dump line whose command was not a PR open
PR_OPEN_RE = re.compile(r"\bgh\s+pr\s+(?:create|new)\b")
PR_HOOK = "enforce-sdlc-gates.py"


def hook_payload_summary(path):
    """What the hooks were handed during a step: the dump file and, per
    hook, the tool names and tool_input keys seen. None when the file was
    never written: either no hook ran, or the host ran its hooks without
    passing SHARPEN_HOOK_DUMP through, and nothing here tells the two apart.
    A line that is not a whole JSON object (a hook killed mid-write) is
    counted under "unreadable" and the rest still summarize."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = [ln for ln in f if ln.strip()]
    except OSError:
        return None
    seen, unreadable = {}, 0
    for ln in raw:
        try:
            line = json.loads(ln)
        except ValueError:
            line = None
        if not isinstance(line, dict):
            unreadable += 1
            continue
        try:
            payload = json.loads(line.get("payload") or "")
        except (TypeError, ValueError):
            payload = None
        if not isinstance(payload, dict):
            continue
        tool_input = payload.get("tool_input")
        keys = sorted(tool_input) if isinstance(tool_input, dict) else []
        entry = "%s %s(%s)" % (
            payload.get("hook_event_name", "?"),
            payload.get("tool_name", "?"),
            ",".join(keys),
        )
        hook = seen.setdefault(line.get("hook") or "?", [])
        if entry not in hook:
            hook.append(entry)
    return {"path": path, "count": len(raw), "unreadable": unreadable, "shapes": seen}


# ponytail: repeats hook_payload_summary's skip-bad-lines read of the dump; share one line reader if a third reader of the dump is added
def hook_saw_pr_open(path):
    """True when the dump at path shows the PR hook (enforce-sdlc-gates.py)
    handed a command that opens a PR. That is the evidence a step has when
    the agent's shell put a real gh ahead of the stub, so the stub logged
    nothing: Codex runs commands through `zsh -lc`, whose startup files can
    put /opt/homebrew/bin first on PATH (seen 2026-12-12). False when the
    file can't be read."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [ln for ln in f if ln.strip()]
    except OSError:
        return False
    for ln in lines:
        try:
            line = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(line, dict) or line.get("hook") != PR_HOOK:
            continue
        payload = line.get("payload")
        if isinstance(payload, str) and PR_OPEN_RE.search(payload):
            return True
    return False
