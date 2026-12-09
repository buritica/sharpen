"""What the hooks were handed during a prove-chain step, read back from the
file SHARPEN_HOOK_DUMP names (plugins/sdlc/scripts/hook_out.py writes it).
Pure stdlib; prove-chain.py imports this module from its own directory.
"""

import json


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
