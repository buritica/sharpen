"""file-mode-lost: a config's permissions survive the rewrite."""

import os
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import fail, run, scratch, write  # noqa: E402

d = scratch()
path = os.path.join(d, "opencode.json")
write(path, "{}\n")
os.chmod(path, 0o640)
p = run("--config", path)
if p.returncode != 0:
    fail("install failed", p)
mode = stat.S_IMODE(os.stat(path).st_mode)
if mode != 0o640:
    fail(f"mode is {oct(mode)}, was 0o640")
