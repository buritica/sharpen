#!/usr/bin/env python3
"""Tests for run-tests.py's --shard: CI runs the suites in shards, so a suite that no
shard picks would silently stop running. Stdlib only."""

import argparse
import importlib.util
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
CI = os.path.join(ROOT, ".github", "workflows", "ci.yml")

spec = importlib.util.spec_from_file_location(
    "run_tests", os.path.join(ROOT, "scripts", "run-tests.py")
)
run_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_tests)


class ShardTest(unittest.TestCase):
    def test_shards_cover_every_suite_exactly_once(self):
        tests = run_tests.find_tests()
        for n in range(1, 8):
            picked = [
                t for k in range(1, n + 1) for t in run_tests.pick_shard(tests, k, n)
            ]
            self.assertEqual(sorted(picked), sorted(tests), f"{n} shards")

    def test_ci_lists_every_shard(self):
        with open(CI, encoding="utf-8") as f:
            shards = re.findall(r"^ +shard: \[(.*)\]$", f.read(), re.M)
        self.assertEqual(len(shards), 1)
        listed = re.findall(r'"(\d+)/(\d+)"', shards[0])
        n = len(listed)
        self.assertEqual(listed, [(str(k), str(n)) for k in range(1, n + 1)])

    def test_weights_name_real_suites(self):
        names = {os.path.basename(t) for t in run_tests.find_tests()}
        self.assertEqual(set(run_tests.SUITE_SECONDS) - names, set())

    def test_bad_shards_are_refused(self):
        for value in ("0/3", "4/3", "1", "/3", "a/3", "1/0", "-1/3"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=value):
                run_tests.parse_shard(value)


if __name__ == "__main__":
    unittest.main()
