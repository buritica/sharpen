#!/usr/bin/env python3
"""The deterministic docs check: a version bump needs its changelog section.

Usage:
  docs_check.py [--root DIR] [--base REF] [--branch B] [--reason "<text>"]

Runs only in a repo whose AGENTS.md managed block declares a changelog:

  ### Docs
  - changelog: `CHANGELOG.md`

(`/sdlc:init` writes that section when the repo publishes versions). A repo
without the declaration gets no check: the script prints one `skipped` line
and exits 0. With it, comparing the review base (sdlc's resolved base unless
`--base` names one) with the committed HEAD (commit before recording gate 1;
uncommitted edits are not read):

1. If the root `package.json` or `pyproject.toml` changes its version, the
   changelog must have a non-empty `## <version>` section (`## 1.2.0`,
   `## [1.2.0] - date`, `## v1.2.0 (date)`). No override: write the section.
2. If `package.json` `exports` or `bin`, or `[project.scripts]`, changes,
   the changelog file must change too (normally a line under
   `## Unreleased`). `--reason` overrides this rule for the current HEAD; the
   reason is stored on the branch's gate cycle and `--status` shows it.

Output: one `gate docs: ok - ...`, `gate docs: skipped - ...` or
`gate docs: FAIL` line, then the failures and their fixes, indented. Exit 0
on ok or skipped, 1 on FAIL, 2 on bad arguments or a git failure.
`record-gate.py --record tests` runs the same check and refuses on FAIL, so
gate 1 can't record past it. No model call; pure stdlib.
"""

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agents_md as am  # noqa: E402
import managed_block as mb  # noqa: E402

OVERRIDE_KEY = "docs_override"
_DECL = re.compile(r"^- changelog:\s*`([^`]+)`\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


class CheckError(Exception):
    """git or a file could not be read; the check did not run."""


def declared_changelog(root):
    """The changelog path the managed block declares, or None."""
    try:
        with open(os.path.join(root, "AGENTS.md"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise CheckError(f"AGENTS.md could not be read: {exc}") from exc
    try:
        span = am.marker_span(lines)
    except am.WireError as exc:
        raise CheckError(f"AGENTS.md managed block: {exc}") from exc
    if not span:
        return None
    in_docs = False
    for line in lines[span[0] + 1 : span[1]]:
        if line.startswith("### "):
            in_docs = line.strip() == "### Docs"
            continue
        m = _DECL.match(line.strip()) if in_docs else None
        if m:
            return m.group(1).strip()
    return None


def _git(root, *args, check=True):
    proc = subprocess.run(
        ["git", "-C", root, *args], capture_output=True, text=True, errors="replace"
    )
    if check and proc.returncode != 0:
        raise CheckError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc


def _show(root, rev, path):
    proc = _git(root, "show", f"{rev}:{path}", check=False)
    return proc.stdout if proc.returncode == 0 else None


def _json(text):
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _toml_section(text, name):
    out, inside = {}, False
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("["):
            inside = s.split("#", 1)[0].strip() == f"[{name}]"
            continue
        m = re.match(r"""^["']?([\w.\-]+)["']?\s*=\s*(.+)$""", s) if inside else None
        if m:
            out[m.group(1)] = _toml_value(m.group(2))
    return out


def _toml_value(raw):
    """A quoted value without its quotes, or a bare one without a trailing
    `# comment`."""
    q = re.match(r"""^("[^"]*"|'[^']*')""", raw.strip())
    if q:
        return q.group(1)[1:-1]
    return raw.split("#", 1)[0].strip()


def manifest_changes(old_pkg, new_pkg, old_py, new_py):
    """(version change or None, [public surface changes])."""
    version, surface = None, []
    if new_pkg is not None:
        o, n = _json(old_pkg), _json(new_pkg)
        if n.get("version") and o.get("version") != n.get("version"):
            # str(): a numeric "version" is invalid npm, but must FAIL, not crash.
            version = ("package.json", o.get("version"), str(n["version"]))
        for field in ("exports", "bin"):
            if o.get(field) != n.get(field):
                surface.append(
                    f"package.json {field} {_delta(o.get(field), n.get(field))}"
                )
    if new_py is not None:
        o_v = _toml_section(old_py, "project").get("version")
        n_v = _toml_section(new_py, "project").get("version")
        if n_v and o_v != n_v and version is None:
            version = ("pyproject.toml", o_v, n_v)
        o_s = _toml_section(old_py, "project.scripts")
        n_s = _toml_section(new_py, "project.scripts")
        if o_s != n_s:
            surface.append(f"pyproject.toml [project.scripts] {_delta(o_s, n_s)}")
    return version, surface


def _delta(old, new):
    def keys(v):
        if isinstance(v, dict):
            return set(v)
        return {"."} if v else set()

    added, removed = sorted(keys(new) - keys(old)), sorted(keys(old) - keys(new))
    parts = [f"gains {', '.join(added)}"] if added else []
    if removed:
        parts.append(f"loses {', '.join(removed)}")
    return "; ".join(parts) or "changes a target"


def section_lines(changelog_text, version):
    """Non-blank lines under the `version` heading, or None with no heading.
    The section ends at the next heading of the same or a higher level."""
    lines = (changelog_text or "").splitlines()
    # `-` only after a space (`## [1.2.0] - date`): `## 1.2.0-rc.1` is
    # another version, not this one's section.
    want = re.compile(r"^\[?v?%s\]?(\s|$|\(|—)" % re.escape(version))
    for i, line in enumerate(lines):
        m = _HEADING.match(line)
        if not m or not want.match(m.group(2).strip()):
            continue
        level, body = len(m.group(1)), []
        for nxt in lines[i + 1 :]:
            h = _HEADING.match(nxt)
            if h and len(h.group(1)) <= level:
                break
            if nxt.strip():
                body.append(nxt)
        return body
    return None


def check(root, base, changelog, override=None):
    """(status, lines): status is "ok" or "FAIL"; `override` is the stored
    reason for this HEAD, which waives rule 2 only."""
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    base_commit = _git(root, "merge-base", base, head).stdout.strip()
    changed = set(
        _git(root, "diff", "--name-only", base_commit, head).stdout.split("\n")
    )
    version, surface = manifest_changes(
        _show(root, base_commit, "package.json"),
        _show(root, head, "package.json") if "package.json" in changed else None,
        _show(root, base_commit, "pyproject.toml"),
        _show(root, head, "pyproject.toml") if "pyproject.toml" in changed else None,
    )
    text = _show(root, head, changelog)
    fails, oks = [], []
    if version:
        where, old, new = version
        if text is None:
            fails += [
                f"{where} version {old or 'none'} -> {new}",
                f"{changelog}: file not found",
                f'fix: add {changelog} with a "## {new} (YYYY-MM-DD)" section '
                "(what changed, who should upgrade, breaking, migrations)",
            ]
        else:
            body = section_lines(text, new)
            if not body:
                fails += [
                    f"{where} version {old or 'none'} -> {new}",
                    f"{changelog}: "
                    + (
                        "no ## %s section" % new
                        if body is None
                        else "## %s is empty" % new
                    ),
                    f'fix: add a "## {new} (YYYY-MM-DD)" section to {changelog} '
                    "(rename ## Unreleased when it holds this release's notes)",
                ]
            else:
                oks.append(
                    f"version {new} has a {len(body)}-line section in {changelog}"
                )
    if surface:
        if changelog in changed:
            oks.append(f"{changelog} changed with {'; '.join(surface)}")
        elif override:
            oks.append(
                f"{'; '.join(surface)}; {changelog} unchanged, waived: {override}"
            )
        else:
            fails += [f"{s}; {changelog} unchanged" for s in surface] + [
                f"fix: add a line under ## Unreleased in {changelog}, or "
                'docs_check.py --reason "<why no changelog line>"'
            ]
    if fails:
        return "FAIL", fails
    return "ok", oks or ["no version or public-surface change"]


def stored_override(branch_data, head):
    entry = (branch_data or {}).get(OVERRIDE_KEY)
    if isinstance(entry, dict) and entry.get("head") == head and entry.get("reason"):
        return entry["reason"]
    return None


def run(root, base=None, branch=None, branch_data=None, out=print):
    """Print the check and return its exit code (0 ok/skipped, 1 FAIL).
    The one entry point both this script and `record-gate.py` call."""
    changelog = declared_changelog(root)
    if not changelog:
        out("gate docs: skipped - no changelog declared in the AGENTS.md managed block")
        return 0
    if base is None:
        base = _review_base(root, branch, branch_data)
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    status, lines = check(root, base, changelog, stored_override(branch_data, head))
    if status == "ok":
        out(f"gate docs: ok - {'; '.join(lines)}")
        return 0
    out("gate docs: FAIL")
    found = mb.find_block(root)
    rules = mb.pointer(found[1]) if found else []
    if rules:  # the repo's own rule, as the block's pointer names it (#111)
        lines.append("repo docs rules: " + "; ".join('%s "%s"' % r for r in rules))
    for line in lines:
        out(f"  {line}")
    return 1


def _review_base(root, branch, branch_data=None):
    """The cycle's stored review base when it has one, else what gate_base
    resolves now (the same order the gates use)."""
    stored = ((branch_data or {}).get("base") or {}).get("ref")
    if (
        stored
        and _git(root, "rev-parse", "--verify", "-q", stored, check=False).returncode
        == 0
    ):
        return stored
    import gate_base as gb

    branch = branch or _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    base = gb.resolve(branch, cwd=root)
    if not base or not base.get("ref"):
        raise CheckError("no review base resolves (pass --base <ref>)")
    return base["ref"]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {"--root": None, "--base": None, "--branch": None, "--reason": None}
    while argv:
        flag = argv.pop(0)
        if flag not in opts or not argv:
            print(
                'usage: docs_check.py [--root DIR] [--base REF] [--branch B] [--reason "<text>"]',
                file=sys.stderr,
            )
            return 2
        opts[flag] = argv.pop(0)
    try:
        root = (
            opts["--root"] or _git(".", "rev-parse", "--show-toplevel").stdout.strip()
        )
        branch = (
            opts["--branch"]
            or _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        )
        if opts["--reason"] is not None:
            if not opts["--reason"].strip():
                print("[gate] error: --reason needs text", file=sys.stderr)
                return 2
            data = _store_override(root, branch, opts["--reason"].strip())
        else:
            data = _branch_data(root, branch)
        return run(root, opts["--base"], branch, data)
    except CheckError as exc:
        print(f"[gate] docs_check.py: {exc}", file=sys.stderr)
        return 2


def _branch_data(root, branch):
    import gate_store as gs

    try:
        data = gs.load_store(gs.default_store_path(cwd=root))
    except gs.StoreCorruptError as exc:
        raise CheckError(str(exc)) from exc
    bd = data.get(branch)
    return bd if isinstance(bd, dict) else None


def _store_override(root, branch, reason):
    import gate_store as gs

    head = _git(root, "rev-parse", "HEAD").stdout.strip()

    def mutate(data):
        bd = data.get(branch)
        if not isinstance(bd, dict):
            raise CheckError(
                f'no gate cycle on "{branch}" to record the reason on (run --init)'
            )
        bd[OVERRIDE_KEY] = {"head": head, "reason": reason}
        return bd

    try:
        return gs.update_store(gs.default_store_path(cwd=root), mutate)
    except gs.StoreCorruptError as exc:
        raise CheckError(str(exc)) from exc


if __name__ == "__main__":
    sys.exit(main())
