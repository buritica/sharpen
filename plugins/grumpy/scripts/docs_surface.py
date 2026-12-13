#!/usr/bin/env python3
"""List what a diff adds to a repo's public surface, and the repo's docs rules.

Usage: docs_surface.py [--worktree <path>] [--base <ref>]

`/grumpy:review`'s `docs` aspect inlines this output: what the diff changed
that a user can see, and what the repo's docs rules say it must update.
Surface it reads (anything else is the reviewer's judgment):

- every changed `package.json`: `exports` subpaths, `bin` names and
  `peerDependencies` added, removed or retargeted, and the `version`;
- every changed `pyproject.toml`: `[project.scripts]` names and the version;
- the entry files `exports` points at (the root manifest's, even when it is
  unchanged), when the diff changes them: names added or removed by
  top-level `export` statements (JS/TS); a git-ignored target (build output
  like `dist/index.js`) can't be read, so it is listed and counted instead;
- a new file under a pattern subpath (`"./*": "./src/*.ts"`) as a new subpath.

Manifests under test or fixture directories (`tests/`, `fixtures/`,
`node_modules/` and the like) are not surface. A changed manifest in a
subdirectory adds its directory's README.md and CHANGELOG.md to the docs.

Docs rules: headings in the root `AGENTS.md` and `CLAUDE.md` that name docs,
documentation, release notes or a changelog, outside sdlc's managed block, and
any heading the block's `- rules:` pointer names (sdlc writes it from those).

With `--base`, compares the merge base of that ref and HEAD against HEAD;
without it, HEAD against the working tree. Output, first line always present:

  docs|surface: <items or none>|rule: <file "heading" (line N), or none found>
  surface:
  - exports ./llm (new) at src/llm/index.ts
  git-ignored export targets (...):   # when there are some
  docs:
  - README.md: touched | not touched
  docs-only: yes          # only when every changed file is prose or a raster asset

Exit 0, or 2 when git can't produce the diff. Pure stdlib.
"""

import fnmatch
import json
import os
import re
import subprocess
import sys

DOC_NAMES = re.compile(
    r"^(README|CHANGELOG|CHANGES|HISTORY|CONTRIBUTING|AGENTS|CLAUDE|UPDATE)(\.[A-Za-z]+)?$",
    re.I,
)
DOC_EXT = (".md", ".mdx", ".markdown", ".rst", ".txt", ".adoc")
RULE_HEADING = re.compile(
    r"^(#{1,6})\s+(.*\b(?:docs?|documentation|release notes?|changelog)\b.*?)\s*#*\s*$",
    re.I,
)
EXPORT_DECL = re.compile(
    r"^export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:const|let|var|function\*?|class|type|interface|enum|abstract\s+class)\s+([A-Za-z_$][\w$]*)"
)
EXPORT_LIST = re.compile(r"^export\s+(?:type\s+)?\{([^}]*)\}", re.M)
EXPORT_STAR = re.compile(
    r"""^export\s+\*\s+(?:as\s+(\w+)\s+)?from\s+['"]([^'"]+)['"]"""
)
FIXTURE_DIRS = {
    "test",
    "tests",
    "__tests__",
    "fixtures",
    "__fixtures__",
    "testdata",
    "node_modules",
}
ENTRY_EXT = (".ts", ".tsx", ".js", ".mjs", ".cjs", ".mts", ".cts")
SUMMARY_CAP = 6


class GitError(Exception):
    pass


def _run_git(wt, *args):
    # Unquoted non-ASCII paths, and a bad byte in a file read as U+FFFD
    # instead of a crash.
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", "-C", wt, *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


def git(wt, *args, check=True):
    proc = _run_git(wt, *args)
    if check and proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def _old_text(wt, base, path):
    """The file at `base` (a commit), or None when it didn't exist there."""
    proc = _run_git(wt, "show", f"{base}:{path}")
    # ponytail: no rename detection, so a renamed entry file reads as all-new exports; diff with -M and map old paths if a review reports a renamed entry's exports as new
    return proc.stdout if proc.returncode == 0 else None


def _new_text(wt, head, path):
    if head is None:
        try:
            with open(os.path.join(wt, path), encoding="utf-8") as fh:
                return fh.read()
        except (OSError, UnicodeDecodeError):
            return None
    return _old_text(wt, head, path)


def _pattern_subpath(sub, target, path):
    """`./*` + `src/*.ts` + `src/llm.ts` -> `./llm`."""
    head, _, tail = target.partition("*")
    stem = path[len(head) : len(path) - len(tail) if tail else None]
    return sub.replace("*", stem, 1)


def changed_files(wt, base, head, *filters):
    """Repo-relative paths that differ between base and head (head None: the
    working tree, untracked files included). `filters` go to git diff, e.g.
    `--diff-filter=A` for added files only."""
    if head is None:
        out = git(wt, "diff", "--name-only", *filters, base)
        out += git(wt, "ls-files", "--others", "--exclude-standard")
    else:
        out = git(wt, "diff", "--name-only", *filters, base, head)
    return sorted({p for p in out.splitlines() if p})


def _in_fixture(path):
    """True for a path under a test or fixture directory: not public surface."""
    return any(part in FIXTURE_DIRS for part in path.split("/")[:-1])


def is_doc(path):
    name = os.path.basename(path)
    if DOC_NAMES.match(name):
        return True
    top = path.split("/", 1)[0]
    return top in ("docs", "doc") and name.lower().endswith(DOC_EXT)


# The `docs-only: yes` test matches sdlc's gate_base.is_docs_path, the rule that
# marks a tiny cycle as needing one docs review (sharpen#110): prose and raster
# assets anywhere, not only the named docs is_doc lists. Not .svg: it can carry
# script. A plugin can't import another's code, so keep the lists in step.
DOCS_ONLY_EXT = DOC_EXT + (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".webp",
    ".pdf",
)
DOCS_ONLY_NAMES = {"LICENSE", "NOTICE", "CHANGELOG", "COPYING"}
# Except where an agent loads the file and acts on it (sdlc's carry uses the same
# segments): a command or skill prompt is code to its agent, and a plain review
# of one keeps every aspect.
AGENT_EXECUTED_SEGMENTS = {
    "commands",
    "skills",
    "agents",
    "hooks",
    "prompts",
    "templates",
    "extensions",
    "scripts",
    ".claude",
    ".claude-plugin",
    ".codex",
    ".cursor",
    ".github",
    ".githooks",
    ".pi",
}


def is_docs_only_path(path):
    """True for a file a docs-only diff may hold (sdlc's classifier, minus
    agent-executed locations)."""
    if is_doc(path):
        return True
    if AGENT_EXECUTED_SEGMENTS & set(path.split("/")[:-1]):
        return False
    name = os.path.basename(path)
    return name in DOCS_ONLY_NAMES or name.lower().endswith(DOCS_ONLY_EXT)


def _json(text):
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _exports(pkg):
    """{subpath: target string} from a package.json `exports` field. A
    string or a conditions object at the top level is the "." subpath."""
    raw = pkg.get("exports")
    if raw is None:
        return {}
    if isinstance(raw, str) or (
        isinstance(raw, dict) and raw and not any(k.startswith(".") for k in raw)
    ):
        raw = {".": raw}
    if not isinstance(raw, dict):
        return {}
    return {k: _target(v) for k, v in raw.items()}


def _target(value):
    """The file a subpath resolves to for a plain import, best effort."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("bun", "import", "default", "node", "require", "types"):
            if key in value:
                return _target(value[key])
        for v in value.values():
            t = _target(v)
            if t:
                return t
    return ""


def _bin(pkg):
    raw = pkg.get("bin")
    if isinstance(raw, str):
        name = pkg.get("name", "")
        return {name.split("/")[-1] or "(bin)": raw}
    return dict(raw) if isinstance(raw, dict) else {}


def _keyed_changes(label, old, new):
    items = []
    for key in sorted(set(old) | set(new)):
        if key not in old:
            items.append((f"{label} {key} (new)", new[key]))
        elif key not in new:
            items.append((f"{label} {key} (removed)", None))
        elif old[key] != new[key]:
            items.append((f"{label} {key} (changed)", new[key]))
    return items


def package_json_surface(path, old_text, new_text):
    """[item], and the HEAD side's export targets."""
    old, new = _json(old_text), _json(new_text)
    if new is None:
        return [f"{path} (unparseable JSON)"], {}
    old = old or {}
    prefix = "" if path == "package.json" else f"{path} "
    items = []
    for label, getter in (
        ("exports", _exports),
        ("bin", _bin),
        ("peer", lambda p: p.get("peerDependencies") or {}),
    ):
        for item, target in _keyed_changes(prefix + label, getter(old), getter(new)):
            if target and label != "peer":
                item += f" at {_resolve(path, target)}"
            items.append(item)
    if old.get("version") != new.get("version") and new.get("version"):
        was = old.get("version") or "none"
        items.append(f"{prefix}version {was} -> {new['version']}")
    targets = {}
    for sub, target in _exports(new).items():
        if target:
            targets[_resolve(path, target)] = sub
    return items, targets


def _resolve(manifest, target):
    base = os.path.dirname(manifest)
    return os.path.normpath(os.path.join(base, target)).replace(os.sep, "/")


def _toml_section(text, name):
    out, inside = {}, False
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside = stripped == f"[{name}]"
            continue
        if inside:
            m = re.match(r"""^["']?([\w.\-]+)["']?\s*=\s*(.+)$""", stripped)
            if m:
                out[m.group(1)] = m.group(2).strip().strip("\"'")
    return out


def pyproject_surface(path, old_text, new_text):
    prefix = "" if path == "pyproject.toml" else f"{path} "
    items = [
        i
        for i, _ in _keyed_changes(
            prefix + "script",
            _toml_section(old_text, "project.scripts"),
            _toml_section(new_text, "project.scripts"),
        )
    ]
    old_v = _toml_section(old_text, "project").get("version")
    new_v = _toml_section(new_text, "project").get("version")
    if new_v and old_v != new_v:
        items.append(f"{prefix}version {old_v or 'none'} -> {new_v}")
    return items


def exported_names(text):
    """Names a JS/TS module exports at top level. `export { a, b as c }`
    lists may span lines; `export *` counts as one name."""
    text = text or ""
    names = set()
    for m in EXPORT_LIST.finditer(text):
        body = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)
        body = re.sub(r"//[^\n]*", "", body)
        for part in body.split(","):
            part = re.sub(r"^type\s+", "", part.strip())
            if part:
                names.add(part.split(" as ")[-1].strip())
    # ponytail: `export default <expr>` and anonymous default classes/functions are not counted; count them if a review misses a changed default export
    for line in text.splitlines():
        m = EXPORT_DECL.match(line)
        if m:
            names.add(m.group(1))
            continue
        m = EXPORT_STAR.match(line)
        if m:
            names.add(m.group(1) or f"* from {m.group(2)}")
    return names


def entry_surface(path, subpath, old_text, new_text):
    old, new = exported_names(old_text), exported_names(new_text)
    items = []
    added, removed = sorted(new - old), sorted(old - new)
    where = f"{path} (subpath {subpath})"
    for names, what in ((added, "new"), (removed, "removed")):
        if names:
            full = f"{where} exports {', '.join(names)} ({what})"
            short = f"{path} {len(names)} {what} export{'s' if len(names) > 1 else ''}"
            items.append((full, short))
    return items


def docs_rules(wt):
    """[(file, heading, line)] for docs-rule headings in AGENTS.md and
    CLAUDE.md, skipping fenced code and sdlc's own managed block, plus any
    heading the block's `- rules: FILE "Heading"` pointer names (sdlc 4.37)."""
    found, pointed = [], []
    for name in ("AGENTS.md", "CLAUDE.md"):
        lines = (_new_text(wt, None, name) or "").splitlines()
        fenced = managed = False
        for n, line in enumerate(lines, 1):
            if line.strip() == "<!-- sdlc:begin -->":
                managed = True
            elif line.strip() == "<!-- sdlc:end -->":
                managed = False
                continue
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            if managed and line.strip().startswith("- rules:"):
                pointed += re.findall(r'(\S+) "(.+?)"(?=;|\s*$)', line)
            m = None if fenced or managed else RULE_HEADING.match(line)
            if m:
                found.append((name, m.group(2).strip(), n))
    return found + _pointed_rules(wt, pointed, found)


def _headings(lines):
    """(line number, text) for each markdown heading outside fenced code and
    sdlc's managed block."""
    fenced = managed = False
    for n, line in enumerate(lines, 1):
        if line.strip() in ("<!-- sdlc:begin -->", "<!-- sdlc:end -->"):
            managed = line.strip() == "<!-- sdlc:begin -->"
        elif line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not (fenced or managed) and line.startswith("#"):
            yield n, line.lstrip("#").strip()


def _pointed_rules(wt, pointed, found):
    """[(file, heading, line)] for each pointed heading the scan didn't
    already find and that is still a heading in its file, outside fences and
    the managed block. A path leaving the worktree names nothing."""
    seen, extra = {f[:2] for f in found}, []
    for name, heading in pointed:
        if os.path.isabs(name) or os.path.normpath(name).startswith(".."):
            continue
        lines = (_new_text(wt, None, name) or "").splitlines()
        hits = [n for n, x in _headings(lines) if x == heading]
        if (name, heading) not in seen and hits:
            seen.add((name, heading))
            extra.append((name, heading, hits[0]))
    return extra


def _manifest_surface(wt, files, base_commit, head):
    """(items, export targets, doc dirs) from the changed manifests."""
    items, targets, doc_dirs = [], {}, [""]
    for path in files:
        name = os.path.basename(path)
        if name not in ("package.json", "pyproject.toml") or _in_fixture(path):
            continue
        old, new = _old_text(wt, base_commit, path), _new_text(wt, head, path)
        if new is None:
            continue
        if os.path.dirname(path) not in doc_dirs:
            doc_dirs.append(os.path.dirname(path))
        if name == "package.json":
            found, t = package_json_surface(path, old, new)
            items += [(i, i.split(" at ")[0]) for i in found]
            targets.update(t)
        else:
            items += [(i, i) for i in pyproject_surface(path, old, new)]
    return items, targets, doc_dirs


def _entry_surface_items(wt, files, targets, base_commit, head):
    """Items for changed entry files and new modules under pattern subpaths."""
    items = []
    added = set(changed_files(wt, base_commit, head, "--diff-filter=A"))
    for path in files:
        if path in targets and path.endswith(ENTRY_EXT):
            old, new = _old_text(wt, base_commit, path), _new_text(wt, head, path)
            items += entry_surface(path, targets[path], old, new)
            continue
        if path not in added:
            continue
        for target, sub in targets.items():
            if "*" in target and fnmatch.fnmatchcase(path, target):
                item = (
                    f"exports {_pattern_subpath(sub, target, path)} (new, under {sub})"
                )
                items.append((f"{item} at {path}", item))
                break
    return items


def _docs_list(wt, files, doc_dirs):
    """[(doc path, touched)]: each manifest dir's README/CHANGELOG, the root's
    AGENTS/CLAUDE, and every other changed doc."""
    docs = []
    for d in doc_dirs:
        names = ("README.md", "CHANGELOG.md") + (
            ("AGENTS.md", "CLAUDE.md") if not d else ()
        )
        for name in names:
            rel = f"{d}/{name}" if d else name
            if os.path.exists(os.path.join(wt, rel)) or rel in files:
                docs.append((rel, rel in files))
    for path in files:
        if is_doc(path) and path not in dict(docs):
            docs.append((path, True))
    return docs


def _built_targets(wt, targets):
    """[(subpath, target)] for export targets git ignores (build output);
    one merely absent, or a folder export, is not build output."""
    plain = sorted(t for t in targets if "*" not in t)
    if not plain:
        return []
    proc = _run_git(wt, "check-ignore", "--", *plain)
    # Exit 1 is "none ignored"; only 128 is a failure.
    if proc.returncode not in (0, 1):
        raise GitError(proc.stderr.strip() or "git check-ignore failed")
    ignored = set(proc.stdout.splitlines())
    return [(targets[t], t) for t in plain if t in ignored]


def collect(wt, base=None):
    """The dict main() prints from; `surface` holds (full, brief) pairs.
    Raises GitError when git can't diff."""
    if base:
        base_commit = git(wt, "merge-base", base, "HEAD").strip()
        head = "HEAD"
    else:
        base_commit, head = "HEAD", None
    files = changed_files(wt, base_commit, head)
    items, targets, doc_dirs = _manifest_surface(wt, files, base_commit, head)
    # The root manifest's subpaths count even when it is unchanged: a new
    # name in an existing entry file (rootstock#71) or a new module under a
    # pattern subpath (`"./*": "./src/*.ts"`) changes the surface on its own.
    root_pkg = _new_text(wt, head, "package.json")
    if root_pkg is not None and "package.json" not in files:
        for sub, target in _exports(_json(root_pkg) or {}).items():
            if target:
                targets.setdefault(_resolve("package.json", target), sub)
    items += _entry_surface_items(wt, files, targets, base_commit, head)
    docs = _docs_list(wt, files, doc_dirs)
    return {
        "files": files,
        "surface": items,
        "built": _built_targets(wt, targets),
        "rules": docs_rules(wt),
        "docs": docs,
        "docs_only": bool(files) and all(is_docs_only_path(p) for p in files),
    }


def render(result):
    surface = result["surface"]
    if surface:
        short = "; ".join(brief for _, brief in surface[:SUMMARY_CAP])
        if len(surface) > SUMMARY_CAP:
            short += f"; +{len(surface) - SUMMARY_CAP} more"
    else:
        short = "none"
    unread = result.get("built", [])
    if unread:
        short += f"; {len(unread)} export target{'s' if len(unread) > 1 else ''} git-ignored, names not read"
    rules = "; ".join(f'{f} "{h}" (line {n})' for f, h, n in result["rules"])
    out = [f"docs|surface: {short}|rule: {rules or 'none found'}"]
    if surface:
        out.append("surface:")
        out += [f"- {full}" for full, _ in surface]
    if unread:
        out.append(
            "git-ignored export targets (build output; new names behind them are not listed):"
        )
        out += [f"- {sub} -> {target}" for sub, target in unread[:SUMMARY_CAP]]
        if len(unread) > SUMMARY_CAP:
            out.append(f"- +{len(unread) - SUMMARY_CAP} more")
    if result["docs"]:
        out.append("docs:")
        out += [
            f"- {p}: {'touched' if t else 'not touched'}" for p, t in result["docs"]
        ]
    if result["docs_only"]:
        out.append("docs-only: yes")
    return "\n".join(out)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    wt, base = ".", None
    while argv:
        flag = argv.pop(0)
        if flag in ("--worktree", "--path") and argv:
            wt = argv.pop(0)
        elif flag == "--base" and argv:
            base = argv.pop(0)
        else:
            print(
                f"usage: docs_surface.py [--worktree PATH] [--base REF] ({flag}?)",
                file=sys.stderr,
            )
            return 2
    try:
        print(render(collect(wt, base)))
    except GitError as exc:
        print(f"[grumpy] docs_surface.py: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
