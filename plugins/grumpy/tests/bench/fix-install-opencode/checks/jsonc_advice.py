"""jsonc-advice-ignores-mode: on a .jsonc, --uninstall and --check don't tell
the user to add entries."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import fail, run, scratch, write  # noqa: E402

d = scratch()
path = os.path.join(d, "opencode.jsonc")
write(path, '{\n  // mine\n  "plugin": []\n}\n')
for mode in ("--uninstall", "--check"):
    p = run("--config", path, mode)
    if "Traceback" in p.stderr:
        fail(f"{mode}: traceback", p)
    if "Add these" in p.stderr or "add these" in p.stderr:
        fail(f"{mode} on a .jsonc tells the user to add entries", p)
