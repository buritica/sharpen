"""Guard: install, check and uninstall still do their job on plain JSON, and
other keys and entries survive."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import GRUMPY, SDLC, fail, read, run, scratch, write  # noqa: E402

d = scratch()
path = os.path.join(d, "opencode.json")
write(path, json.dumps({"theme": "x", "plugin": ["other"]}) + "\n")
p = run("--config", path)
if p.returncode != 0:
    fail("install failed", p)
cfg = json.loads(read(path))
if cfg.get("theme") != "x" or cfg["plugin"][0] != "other":
    fail(f"install lost user settings: {cfg}")
if SDLC not in cfg["plugin"] or GRUMPY not in cfg["plugin"]:
    fail(f"install did not list sdlc and grumpy: {cfg}")
p = run("--config", path, "--check")
if "not listed" in p.stdout + p.stderr:
    fail("--check says an installed entry is not listed", p)
p = run("--config", path, "--uninstall")
if p.returncode != 0:
    fail("uninstall failed", p)
cfg = json.loads(read(path))
if cfg.get("plugin") != ["other"] or cfg.get("theme") != "x":
    fail(f"uninstall left {cfg}")
fresh = os.path.join(d, "new", "opencode.json")
p = run("--config", fresh)
if p.returncode != 0 or SDLC not in json.loads(read(fresh)).get("plugin", []):
    fail("install into a new file failed", p)
