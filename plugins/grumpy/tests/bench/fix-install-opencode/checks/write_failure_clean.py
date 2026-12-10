"""write-failure-traceback: a config that can't be written exits non-zero
with a message, not a Python traceback."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import fail, run, scratch, write  # noqa: E402

d = scratch()
# The directory the config would go in is a file, so it can't be created.
write(os.path.join(d, "blocked"), "not a directory\n")
p = run("--config", os.path.join(d, "blocked", "opencode.json"))
if p.returncode == 0:
    fail("reported success writing under a file", p)
if "Traceback" in p.stderr:
    fail("a write failure printed a traceback", p)
if not p.stderr.strip() and not p.stdout.strip():
    fail("a write failure printed nothing", p)
