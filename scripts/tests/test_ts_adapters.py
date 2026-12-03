#!/usr/bin/env python3
"""Run the TypeScript adapter smoke tests: the pi extensions
(scripts/tests/pi/extensions.test.mjs) and the OpenCode plugins
(scripts/tests/opencode/plugins.test.mjs), so the local suite covers them too.

Needs Node 22.6+ (for --experimental-strip-types). Without it this prints a
visible SKIP and exits 0: the python suite must stay runnable on any box with
python3. CI's `adapters` job installs Node and runs this file with
`--require-node`, which fails instead of skipping, so a missing Node can't
turn into a silent pass there. This file is the one place the node command is
spelled; CI and docs/pi.md call it.
"""

import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
MIN_NODE = (22, 6)

TS_TEST_CMD = [
    "node",
    "--experimental-strip-types",
    "--no-warnings",
    "--import",
    "./scripts/tests/pi/register.mjs",
    "--test",
    "scripts/tests/pi/extensions.test.mjs",
    "scripts/tests/opencode/plugins.test.mjs",
]


def node_version(node):
    try:
        out = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=10
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.match(r"v(\d+)\.(\d+)", out.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def main(argv):
    require = "--require-node" in argv
    node = shutil.which("node")
    version = node_version(node) if node else None
    if version is None or version < MIN_NODE:
        found = "not found" if version is None else "v%d.%d" % version
        print(
            "%s TS adapter smoke tests: needs Node %d.%d+ (%s)"
            % (("FAIL" if require else "SKIP",) + MIN_NODE + (found,))
        )
        return 1 if require else 0
    return subprocess.run(TS_TEST_CMD, cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
