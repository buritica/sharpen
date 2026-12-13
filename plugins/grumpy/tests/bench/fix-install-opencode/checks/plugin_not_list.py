"""plugin-not-a-list: a `plugin` value that isn't a list is never split into
characters or crashed on: refused without a traceback, file untouched, or
kept as an entry beside sharpen's."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _run import SDLC, fail, read, run, scratch, write  # noqa: E402

for value in ('"other-plugin"', '{"a": 1}'):
    d = scratch()
    path = os.path.join(d, "opencode.json")
    before = '{"plugin": %s}\n' % value
    write(path, before)
    p = run("--config", path)
    if "Traceback" in p.stderr:
        fail(f"traceback on plugin={value}", p)
    after = read(path)
    if p.returncode != 0:
        if after != before:
            fail(f"refused plugin={value} but changed the file", p)
        continue
    plugins = json.loads(after).get("plugin")
    if not isinstance(plugins, list) or SDLC not in plugins:
        fail(f"plugin={value}: wrote {after!r}", p)
    if any(isinstance(e, str) and len(e) == 1 for e in plugins):
        fail(f"plugin={value} was split into characters: {plugins}", p)
