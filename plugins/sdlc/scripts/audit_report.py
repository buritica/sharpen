#!/usr/bin/env python3
"""Validate /sdlc:audit findings and render them as JSON or a Markdown table.

The audit itself is read by an agent; this script fixes the shape of what it
reports, so another tool (buritica/ai's `fleet`, a script, CI) can read one
repo's audit without parsing prose. The agent writes its findings as JSON,
pipes them through here, and the table it shows a person is rendered from the
same data, so the two can't disagree.

Input (stdin or a file):

    {"repo": "owner/name", "findings": [
        {"check": "P2-B", "severity": "FAIL", "finding": "..."}, ...]}

`repo` is optional. Each check id must be one of CHECKS below, which mirror
the `**P…:**` checks in commands/audit.md (a test keeps the two in step).

    audit_report.py [FILE] --format json|markdown

Every check in CHECKS must be reported exactly once, so a reader can tell a
pass from a check that never ran. When P8 is N/A (no runtime) or FAIL (a
runtime with no deploy workflow), there is nothing to grade, so P8-A to P8-E
must be N/A too.

Exit 0 with the rendered output, 2 with a reason on stderr when the input is
malformed: an unknown check, a bad severity, a check reported twice or not at
all, or a graded P8 sub-check under an N/A or FAIL P8.
"""

import argparse
import json
import sys

SCHEMA_VERSION = "1"

# Check id -> (pattern number, short name). Order is the audit's own order.
CHECKS = {
    "P1-A": (1, "Concurrency block"),
    "P1-A2": (1, "Trigger scope"),
    "P1-B": (1, "Least-privilege permissions"),
    "P1-C": (1, "Always-runs path gate"),
    "P1-D": (1, "Jobs are path-gated"),
    "P2-A": (2, "ci-pass aggregator"),
    "P2-B": (2, "ci-pass required"),
    "P2-C": (2, "Enforcement not only in git hooks"),
    "P3": (3, "Reusable setup workflow"),
    "P4": (4, "Secret scan"),
    "P5-A": (5, "Dependabot for github-actions"),
    "P5-B": (5, "Dependabot for the stack"),
    "P6-A": (6, "Git hooks configured"),
    "P6-B": (6, "Safe pre-commit auto-fix"),
    "P6-C": (6, "EditorConfig"),
    "P7": (7, "1Password-backed secrets"),
    "P8": (8, "Deploy pipeline"),
    "P8-A": (8, "Guarded rollback"),
    "P8-B": (8, "Fatal smoke check"),
    "P8-C": (8, "Prod-tier token isolation"),
    "P8-D": (8, "Serialized and bounded deploys"),
    "P8-E": (8, "Least privilege on deploy"),
    "P9-A": (9, "Gate linters recognize the stack"),
    "P9-B": (9, "Main-branch protection posture"),
}

# FAIL/WARN/PASS grade a check; SKIP and N/A say it doesn't apply; INFO is a
# report-only check (P9-B), which the audit describes but does not grade.
SEVERITIES = ("FAIL", "WARN", "PASS", "SKIP", "N/A", "INFO")
_ORDER = {s: i for i, s in enumerate(SEVERITIES)}
_CHECK_ORDER = {c: i for i, c in enumerate(CHECKS)}
P8_SUBCHECKS = ("P8-A", "P8-B", "P8-C", "P8-D", "P8-E")


def _finding(i, f):
    """Return findings[i] normalized, or raise ValueError."""
    if not isinstance(f, dict):
        raise ValueError(f"findings[{i}] must be an object")
    check = f.get("check")
    if not isinstance(check, str) or check not in CHECKS:
        raise ValueError(f"findings[{i}].check: unknown check {check!r}")
    severity = f.get("severity")
    if severity not in SEVERITIES:
        raise ValueError(
            f"findings[{i}].severity must be one of: {', '.join(SEVERITIES)}"
        )
    text = f.get("finding")
    if not (isinstance(text, str) and text.strip()):
        raise ValueError(f"findings[{i}].finding must be a non-empty string")
    pattern, name = CHECKS[check]
    return {
        "check": check,
        "name": name,
        "pattern": pattern,
        "severity": severity,
        "finding": text.strip(),
    }


def validate(data):
    """Return the normalized report document, or raise ValueError."""
    if not isinstance(data, dict):
        raise ValueError("audit input must be a JSON object")
    repo = data.get("repo")
    if repo is not None and not (isinstance(repo, str) and repo.strip()):
        raise ValueError("repo must be a non-empty string when present")
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise ValueError("findings must be a list")

    seen = set()
    out = []
    for i, f in enumerate(findings):
        finding = _finding(i, f)
        if finding["check"] in seen:
            raise ValueError(f"findings[{i}].check: {finding['check']} reported twice")
        seen.add(finding["check"])
        out.append(finding)

    missing = [c for c in CHECKS if c not in seen]
    if missing:
        raise ValueError(f"findings: missing checks {', '.join(missing)}")
    by_check = {f["check"]: f["severity"] for f in out}
    if by_check["P8"] in ("N/A", "FAIL"):
        graded = [c for c in P8_SUBCHECKS if by_check[c] != "N/A"]
        if graded:
            raise ValueError(
                f"P8 is {by_check['P8']}, so {', '.join(graded)} must be N/A too"
            )

    out.sort(key=lambda f: (_ORDER[f["severity"]], _CHECK_ORDER[f["check"]]))
    summary = {s: 0 for s in SEVERITIES}
    for f in out:
        summary[f["severity"]] += 1
    doc = {"schema_version": SCHEMA_VERSION}
    if repo is not None:
        doc["repo"] = repo.strip()
    doc["summary"] = summary
    doc["findings"] = out
    return doc


def _cell(text):
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(doc):
    lines = [
        "| Severity | Check | Pattern | Finding |",
        "|----------|-------|---------|---------|",
    ]
    for f in doc["findings"]:
        lines.append(
            f"| {f['severity']} | {f['check']} {_cell(f['name'])} "
            f"| Pattern {f['pattern']} | {_cell(f['finding'])} |"
        )
    s = doc["summary"]
    counts = f"{s['FAIL']} FAIL · {s['WARN']} WARN · {s['PASS']} PASS"
    lines += ["", f"**{counts}**"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("file", nargs="?", help="findings JSON (default: stdin)")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)
    try:
        if args.file:
            with open(args.file, encoding="utf-8") as fh:
                raw = fh.read()
        else:
            raw = sys.stdin.read()
        doc = validate(json.loads(raw))
    except (OSError, ValueError) as exc:  # JSONDecodeError is a ValueError
        print(f"audit_report: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        sys.stdout.write(json.dumps(doc, indent=2) + "\n")
    else:
        sys.stdout.write(render_markdown(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
