"""Run the fixture's install-opencode.py in a scratch dir. Checks import this;
it lives beside them in the case folder, never in the repo under test."""

import atexit
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPT = os.path.abspath("plugins/sdlc/scripts/install-opencode.py")
PLUGINS = os.path.abspath("plugins")
SDLC = os.path.join(PLUGINS, "sdlc", "opencode", "sdlc.ts")
GRUMPY = os.path.join(PLUGINS, "grumpy", "opencode", "grumpy.ts")
GUARD = os.path.join(PLUGINS, "sdlc-guardrails", "opencode", "guardrails.ts")


def scratch():
    """A scratch dir, removed when the check exits (sys.exit included)."""
    d = tempfile.mkdtemp(prefix="fix-bench-")
    atexit.register(shutil.rmtree, d, True)
    return d


def run(*args, env=None):
    e = dict(os.environ, **(env or {}))
    return subprocess.run(
        [sys.executable, SCRIPT, *args], capture_output=True, text=True, env=e
    )


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def fail(msg, proc=None):
    print(msg)
    if proc is not None:
        print(f"exit {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}")
    sys.exit(1)
