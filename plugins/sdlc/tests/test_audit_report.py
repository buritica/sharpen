#!/usr/bin/env python3
"""Tests for audit_report.py, the machine-readable output of /sdlc:audit."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SCRIPT = os.path.join(PLUGIN, "scripts", "audit_report.py")
sys.path.insert(0, os.path.join(PLUGIN, "scripts"))

import audit_report  # noqa: E402


def full(*overrides, repo=None):
    """A complete findings document: every check PASS, P9-B INFO, then each
    override (a finding dict) replacing its check's entry."""
    by_check = {
        c: {"check": c, "severity": "INFO" if c == "P9-B" else "PASS", "finding": "ok"}
        for c in audit_report.CHECKS
    }
    for f in overrides:
        by_check[f["check"]] = f
    data = {"findings": list(by_check.values())}
    if repo is not None:
        data["repo"] = repo
    return data


def run(stdin, *args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        input=stdin,
        capture_output=True,
        text=True,
    )


class CatalogTest(unittest.TestCase):
    def test_catalog_matches_the_checks_audit_md_defines(self):
        # A check added to the command without the catalog would be refused
        # at render time; one dropped from the command would linger here.
        with open(os.path.join(PLUGIN, "commands", "audit.md"), encoding="utf-8") as fh:
            text = fh.read()
        defined = re.findall(r"^\*\*(P\d+(?:-[A-Z]\d?)?):", text, re.M)
        self.assertEqual(defined, list(audit_report.CHECKS))


class ValidateTest(unittest.TestCase):
    def test_sorts_by_severity_then_check_and_counts(self):
        doc = audit_report.validate(
            full(
                {"check": "P4", "severity": "WARN", "finding": "gitleaks"},
                {"check": "P2-B", "severity": "FAIL", "finding": "advisory"},
                {"check": "P1-A", "severity": "FAIL", "finding": "none"},
                repo="o/r",
            )
        )
        self.assertEqual(doc["schema_version"], "1")
        self.assertEqual(doc["repo"], "o/r")
        self.assertEqual(
            [f["check"] for f in doc["findings"][:3]], ["P1-A", "P2-B", "P4"]
        )
        self.assertEqual(doc["findings"][-1]["check"], "P9-B")
        self.assertEqual(doc["summary"]["FAIL"], 2)
        self.assertEqual(doc["summary"]["WARN"], 1)
        self.assertEqual(doc["summary"]["INFO"], 1)
        self.assertEqual(doc["summary"]["PASS"], len(audit_report.CHECKS) - 4)
        p2b = doc["findings"][1]
        self.assertEqual((p2b["pattern"], p2b["name"]), (2, "ci-pass required"))

    def test_repo_is_optional(self):
        doc = audit_report.validate(full())
        self.assertNotIn("repo", doc)

    def test_p8_na_with_every_subcheck_na_is_accepted(self):
        na = [
            {"check": c, "severity": "N/A", "finding": "no runtime"}
            for c in ("P8",) + audit_report.P8_SUBCHECKS
        ]
        doc = audit_report.validate(full(*na))
        self.assertEqual(doc["summary"]["N/A"], 6)

    def test_p8_fail_with_every_subcheck_na_is_accepted(self):
        subs = [
            {"check": c, "severity": "N/A", "finding": "no deploy workflow to grade"}
            for c in audit_report.P8_SUBCHECKS
        ]
        p8 = {"check": "P8", "severity": "FAIL", "finding": "Dockerfile, no deploy"}
        doc = audit_report.validate(full(p8, *subs))
        self.assertEqual((doc["summary"]["FAIL"], doc["summary"]["N/A"]), (1, 5))

    def test_rejects_malformed_input(self):
        ok = {"check": "P4", "severity": "PASS", "finding": "x"}
        complete = full()["findings"]
        p8_na = {"check": "P8", "severity": "N/A", "finding": "no runtime"}
        cases = {
            "not an object": [],
            "findings missing": {"repo": "o/r"},
            "finding not an object": {"findings": complete + ["P4"]},
            "unknown check": full(dict(ok, check="P99")),
            "check not a string": {"findings": complete + [dict(ok, check=["P4"])]},
            "bad severity": full(dict(ok, severity="pass")),
            "empty finding": full(dict(ok, finding=" ")),
            "duplicate": {"findings": complete + [ok]},
            "blank repo": full(repo=""),
            "empty": {"findings": []},
            "missing a check": {"findings": complete[:-1]},
            "graded sub-check under N/A P8": full(p8_na),
            "graded sub-check under FAIL P8": full(dict(p8_na, severity="FAIL")),
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                audit_report.validate(data)

    def test_missing_checks_are_named(self):
        data = {"findings": [f for f in full()["findings"] if f["check"] != "P4"]}
        with self.assertRaisesRegex(ValueError, "missing checks P4$"):
            audit_report.validate(data)

    def test_graded_p8_subchecks_are_named(self):
        na = [{"check": "P8", "severity": "N/A", "finding": "no runtime"}] + [
            {"check": c, "severity": "N/A", "finding": "n/a"}
            for c in ("P8-A", "P8-C", "P8-D", "P8-E")
        ]
        with self.assertRaisesRegex(ValueError, "P8-B must be N/A"):
            audit_report.validate(full(*na))


class CliTest(unittest.TestCase):
    FINDINGS = json.dumps(
        full(
            {"check": "P1-A", "severity": "PASS", "finding": "a | b"},
            {"check": "P2-B", "severity": "FAIL", "finding": "no check"},
            repo="o/r",
        )
    )
    PASSES = len(audit_report.CHECKS) - 2

    def test_json_output_round_trips(self):
        r = run(self.FINDINGS, "--format", "json")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(r.stdout)
        self.assertEqual(doc["findings"][0]["check"], "P2-B")

    def test_markdown_table_escapes_pipes_and_ends_with_counts(self):
        r = run(self.FINDINGS, "--format", "markdown")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(lines[0], "| Severity | Check | Pattern | Finding |")
        self.assertIn("| FAIL | P2-B ci-pass required | Pattern 2 |", lines[2])
        self.assertIn("a \\| b", lines[3])
        self.assertEqual(lines[-1], f"**1 FAIL · 0 WARN · {self.PASSES} PASS**")

    def test_malformed_input_exits_2_with_reason(self):
        r = run('{"findings": [{"check": "P99"}]}')
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown check 'P99'", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_reads_a_file_argument(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            fh.write(self.FINDINGS)
        self.addCleanup(os.unlink, fh.name)
        r = run("", fh.name, "--format", "json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["repo"], "o/r")

    def test_unreadable_file_exits_2(self):
        r = run("", os.path.join(HERE, "no-such-findings.json"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("audit_report:", r.stderr)

    def test_invalid_json_exits_2(self):
        r = run("not json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("audit_report:", r.stderr)


if __name__ == "__main__":
    unittest.main()
