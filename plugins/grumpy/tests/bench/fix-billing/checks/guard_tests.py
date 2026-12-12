"""The fixture's own tests still pass. Needs pytest in the python running
the bench (key.json lists it under fix.requires, so `run` refuses to start
without it); without it this guard fails rather than pass untested."""

import importlib.util
import subprocess
import sys

if importlib.util.find_spec("pytest") is None:
    print("pytest not installed: the fixture's tests can't run")
    sys.exit(1)
proc = subprocess.run(
    # importlib mode with namespace packages collects src/billing's relative
    # imports without an __init__.py (pytest 8.1+).
    [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--import-mode=importlib",
        "-o",
        "consider_namespace_packages=true",
        "src",
    ],
)
sys.exit(proc.returncode)
