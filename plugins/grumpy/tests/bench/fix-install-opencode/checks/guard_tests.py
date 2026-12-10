"""Guard: the fixture's own test suite still passes."""

import subprocess
import sys

proc = subprocess.run(
    [sys.executable, "plugins/sdlc/tests/test_install_opencode.py"],
    capture_output=True,
    text=True,
)
print((proc.stdout + proc.stderr)[-2000:])
sys.exit(proc.returncode)
