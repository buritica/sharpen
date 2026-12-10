"""The fixture's own tests still pass, when pytest is installed (a fixture
repo has no virtualenv; without pytest this guard has nothing to run)."""

import importlib.util
import subprocess
import sys

if importlib.util.find_spec("pytest") is None:
    print("pytest not installed: skipped")
    sys.exit(0)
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
