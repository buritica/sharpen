"""global-jsonc-ignored: --global where the user's global config is an
opencode.jsonc must not create an opencode.json beside it (OpenCode would
then read two files)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import fail, run, scratch, write  # noqa: E402

d = scratch()
jsonc = os.path.join(d, "opencode", "opencode.jsonc")
write(jsonc, '{\n  // mine\n  "theme": "x"\n}\n')
p = run("--global", env={"XDG_CONFIG_HOME": d, "HOME": d})
if os.path.exists(os.path.join(d, "opencode", "opencode.json")):
    fail("created opencode.json beside the global opencode.jsonc", p)
if "Traceback" in p.stderr:
    fail("traceback", p)
