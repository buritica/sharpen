"""rerun-drops-guardrails: a plain rerun (say after moving the clone) keeps
sdlc-guardrails when the file already lists it."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import GUARD, fail, read, run, scratch, write  # noqa: E402

d = scratch()
path = os.path.join(d, "opencode.json")
old = "/old/clone/plugins/sdlc-guardrails/opencode/guardrails.ts"
write(path, json.dumps({"plugin": [old]}) + "\n")
p = run("--config", path)
if p.returncode != 0:
    fail("install failed", p)
plugins = json.loads(read(path)).get("plugin", [])
if GUARD not in plugins:
    fail(f"sdlc-guardrails was dropped: {plugins}", p)
