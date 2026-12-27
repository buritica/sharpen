#!/usr/bin/env python3
"""Discover and run all test_*.py suites in each plugin's tests/ subdirectory,
plus this repo's own top-level scripts/tests/ (for scripts/*.py that aren't
part of any plugin, like check-marketplace.py).

`--shard K/N` runs only the Kth of N groups. CI uses it to spread the suites over
parallel jobs; every suite is in exactly one group. Without it, all suites run."""

import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMEOUT = 300  # seconds per suite (test_carry.py alone takes ~2 minutes)

# Rough seconds per slow suite on a CI runner, used only to balance the shards. A
# suite that isn't listed counts as 1; a wrong or missing entry makes a shard
# slower, it never drops a suite.
SUITE_SECONDS = {
    "test_carry.py": 68,
    "test_oneshot.py": 35,
    "test_gate.py": 29,
    "test_convergence.py": 29,
    "test_receipts.py": 17,
    "test_bench_grumpy.py": 17,
    "test_prove_chain.py": 12,
    "test_pr_paths.py": 9,
    "test_protect_default_branch.py": 6,
}


def _test_files(d):
    if not os.path.isdir(d):
        return []
    return [
        os.path.join(d, f)
        for f in sorted(os.listdir(d))
        if f.startswith("test_") and f.endswith(".py")
    ]


def find_tests():
    tests = _test_files(os.path.join(ROOT, "scripts", "tests"))
    plugins_dir = os.path.join(ROOT, "plugins")
    if not os.path.isdir(plugins_dir):
        print(f"plugins/ not found at {plugins_dir}", file=sys.stderr)
        return tests
    for plugin in sorted(os.listdir(plugins_dir)):
        tests += _test_files(os.path.join(plugins_dir, plugin, "tests"))
    return tests


def parse_shard(value):
    """Turn "2/3" into (2, 3)."""
    index, sep, count = value.partition("/")
    if not (sep and index.isdigit() and count.isdigit()):
        raise argparse.ArgumentTypeError(f"expected K/N, got {value!r}")
    k, n = int(index), int(count)
    if not 1 <= k <= n:
        raise argparse.ArgumentTypeError(f"K must be between 1 and N, got {value!r}")
    return k, n


def pick_shard(tests, k, n):
    """The Kth of N groups: longest suite first, each into the emptiest group."""

    def seconds(path):
        return SUITE_SECONDS.get(os.path.basename(path), 1)

    groups = [[] for _ in range(n)]
    for t in sorted(tests, key=lambda path: (-seconds(path), path)):
        min(groups, key=lambda group: sum(map(seconds, group))).append(t)
    return groups[k - 1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run every test_*.py suite.")
    parser.add_argument(
        "--shard",
        type=parse_shard,
        metavar="K/N",
        help="run only the Kth of N groups of suites (default: all of them)",
    )
    args = parser.parse_args(argv)
    tests = find_tests()
    if args.shard:
        found = len(tests)
        tests = pick_shard(tests, *args.shard)
        print(f"shard {args.shard[0]}/{args.shard[1]}: {len(tests)} of {found} suites")
    if not tests:
        print("no test files found — nothing to run", file=sys.stderr)
        # A shard with no suites means N is too big, which is a CI mistake.
        return 1 if args.shard else 0
    failed = []
    for t in tests:
        rel = os.path.relpath(t, ROOT)
        print(f"\n=== {rel} ===")
        proc = subprocess.Popen([sys.executable, t], cwd=ROOT)
        try:
            proc.wait(timeout=TIMEOUT)
            if proc.returncode != 0:
                failed.append(rel)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            print(f"TIMEOUT after {TIMEOUT}s")
            failed.append(f"{rel} (timeout)")
    if failed:
        print(f"\n{len(failed)}/{len(tests)} test suite(s) failed:")
        for f in failed:
            print(f"  ✗ {f}")
        return 1
    print(f"\nall {len(tests)} test suite(s) passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
