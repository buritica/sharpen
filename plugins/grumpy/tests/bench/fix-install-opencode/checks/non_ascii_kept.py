"""non-ascii-escaped: text the user wrote stays readable, not \\u-escaped."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import fail, read, run, scratch, write  # noqa: E402

d = scratch()
path = os.path.join(d, "opencode.json")
write(path, '{"theme": "café ☕"}\n')
p = run("--config", path)
if p.returncode != 0:
    fail("install failed", p)
if "café ☕" not in read(path):
    fail(f"non-ASCII text was escaped: {read(path)!r}")
