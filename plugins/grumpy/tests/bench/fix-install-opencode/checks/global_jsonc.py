"""global-jsonc-ignored: --global where the user's global config is an
opencode.jsonc must not create an opencode.json beside it (OpenCode would
then read two files). It either refuses, leaving the .jsonc byte-identical and
telling the user what to add (as --project does), or reports success only
when the .jsonc really lists sharpen's entries and keeps the user's comment."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import GRUMPY, SDLC, fail, read, run, scratch, write  # noqa: E402

d = scratch()
jsonc = os.path.join(d, "opencode", "opencode.jsonc")
before = '{\n  // mine\n  "theme": "x"\n}\n'
write(jsonc, before)
p = run("--global", env={"XDG_CONFIG_HOME": d, "HOME": d})
if os.path.exists(os.path.join(d, "opencode", "opencode.json")):
    fail("created opencode.json beside the global opencode.jsonc", p)
if "Traceback" in p.stderr:
    fail("traceback", p)
after = read(jsonc)
if p.returncode != 0:
    if after != before:
        fail("refused the global opencode.jsonc but changed it", p)
    if SDLC not in p.stdout + p.stderr:
        fail("refused the global opencode.jsonc without saying what to add", p)
elif SDLC not in after or GRUMPY not in after or "// mine" not in after:
    fail(f"reported success, but the .jsonc does not list sharpen: {after!r}", p)
