#!/usr/bin/env python3
"""
Write the SDLC contract into a repo's AGENTS.md, and make CLAUDE.md include it.

`/sdlc:init` derives a repo's toolchain, tier rules and PR conventions, then
(step 10) has to leave them somewhere every agent host will read. That place is
`AGENTS.md` — Codex, Gemini, Cursor and Copilot read it directly, and Claude
Code reads it through a one-line `CLAUDE.md` containing `@AGENTS.md`. This
module renders `templates/agents-sdlc.md` with the derived facts and upserts it
between `<!-- sdlc:begin -->` / `<!-- sdlc:end -->` markers, so re-running init
replaces exactly its own block and nothing a human wrote. The tier names and
the gate → skill chain come from `gate_store.py` (the enforcer), so the block
cannot describe a tier the store rejects.

It also migrates the pre-4.11 `## Run gates before every PR` reminder that
init used to append to CLAUDE.md: the section is removed (AGENTS.md now
carries it) only when its heading matches exactly and its body mentions
`/sdlc:gate`. Any other `/sdlc:gate` mention left in CLAUDE.md is reported by
line number, never removed.

Both files are refused when either is a symlink: with `CLAUDE.md -> AGENTS.md`
the second write would follow the link and erase the block the first one
wrote. Line endings are preserved per file; writes go through a temp file and
rename, and a failure names what was already written.

Usage:
  agents_md.py --root DIR [--test-cmd C] [--lint-cmd C] [--format-cmd C]
               [--typecheck-cmd C] [--default-branch main] [--grumpy]
               [--deploy TEXT] [--changelog PATH] [--check]
  agents_md.py --root DIR --refresh [--check] [any flag above, to override]

Prints one `path | action` line per file. Exit 0; with `--check`, exit 1 when
anything would change (nothing is written); exit 2 on bad arguments, an
unreadable file, or a refused layout. Pure stdlib.
"""

import argparse
import json
import os
import re
import subprocess
import sys

# Same-directory sibling (the plugin cache is version-nested, so this is the
# only kind of cross-file import a plugin script may make).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import gate_store as gs
except ImportError:  # vendored without its sibling
    gs = None
import managed_block as mb

BEGIN, END = mb.BEGIN, mb.END
INCLUDE = "@AGENTS.md"
OLD_HEADING = "## Run gates before every PR"
TEMPLATE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "templates",
    "agents-sdlc.md",
)
NOT_CONFIGURED = "not configured — wire one and re-run `/sdlc:init`"
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
STAMP_RE = mb.STAMP_RE
PLUGIN_MANIFEST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    ".claude-plugin",
    "plugin.json",
)

# One-line judgment per tier; the names themselves come from gate_store.TIERS.
TIER_NOTES = {
    "tiny": "≤3 lines, no behavior change",
    "small-medium": "any code change — the default",
    "significant": "new behavior, new integration, >3 files or >200 lines",
}

GRUMPY_OFF = (
    "`grumpy` is not installed: small-medium and significant cycles cannot complete "
    "until it is. Install it, or use `tiny` only when the change genuinely qualifies."
)


class WireError(Exception):
    """Malformed markers, a refused layout, or an unusable root — exit 2."""


def _store():
    if gs is None:
        raise WireError(
            "gate_store.py is missing beside this script; it supplies the tier names "
            "and gate chain, so the block cannot be rendered without it"
        )
    return gs


def tiers_line():
    return ", ".join(
        "**%s** (%s)" % (tier, TIER_NOTES.get(tier, "see `/sdlc:gate`"))
        for tier in _store().TIERS
    )


def skill_gates():
    """[(gate number, skill)] for the skill-gated gates of a full cycle, in order."""
    store = _store()
    gates = store.GATES_BY_TIER["small-medium"]
    return [
        (i, store.SKILL_FOR_GATE[g])
        for i, g in enumerate(gates, 1)
        if g in store.SKILL_FOR_GATE
    ]


def skill_chain():
    return [skill for _, skill in skill_gates()]


# A docs-only tiny cycle needs one docs review (sharpen#110). Without grumpy the
# block names the plugin, not a command the repo can't run.
DOCS_REVIEW_ON = (
    "`/grumpy:review docs` pass (it checks the docs' claims against the code)"
)
DOCS_REVIEW_OFF = "docs review from `grumpy`, so install it before a docs-only PR"


def grumpy_on_line():
    pairs = skill_gates()
    if not pairs:
        return "Every gate is bash-verifiable; nothing is skill-gated."
    chain = ["`%s`" % s for _, s in pairs]
    numbers = [n for n, _ in pairs]
    return (
        "Gates %d–%d are %s, then %s. Run the skills; reviewing the diff in your head "
        "records nothing." % (numbers[0], numbers[-1], chain[0], " → ".join(chain[1:]))
    )


def plugin_version():
    """This plugin's version from its manifest, or "unknown"."""
    try:
        with open(PLUGIN_MANIFEST, encoding="utf-8") as fh:
            return str(json.load(fh).get("version", "unknown"))
    except (OSError, ValueError):
        return "unknown"


def stamp(version=None):
    """First line inside the block: which sdlc rendered it. `--check` with no
    facts compares this against the installed version, so a block that
    predates an upgrade is detectable without re-deriving the toolchain."""
    return (
        "<!-- rendered by sdlc %s from templates/agents-sdlc.md; "
        "`agents_md.py --check` reports drift -->" % (version or plugin_version())
    )


def _cmd(value):
    """One command → `cmd`; several (a monorepo, one per area, the area named
    inside the value) → nested bullets; none → the honest line."""
    values = value if isinstance(value, (list, tuple)) else [value]
    values = [str(v).strip() for v in values if v and str(v).strip()]
    if not values:
        return NOT_CONFIGURED
    if len(values) == 1:
        return "`%s`" % values[0]
    return "\n" + "\n".join("  - `%s`" % v for v in values)


def fill(template, values):
    """Replace `{name}` placeholders only. Literal braces elsewhere (a JSON
    example, `{}`) pass through; an unknown `{name}` is an error, since it is
    almost certainly a typo in the template."""

    def sub(match):
        key = match.group(1)
        if key not in values:
            raise WireError("template placeholder {%s} has no value" % key)
        return values[key]

    return PLACEHOLDER.sub(sub, template)


def _docs_section(facts):
    """The `### Docs` section, or nothing when the repo declares no changelog
    and has no docs rules of its own. `docs_check.py` reads the `- changelog:`
    line back; grumpy's docs surface reads the `- rules:` pointer."""
    changelog = (facts.get("changelog") or "").strip()
    rules = mb.render_pointer(facts.get("docs_rules") or [])
    if not changelog and not rules:
        return ""
    section = "\n### Docs\n" + rules
    if rules:
        section += "- Those headings are this repo's docs rules; %s.\n" % (
            "`/grumpy:review`'s docs aspect gives a WARN when a PR breaks one"
            if facts.get("grumpy")
            else "a docs review from `grumpy` checks a PR against them, once installed"
        )
    if not changelog:
        return section
    return section + (
        "- changelog: `%s`\n"
        "- A version bump needs a non-empty `## <version>` section there, and a change "
        "to `exports`/`bin` (or `[project.scripts]`) needs a line in it, normally under "
        "`## Unreleased`. `docs_check.py` checks both at gate 1 (`record-gate.py --record "
        "tests` refuses on a failure); `docs_check.py --reason` waives the second for one "
        "HEAD.\n" % changelog
    )


def render(facts, template_path=TEMPLATE):
    """The managed block, markers included."""
    with open(template_path, encoding="utf-8") as fh:
        template = fh.read()
    deploy = (facts.get("deploy") or "").strip()
    body = fill(
        template,
        {
            "default_branch": facts.get("default_branch") or "main",
            "test_cmd": _cmd(facts.get("test_cmd")),
            "lint_cmd": _cmd(facts.get("lint_cmd")),
            "format_cmd": _cmd(facts.get("format_cmd")),
            "typecheck_cmd": _cmd(facts.get("typecheck_cmd")),
            "tiers_line": tiers_line(),
            "grumpy_line": grumpy_on_line() if facts.get("grumpy") else GRUMPY_OFF,
            "docs_review": DOCS_REVIEW_ON if facts.get("grumpy") else DOCS_REVIEW_OFF,
            "deploy_line": ("- deploy: %s\n" % deploy) if deploy else "",
            "docs_section": _docs_section(facts),
        },
    )
    body = re.sub(
        r"[ \t]+\n", "\n", body
    )  # "- test:" + nested bullets, no trailing space
    return "%s\n%s\n%s\n%s" % (BEGIN, stamp(), body.strip("\n"), END)


def marker_span(lines):
    """(begin index, end index) of the managed block in `lines`, or None. A
    marker counts only as a whole line — a sentence that *mentions*
    `<!-- sdlc:begin -->` (this plugin's own README does) is prose, not a
    marker, and splicing the block into it would never converge."""
    begin = end = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped == BEGIN and begin is None:
            begin = i
        elif stripped == END and begin is not None and end is None:
            end = i
        elif stripped == END and begin is None:
            raise WireError("%s appears before %s" % (END, BEGIN))
    if begin is None and end is None:
        return None
    if end is None:
        raise WireError("found %s but no %s after it" % (BEGIN, END))
    return begin, end


def upsert_block(text, block):
    """Replace the marked block in `text`, or append it. Bytes outside the
    marker lines are untouched. One marker without the other is an error — a
    half-marked file would otherwise get a second block."""
    lines = text.splitlines(keepends=True)
    span = marker_span(lines)
    if span:
        begin, end = span
        return "".join(lines[:begin]) + block + "\n" + "".join(lines[end + 1 :])
    if not text:
        return block + "\n"
    if not text.endswith("\n"):
        text += "\n"
    return text + "\n" + block + "\n"


def block_version(text):
    """Version stamped inside the managed block, "" for an unstamped block,
    None when there is no block."""
    lines = text.splitlines()
    span = marker_span(lines)
    if not span:
        return None
    begin, end = span
    for line in lines[begin + 1 : end]:
        match = STAMP_RE.search(line)
        if match:
            return match.group(1)
    return ""


def remove_old_section(text):
    """Drop init's pre-4.11 CLAUDE.md reminder. Returns (text, removed). The
    section runs to the next heading, fence-aware: a `# comment` inside the
    reminder's own code fence is not a heading."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.strip() != OLD_HEADING:
            continue
        j = i + 1
        in_fence = False
        while j < len(lines):
            if lines[j].lstrip().startswith("```"):
                in_fence = not in_fence
            elif not in_fence and lines[j].startswith("#"):
                break
            j += 1
        body = "".join(lines[i:j])
        if "/sdlc:gate" not in body:
            return text, False
        head = "".join(lines[:i]).rstrip("\n")
        tail = "".join(lines[j:]).lstrip("\n")
        if head and tail:
            return head + "\n\n" + tail, True
        return (head + "\n" if head else tail), True
    return text, False


def leftover_gate_mentions(text):
    """1-based line numbers of `/sdlc:gate` mentions that survive migration,
    outside any managed block pasted into the file — an older init may have
    written the reminder under a different heading, and a hand-varied copy
    left beside the include is two contracts loaded at once. Reported, never
    auto-removed."""
    found, in_block = [], False
    for i, line in enumerate(text.splitlines(), 1):
        if line.strip() == BEGIN:
            in_block = True
        if not in_block and "/sdlc:gate" in line:
            found.append(i)
        if line.strip() == END:
            in_block = False
    return found


def _read(path):
    """(text normalized to LF, crlf flag) or (None, False) when absent. A
    symlink is refused: writing through one can erase the other file."""
    if os.path.islink(path):
        raise WireError(
            "%s is a symlink; refusing to write through it (with CLAUDE.md -> AGENTS.md "
            "the second write would erase the block the first one wrote). Replace the "
            "link with a real file and re-run." % os.path.basename(path)
        )
    if not os.path.exists(path):
        return None, False
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            raw = fh.read()
    except UnicodeDecodeError as exc:
        raise WireError(
            "%s is not UTF-8 (%s); fix its encoding and re-run" % (path, exc)
        )
    crlf = "\r\n" in raw
    return raw.replace("\r\n", "\n"), crlf


def _write(path, text, crlf):
    """Temp-then-rename, so a crash mid-write cannot leave a truncated file.
    The temp name carries the pid (two sessions running init at once must
    not share an inode) and is removed if the rename fails. A read-only
    target is refused rather than replaced around — rename only needs
    directory permission, and someone set that mode on purpose."""
    if os.path.exists(path) and not os.access(path, os.W_OK):
        raise WireError("%s is read-only; make it writable and re-run" % path)
    if crlf:
        text = text.replace("\n", "\r\n")
    tmp = "%s.%d.sdlc-tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def repo_name(root):
    """Heading for a fresh AGENTS.md: the main checkout's directory name,
    not a linked worktree's (`/sdlc:plan` leaves the agent inside one)."""
    try:
        common = subprocess.run(
            ["git", "-C", root, "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
        )
    except OSError:
        common = None
    if common is not None and common.returncode == 0 and common.stdout.strip():
        git_dir = os.path.abspath(os.path.join(root, common.stdout.strip()))
        return os.path.basename(os.path.dirname(git_dir))
    return os.path.basename(os.path.abspath(root))


def plan_agents(root, block):
    """Returns (path, current, new, notes, crlf). An old reminder that a
    previous init (or a human) moved into AGENTS.md is removed here too —
    the block carries it — with a note."""
    path = os.path.join(root, "AGENTS.md")
    current, crlf = _read(path)
    notes = []
    if current is None:
        heading = "# %s\n\n" % repo_name(root)
        return path, None, heading + block + "\n", notes, crlf
    new, removed = remove_old_section(current)
    if removed:
        notes.append(
            "removed the old '%s' section (the block carries it)" % OLD_HEADING[3:]
        )
    return path, current, upsert_block(new, block), notes, crlf


def plan_claude(root):
    """Returns (path, current, new, notes, crlf)."""
    path = os.path.join(root, "CLAUDE.md")
    current, crlf = _read(path)
    notes = []
    if current is None:
        return path, None, INCLUDE + "\n", notes, crlf
    new, removed = remove_old_section(current)
    if removed:
        notes.append(
            "removed the old '%s' section (AGENTS.md carries it now)" % OLD_HEADING[3:]
        )
    if not any(line.strip() == INCLUDE for line in new.splitlines()):
        new = INCLUDE + "\n" + ("\n" + new if new.strip() else "")
        notes.append("prepended %s" % INCLUDE)
    leftover = leftover_gate_mentions(new)
    if leftover:
        notes.append(
            "CLAUDE.md still mentions /sdlc:gate at line %s — AGENTS.md carries that now; "
            "move or drop it" % ", ".join(str(n) for n in leftover)
        )
    return path, current, new, notes, crlf


def stamp_check(root, claude=True):
    """`--check` with no facts: is the block current for the installed sdlc?
    Returns (results, drift) without re-deriving the toolchain."""
    if not os.path.isdir(root):
        raise WireError("not a directory: %s" % root)
    results, drift = [], False
    text, _ = _read(os.path.join(root, "AGENTS.md"))
    installed = plugin_version()
    if text is None:
        results.append(("AGENTS.md", "missing", "no managed block (would change)"))
        drift = True
    else:
        found = block_version(text)
        if found is None:
            results.append(("AGENTS.md", "no managed block", "(would change)"))
            drift = True
        elif _newer_than_installed(found):
            results.append(
                (
                    "AGENTS.md",
                    "newer",
                    "rendered by sdlc %s, installed %s — update sdlc here; "
                    "don't refresh it backwards (would change)" % (found, installed),
                )
            )
            drift = True
        elif found != installed:
            results.append(
                (
                    "AGENTS.md",
                    "stale",
                    "rendered by sdlc %s, installed %s — run /sdlc:init --refresh "
                    "(would change)" % (found or "an unstamped version", installed),
                )
            )
            drift = True
        else:
            results.append(("AGENTS.md", "current", "rendered by sdlc %s" % installed))
    if claude:
        ctext, _ = _read(os.path.join(root, "CLAUDE.md"))
        if ctext is not None and any(
            line.strip() == INCLUDE for line in ctext.splitlines()
        ):
            results.append(("CLAUDE.md", "unchanged", ""))
        else:
            results.append(
                (
                    "CLAUDE.md",
                    "missing" if ctext is None else "no include",
                    "(would change)",
                )
            )
            drift = True
    return results, drift


def wire(root, facts, check=False, claude=True):
    """Apply (or, with check=True, only compute) the AGENTS.md/CLAUDE.md
    changes. Returns [(relative path, action, note)] where action is one of
    created / updated / unchanged. Both plans are computed before either
    file is written; if the second write fails, the error names the first.
    `claude=False` manages AGENTS.md only (a repo with no Claude Code users
    has no CLAUDE.md to include from)."""
    if not os.path.isdir(root):
        raise WireError("not a directory: %s" % root)
    facts = dict(facts)
    if facts.get("docs_rules") is None:
        facts["docs_rules"] = mb.docs_rules(root)
    block = render(facts)
    plans = [plan_agents(root, block)]
    if claude:
        plans.append(plan_claude(root))
    results, written = [], []
    for path, cur, new, notes, crlf in plans:
        if cur is None:
            action = "created"
        elif cur == new:
            action = "unchanged"
        else:
            action = "updated"
        rel = os.path.relpath(path, root)
        if action != "unchanged" and not check:
            try:
                _write(path, new, crlf)
            except OSError as exc:
                already = (
                    (" (already written: %s)" % ", ".join(written)) if written else ""
                )
                raise WireError("could not write %s: %s%s" % (rel, exc, already))
            written.append(rel)
        results.append((rel, action, "; ".join(notes)))
    return results


_CMD_LINE = re.compile(r"^- (test|lint|format|typecheck): ?(.*)$")
_NESTED = re.compile(r"^  - `(.*)`$")


def block_facts(block_lines):
    """The facts an existing block was rendered from, read back so
    `--refresh` can re-render it without re-deriving the toolchain. Reads
    every block since 4.11's: commands (one, nested per area, or not
    configured), default branch, grumpy, deploy line, changelog."""
    facts = {"grumpy": True}
    current = None
    for line in block_lines:
        m = _CMD_LINE.match(line)
        if m:
            key, value = m.group(1) + "_cmd", m.group(2).strip()
            current = key
            if value.startswith("`") and value.endswith("`"):
                facts[key] = [value[1:-1]]
            elif value and not value.startswith("not configured"):
                facts[key] = [value]  # hand-edited, unquoted: keep it, don't drop it
            continue
        nested = _NESTED.match(line)
        if nested and current:
            facts.setdefault(current, []).append(nested.group(1))
            continue
        current = None
        branch = re.search(r"off `origin/([^`]+)`", line)
        if branch:
            facts["default_branch"] = branch.group(1)
        if "`grumpy` is not installed" in line:
            facts["grumpy"] = False
        deploy = re.match(r"^- deploy: (.+)$", line)
        if deploy:
            facts["deploy"] = deploy.group(1).strip()
        changelog = re.match(r"^- changelog:\s*`([^`]+)`", line)
        if changelog:
            facts["changelog"] = changelog.group(1)
    return facts


def _newer_than_installed(stamp):
    """True when a block's stamp names a later sdlc than this one, which a
    refresh or re-render here would walk backwards."""
    have, installed = mb._ver(stamp), mb._ver(plugin_version())
    return bool(have and installed and have > installed)


def refresh(root, overrides, check=False):
    """`/sdlc:init --refresh`: re-render the existing managed block from the
    facts it already states (plus any flag given), with the current template
    and the docs-rules pointer, and touch nothing outside the markers. A repo
    with no block is refused: that needs the full `/sdlc:init`."""
    found = mb.find_block(root)
    if found is None:
        raise WireError(
            "no managed block in AGENTS.md or CLAUDE.md to refresh; run /sdlc:init"
        )
    name, lines = found
    stamp = next((m.group(1) for m in map(STAMP_RE.search, lines) if m), "")
    if _newer_than_installed(stamp):
        raise WireError(
            "%s's block was rendered by sdlc %s, newer than the installed %s; "
            "update sdlc here instead of refreshing it backwards"
            % (name, stamp, plugin_version())
        )
    facts = block_facts(lines)
    facts.update({k: v for k, v in overrides.items() if v})
    facts["docs_rules"] = mb.docs_rules(root)
    path = os.path.join(root, name)
    current, crlf = _read(path)
    new = upsert_block(current, render(facts))
    action = "unchanged" if new == current else "updated"
    if action == "updated" and not check:
        _write(path, new, crlf)
    return [(name, action, "")]


def _refresh_main(args):
    """`--refresh` from the command line: flags given override the block's
    own facts. Exit as `main` documents."""
    overrides = {
        "test_cmd": args.test_cmd,
        "lint_cmd": args.lint_cmd,
        "format_cmd": args.format_cmd,
        "typecheck_cmd": args.typecheck_cmd,
        "deploy": args.deploy,
        "changelog": args.changelog,
        "grumpy": args.grumpy,
    }
    if args.default_branch:
        overrides["default_branch"] = args.default_branch
    try:
        results = refresh(args.root, overrides, check=args.check)
    except (WireError, OSError) as exc:
        print("agents_md: %s" % exc, file=sys.stderr)
        return 2
    for path, action, _ in results:
        suffix = " (would change)" if args.check and action != "unchanged" else ""
        print("%s | %s%s" % (path, action, suffix))
    return 1 if args.check and results[0][1] != "unchanged" else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="agents_md.py",
        description="Upsert the SDLC contract into AGENTS.md and include it from CLAUDE.md.",
    )
    parser.add_argument("--root", default=".", help="repo root (default: cwd)")
    for flag in ("--test-cmd", "--lint-cmd", "--format-cmd", "--typecheck-cmd"):
        parser.add_argument(
            flag,
            action="append",
            help="repeat once per area in a monorepo, naming the area inside the value",
        )
    parser.add_argument("--default-branch", help="default: main")
    parser.add_argument(
        "--grumpy", action="store_true", help="grumpy plugin is installed"
    )
    parser.add_argument("--deploy", help="one line on how the repo deploys, if it does")
    parser.add_argument(
        "--changelog",
        help="the changelog a repo that publishes versions keeps (CHANGELOG.md); "
        "turns on docs_check.py at gate 1",
    )
    parser.add_argument(
        "--no-claude",
        dest="claude",
        action="store_false",
        help="manage AGENTS.md only; do not create or edit CLAUDE.md",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="re-render only the existing managed block (and its docs-rules pointer) "
        "from the facts it already states; flags given override them (--grumpy can "
        "only turn grumpy on)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="report what would change without writing; exit 1 if anything would. "
        "With no other flags, only checks that the block was rendered by the "
        "installed sdlc version (no toolchain needed).",
    )
    args = parser.parse_args(argv)
    no_facts = not any(
        (
            args.test_cmd,
            args.lint_cmd,
            args.format_cmd,
            args.typecheck_cmd,
            args.deploy,
            args.grumpy,
            args.changelog,
        )
    )
    if args.refresh:
        return _refresh_main(args)
    if args.check and no_facts:
        try:
            results, drift = stamp_check(args.root, claude=args.claude)
        except (WireError, OSError) as exc:
            print("agents_md: %s" % exc, file=sys.stderr)
            return 2
        for path, action, note in results:
            print("%s | %s%s" % (path, action, (" | " + note) if note else ""))
        return 1 if drift else 0
    if no_facts:
        print(
            "agents_md: no --*-cmd given; the block will say 'not configured' for every "
            "command — pass the commands CI runs",
            file=sys.stderr,
        )
    facts = {
        "test_cmd": args.test_cmd,
        "lint_cmd": args.lint_cmd,
        "format_cmd": args.format_cmd,
        "typecheck_cmd": args.typecheck_cmd,
        "default_branch": args.default_branch,
        "grumpy": args.grumpy,
        "deploy": args.deploy,
        "changelog": args.changelog,
    }
    try:
        results = wire(args.root, facts, check=args.check, claude=args.claude)
    except (WireError, OSError) as exc:
        print("agents_md: %s" % exc, file=sys.stderr)
        return 2
    drift = False
    for path, action, note in results:
        line = "%s | %s" % (path, action)
        if note:
            line += " | " + note
        if args.check and action != "unchanged":
            line += " (would change)"
            drift = True
        print(line)
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
