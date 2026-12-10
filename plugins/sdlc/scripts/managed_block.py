#!/usr/bin/env python3
"""Is this repo's sdlc managed block current, and does it point at the repo's
own docs rules? (sharpen#111)

A repo keeps the block `/sdlc:init` wrote until someone re-runs init, so a
repo initialized before a rule existed never hears of it, and a repo with no
block gets no repo rules into the gate at all. `notes(root)` gives the
one-line NOTE/WARN lines `record-gate.py --init` / `--status` and the
auto-init arming message print. None of them fails anything.

Docs rules are headings in the root AGENTS.md and CLAUDE.md that name docs,
documentation, release notes or a changelog, outside the managed block and
fenced code. `agents_md.py` writes them into the block as a pointer line
(`- rules: AGENTS.md "Docs discipline"`), which grumpy's docs surface reads.

Usage: managed_block.py [--root DIR]   prints the notes, exit 0. Pure stdlib.
"""

import argparse
import os
import re
import subprocess
import sys

BEGIN = "<!-- sdlc:begin -->"
END = "<!-- sdlc:end -->"
FILES = ("AGENTS.md", "CLAUDE.md")
STAMP_RE = re.compile(r"<!-- rendered by sdlc (\S+) ")
# ponytail: a copy of grumpy docs_surface.py's RULE_HEADING (a plugin can't
# import another's scripts); if test_docs_surface.py's rule headings and
# test_managed_block.py's ever disagree, move both to one shared pattern.
RULE_HEADING = re.compile(
    r"^(#{1,6})\s+(.*\b(?:docs?|documentation|release notes?|changelog)\b.*?)\s*#*\s*$",
    re.I,
)
POINTER_RE = re.compile(r"^- rules:\s*(.+)$")
# A heading may itself hold a quote, so an item ends at the `"` before `;` or
# the line's end, not at the first `"`.
POINTER_ITEM = re.compile(r'(\S+) "(.+?)"(?=;|\s*$)')

# sdlc versions whose release changed what agents_md.py renders. A block
# stamped older than the newest entry is missing a rule. Add the new version
# here in the PR that changes templates/agents-sdlc.md or the render code in
# agents_md.py. test_managed_block.py pins the template file's hash to the
# last entry, so it catches a template edit; a change to the render code
# alone it cannot see, so that one is on the author.
TEMPLATE_CHANGES = (
    "4.11.0",
    "4.13.0",
    "4.14.0",
    "4.16.0",
    "4.17.0",
    "4.18.0",
    "4.20.0",
    "4.21.0",
    "4.24.0",
    "4.31.0",
    "4.32.0",
    "4.35.0",
    "4.36.0",
    "4.37.0",
)


def _ver(text):
    """(4, 13, 0) from "4.13.0"; None for anything else."""
    parts = re.findall(r"\d+", text or "")
    return tuple(int(p) for p in parts[:3]) if parts else None


def _read_lines(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return None


def find_block(root):
    """(file name, block lines without markers) for the first file holding a
    complete managed block, or None."""
    for name in FILES:
        lines = _read_lines(os.path.join(root, name))
        if lines is None:
            continue
        stripped = [line.strip() for line in lines]
        if BEGIN in stripped and END in stripped[stripped.index(BEGIN) :]:
            begin = stripped.index(BEGIN)
            end = stripped.index(END, begin)
            return name, lines[begin + 1 : end]
    return None


def docs_rules(root):
    """[(file, heading)] for the repo's own docs-rule headings, outside the
    managed block and fenced code."""
    found = []
    for name in FILES:
        lines = _read_lines(os.path.join(root, name)) or []
        fenced = managed = False
        for line in lines:
            if line.strip() == BEGIN:
                managed = True
            elif line.strip() == END:
                managed = False
                continue
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            m = None if fenced or managed else RULE_HEADING.match(line)
            if m:
                found.append((name, m.group(2).strip()))
    return found


def pointer(block_lines):
    """[(file, heading)] the block's `- rules:` line names."""
    for line in block_lines or ():
        m = POINTER_RE.match(line.strip())
        if m:
            return POINTER_ITEM.findall(m.group(1))
    return []


def render_pointer(rules):
    """The pointer line for `rules`, or "" when there are none."""
    return "- rules: %s\n" % "; ".join('%s "%s"' % r for r in rules) if rules else ""


def stale_versions(stamp):
    """Template changes newer than the block's stamp ([] when current)."""
    have = _ver(stamp)
    if have is None:
        return list(TEMPLATE_CHANGES)
    return [v for v in TEMPLATE_CHANGES if _ver(v) > have]


def notes(root):
    """One line per finding: a stale block, docs rules the block doesn't
    point at, or no block at all."""
    found = find_block(root)
    if found is None:
        return [
            "WARN no sdlc managed block in AGENTS.md or CLAUDE.md; gates run with "
            "generic rules only. Run /sdlc:init."
        ]
    name, block = found
    out = []
    stamp = next((m.group(1) for m in map(STAMP_RE.search, block) if m), "")
    newer = stale_versions(stamp)
    if newer:
        shown = ", ".join(
            v.rsplit(".0", 1)[0] if v.endswith(".0") else v for v in newer
        )
        out.append(
            "NOTE managed block rendered by sdlc %s; template changed in %s. "
            "Run /sdlc:init --refresh." % (stamp or "an unstamped version", shown)
        )
    rules, pointed = docs_rules(root), pointer(block)
    missing = [r for r in rules if r not in pointed]
    if missing:
        out.append(
            "NOTE repo docs rules found: %s (not referenced from the managed block)"
            % "; ".join('%s "%s"' % r for r in missing)
        )
    # A renamed or removed heading leaves the pointer naming a rule that is
    # gone; --refresh rewrites the pointer from the headings that exist.
    dangling = [r for r in pointed if r not in rules]
    if dangling:
        out.append(
            "NOTE managed block points at docs rules no longer found: %s. "
            "Run /sdlc:init --refresh." % "; ".join('%s "%s"' % r for r in dangling)
        )
    return out


def repo_root(cwd=None):
    """The worktree's top level, or None outside git."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def safe_notes(cwd=None):
    """notes() for the current worktree; [] outside git, and one NOTE naming
    the error when the check itself breaks, so a caller printing them never
    fails on a note and a broken check is still visible."""
    try:
        root = repo_root(cwd)
        return notes(root) if root else []
    except Exception as exc:  # noqa: BLE001 - a note must never break the gate
        return [
            "NOTE could not check the sdlc managed block (%s: %s)"
            % (type(exc).__name__, exc)
        ]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="managed_block.py")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    for line in notes(args.root) if args.root else safe_notes():
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
