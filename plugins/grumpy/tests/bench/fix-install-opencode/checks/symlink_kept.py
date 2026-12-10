"""symlink-replaced: a config that is a symlink (dotfiles) stays a symlink,
and its target gets the entries."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import SDLC, fail, run, scratch, write  # noqa: E402

d = scratch()
real = os.path.join(d, "dotfiles", "opencode.json")
write(real, '{"theme": "x"}\n')
link = os.path.join(d, "opencode.json")
os.symlink(real, link)
p = run("--config", link)
if p.returncode != 0:
    fail("install failed", p)
if not os.path.islink(link):
    fail("the symlink was replaced by a regular file")
with open(real, encoding="utf-8") as f:
    if SDLC not in json.load(f).get("plugin", []):
        fail("the symlink's target does not list sdlc")
