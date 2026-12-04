#!/usr/bin/env python3
"""
Validate the sharpen marketplace for internal consistency.

Pure stdlib. Run from anywhere:
    python3 scripts/check-marketplace.py

Checks, per plugin listed in .claude-plugin/marketplace.json:
  - the plugin source directory exists
  - it has .claude-plugin/plugin.json and the JSON parses
  - the version in marketplace.json matches the plugin's own plugin.json
    (this is the drift that has to be bumped by hand in two places)
  - the name matches the directory's plugin.json name
  - every commands/*.md file has YAML-ish frontmatter with a description
  - any hooks/hooks.json parses, referenced hook scripts exist, their event
    names are recognized (warn only — this checker's allowlist may lag a new
    event), and every referenced .py script's imports resolve (stdlib or a
    same-directory sibling — this repo's hook scripts are pure stdlib by
    convention, so anything else means a script survived a sibling's deletion)

  - every plugin path in commands/*.md, skills/*/SKILL.md and
    skills/*/references/*.md is spelled
    `${<PLUGIN>_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}` with the plugin's own
    prefix: never a bare or unbraced `$CLAUDE_PLUGIN_ROOT` (empty in Claude
    Code's agent shell) and never another plugin's variable (see
    docs/hosts.md, "Plugin roots in skill text")
  - every `skills/<name>/references/<file>.md` path a commands/*.md file
    cites exists in that plugin: a command reads those files on demand, and
    one that is missing sends every run down its "could not read" fallback
  - docs/hosts.md's support matrix matches plugins/sdlc/scripts/hosts.py
  - every prose sentence that lists two or more native hosts names all of
    them (HOSTS in hosts.py), apart from an explicit allowlist of deliberate
    subsets (HOST_LIST_ALLOWLIST)
  - no two listed plugins ship a skill (skills/<name>/SKILL.md) of the same
    name: pi and OpenCode register skills by bare name, so one would shadow
    the other with no error
  (these last three run once, repo-wide, not per plugin: the host-list check
  scans every Markdown file outside its skipped paths)

Also flags plugin directories present on disk but absent from the
marketplace listing (easy to forget when adding a plugin).

Exit 0 if clean, 1 if any error. Warnings alone do not fail the run.
"""

import ast
import functools
import importlib.util
import json
import os
import re
import sys
import sysconfig

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKETPLACE = os.path.join(ROOT, ".claude-plugin", "marketplace.json")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import frontmatter  # noqa: E402 — needs sys.path set first (see above)

# generate-skill.py's filename has a dash, so it can't be `import`ed
# normally — load it the same way plugins/sdlc/tests/test_gate.py already
# loads dash-named scripts like record-gate.py, rather than shelling out to
# a subprocess and re-parsing its printed output as an API contract.
_generate_skill_spec = importlib.util.spec_from_file_location(
    "generate_skill", os.path.join(ROOT, "scripts", "generate-skill.py")
)
generate_skill = importlib.util.module_from_spec(_generate_skill_spec)
_generate_skill_spec.loader.exec_module(generate_skill)

# sys.stdlib_module_names needs Python 3.10+. The hooks promise to work on
# "any box with python3", and macOS's system python3 is 3.9, so older
# interpreters fall back to _is_stdlib_by_location() instead of skipping
# the check.
STDLIB_MODULE_NAMES = getattr(sys, "stdlib_module_names", None)
_SYS_PATHS = sysconfig.get_paths()
_STDLIB_DIRS = tuple(
    {os.path.realpath(_SYS_PATHS[k]) for k in ("stdlib", "platstdlib")}
)


def _is_stdlib_by_location(mod):
    """Pre-3.10 fallback: a top-level module is stdlib when it is built in,
    frozen, or resolves to a file under the interpreter's stdlib directory
    (and not its site-packages). find_spec on a top-level name locates the
    module without importing it."""
    if mod in sys.builtin_module_names:
        return True
    try:
        spec = importlib.util.find_spec(mod)
    except (ImportError, ValueError):
        return False
    if spec is None:
        return False
    if spec.origin in ("built-in", "frozen"):
        return True
    locations = [spec.origin] if spec.origin else []
    locations += list(spec.submodule_search_locations or [])
    for loc in locations:
        real = os.path.realpath(loc)
        if {"site-packages", "dist-packages"} & set(real.split(os.sep)):
            continue
        if any(real.startswith(d + os.sep) for d in _STDLIB_DIRS):
            return True
    return False


def _is_stdlib(mod):
    if STDLIB_MODULE_NAMES is not None:
        return mod in STDLIB_MODULE_NAMES
    return _is_stdlib_by_location(mod)


errors = []
warnings = []


def err(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        err("missing file: {}".format(os.path.relpath(path, ROOT)))
    except ValueError as e:
        err("invalid JSON in {}: {}".format(os.path.relpath(path, ROOT), e))
    return None


def frontmatter_description(md_path):
    """Return the description from a command's frontmatter, or None. Uses
    frontmatter.py (see generate-skill.py) rather than its own regex, so a
    folded multi-line description (most grumpy commands) or a quoted one
    (most sdlc commands) are both read the same way generate-skill.py reads
    them — a separate regex here previously only grabbed the first line of
    a folded description, which could silently diverge from what actually
    gets generated."""
    try:
        with open(md_path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    try:
        front_text, _ = frontmatter.split(text)
        description = frontmatter.parse(front_text).get("description")
    except ValueError:
        return None
    return description or None


def check_commands(plugin_dir, name):
    cmd_dir = os.path.join(plugin_dir, "commands")
    if not os.path.isdir(cmd_dir):
        return
    for fn in sorted(os.listdir(cmd_dir)):
        if not fn.endswith(".md"):
            continue
        rel = os.path.join(name, "commands", fn)
        if frontmatter_description(os.path.join(cmd_dir, fn)) is None:
            # "Missing" covers both a genuinely absent `description:` field
            # and frontmatter that failed to parse at all — check_skills
            # (below) re-parses the same file and reports the precise parse
            # error separately when that's the actual cause.
            err("{}: command has no usable frontmatter description".format(rel))


# Hook events Claude Code actually dispatches. A typo'd event name (e.g.
# "PreToolUser") parses as valid JSON and just never fires — nothing else in
# this repo would catch that, since it only fails at hook-runtime, silently.
KNOWN_HOOK_EVENTS = {
    "PreToolUse",
    "PostToolUse",
    "Notification",
    "UserPromptSubmit",
    "Stop",
    "SubagentStop",
    "PreCompact",
    "SessionStart",
    "SessionEnd",
}


def check_hooks(plugin_dir, name):
    hooks_json = os.path.join(plugin_dir, "hooks", "hooks.json")
    if not os.path.isfile(hooks_json):
        return
    data = load_json(hooks_json)
    if not data:
        return
    # A warning, not an error: KNOWN_HOOK_EVENTS is this checker's best
    # knowledge, not Claude Code's own source of truth, and a false error
    # here would block a legitimate new event this list hasn't caught up to.
    for event in data.get("hooks", {}):
        if event not in KNOWN_HOOK_EVENTS:
            warn(
                '{}: hooks.json has unrecognized event "{}" — typo, or a '
                "new event this checker's allowlist needs updating for?".format(
                    name, event
                )
            )
    # Collect referenced scripts and confirm they exist on disk.
    blob = json.dumps(data)
    scripts = set(re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/(\S+?\.(?:sh|py))", blob))
    for ref in scripts:
        script = os.path.join(plugin_dir, ref)
        if not os.path.isfile(script):
            err("{}: hooks.json references missing script {}".format(name, ref))
        elif ref.endswith(".py"):
            check_local_imports(script, ref, name)


def check_skills(plugin_dir, name):
    """Every commands/*.md file's derived skills/<name>/SKILL.md (see
    generate-skill.py) must be up to date. A plugin with no commands/ dir
    has nothing to check. Catches OSError alongside ValueError (a file
    vanishing or becoming unreadable between the glob and the open, e.g. a
    permissions change or a symlink race) for the same reason every other
    check_* in this file does: one bad file should collect an error, not
    crash the whole marketplace check with a raw traceback."""
    if not os.path.isdir(os.path.join(plugin_dir, "commands")):
        return
    for command_path in generate_skill.commands_in(plugin_dir):
        try:
            ok, message = generate_skill.check_one(command_path)
        except (OSError, ValueError) as e:
            err("{}: {}: {}".format(name, command_path, e))
            continue
        if not ok:
            err("{}: {}".format(name, message))


# Each plugin's own root variable, exported by its pi extension. A plugin not
# listed here gets its name upper-cased with dashes as underscores.
PLUGIN_ROOT_PREFIX = {
    "sdlc": "SDLC",
    "grumpy": "GRUMPY",
    "sdlc-guardrails": "GUARDRAILS",
}
SHARED_ROOT_REF = re.compile(r"\$\{?CLAUDE_PLUGIN_ROOT\b\}?")
# Underscores and digits allowed: a plugin named `foo-bar` has the prefix
# `FOO_BAR`, which `[A-Z]+` would never capture.
OWN_ROOT_REF = re.compile(r"\$\{?([A-Z][A-Z0-9_]*)_PLUGIN_ROOT\b")


def _root_prefix(name):
    return PLUGIN_ROOT_PREFIX.get(name, name.upper().replace("-", "_"))


def plugin_root_problems(text, name):
    """(line, message) for every plugin path in `text` not spelled with
    `name`'s own variable first. Prose naming the variable without a `$`
    (`CLAUDE_PLUGIN_ROOT`) is fine; only expansions are checked."""
    prefix = _root_prefix(name)
    want = "${%s_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT}}" % prefix
    lead = "${%s_PLUGIN_ROOT:-" % prefix
    problems = []
    for m in SHARED_ROOT_REF.finditer(text):
        start = m.start() - len(lead)
        if start < 0 or text[start : start + len(want)] != want:
            line = text.count("\n", 0, m.start()) + 1
            problems.append((line, "plugin path must be spelled " + want))
    for m in OWN_ROOT_REF.finditer(text):
        if m.group(1) == prefix:
            # The own variable alone (`$SDLC_PLUGIN_ROOT/...`, `${SDLC_PLUGIN_ROOT}`)
            # is empty on Claude Code and Codex: only the full fallback form works.
            if not text.startswith(want, m.start()):
                line = text.count("\n", 0, m.start()) + 1
                problems.append((line, "plugin path must be spelled " + want))
        elif m.group(1) != "CLAUDE":
            line = text.count("\n", 0, m.start()) + 1
            problems.append(
                (
                    line,
                    "uses another plugin's root variable ${}_PLUGIN_ROOT".format(
                        m.group(1)
                    ),
                )
            )
    # A malformed fallback trips both loops on the same spot; report it once.
    return sorted(set(problems))


def _skill_reference_files(skills_dir):
    """Every hand-written skills/<name>/references/*.md under `skills_dir`.
    Unlike SKILL.md these are not generated, so the checks that skip generated
    files must still read them."""
    paths = []
    if not os.path.isdir(skills_dir):
        return paths
    for skill in sorted(os.listdir(skills_dir)):
        refs = os.path.join(skills_dir, skill, "references")
        if os.path.isdir(refs):
            paths.extend(
                os.path.join(refs, fn)
                for fn in sorted(os.listdir(refs))
                if fn.endswith(".md") and os.path.isfile(os.path.join(refs, fn))
            )
    return paths


def check_plugin_roots(plugin_dir, name):
    paths = []
    for sub_dir, pattern in (("commands", None), ("skills", "SKILL.md")):
        base = os.path.join(plugin_dir, sub_dir)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if (pattern and fn == pattern) or (not pattern and fn.endswith(".md")):
                    paths.append(os.path.join(dirpath, fn))
    paths.extend(_skill_reference_files(os.path.join(plugin_dir, "skills")))
    for path in sorted(paths):
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except (OSError, ValueError) as e:
            err("{}: {}: {}".format(name, path, e))
            continue
        for line, message in plugin_root_problems(text, name):
            err(
                "{}: {}:{}: {}".format(name, os.path.relpath(path, ROOT), line, message)
            )


REFERENCE_PATH = re.compile(r"skills/[\w.-]+/references/[\w.-]+\.md")


def check_reference_files(plugin_dir, name):
    """Every concrete skills/<name>/references/<file>.md a command cites must
    exist under the plugin. A placeholder such as `<file>` is not a path."""
    commands = os.path.join(plugin_dir, "commands")
    if not os.path.isdir(commands):
        return
    for fn in sorted(os.listdir(commands)):
        if not fn.endswith(".md"):
            continue
        path = os.path.join(commands, fn)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except (OSError, ValueError) as e:
            err("{}: {}: {}".format(name, path, e))
            continue
        for ref in sorted(set(REFERENCE_PATH.findall(text))):
            if not os.path.isfile(os.path.join(plugin_dir, ref)):
                err(
                    "{}: {} cites {}, which does not exist".format(
                        name, os.path.relpath(path, ROOT), ref
                    )
                )


@functools.lru_cache(maxsize=None)
def _load_hosts():
    """plugins/sdlc/scripts/hosts.py as a module, or None when it is absent.
    Loaded once: the matrix and host-list checks both read it. Missing while
    docs/hosts.md exists is an error, so CI can't pass having checked neither."""
    hosts_py = os.path.join(ROOT, "plugins", "sdlc", "scripts", "hosts.py")
    if not os.path.isfile(hosts_py):
        if os.path.isfile(os.path.join(ROOT, "docs", "hosts.md")):
            err(
                "plugins/sdlc/scripts/hosts.py: missing, so docs/hosts.md and "
                "the prose host lists go unchecked"
            )
        return None
    spec = importlib.util.spec_from_file_location("sharpen_hosts", hosts_py)
    hosts = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(hosts)
    except Exception as e:
        err("plugins/sdlc/scripts/hosts.py: {}: {}".format(type(e).__name__, e))
        return None
    return hosts


def check_hosts_matrix():
    """docs/hosts.md's generated table must match hosts.HOSTS."""
    doc = os.path.join(ROOT, "docs", "hosts.md")
    hosts = _load_hosts()
    if hosts is None:
        return
    try:
        with open(doc, encoding="utf-8") as f:
            text = f.read()
        fresh = hosts.splice_matrix(text)
    except (OSError, ValueError) as e:
        err("docs/hosts.md: {}".format(e))
        return
    if fresh != text:
        err(
            "docs/hosts.md: support matrix is stale; run "
            "python3 plugins/sdlc/scripts/hosts.py --write docs/hosts.md"
        )


# Prose host lists. A sentence that lists two or more native hosts ("on Claude
# Code and pi a host event sweeps") must name every native host in `HOSTS`,
# so a host added there can't be left out of the prose. A sentence that names a
# subset on purpose goes in HOST_LIST_ALLOWLIST as (path, a fragment of that
# sentence); an entry whose file no longer has that sentence is an error, so
# the list stays as small as the docs need. A fragment is matched against the
# normalized sentence (code spans cut to a space, link text only, emphasis
# stripped, whitespace collapsed): copy it from the error message, not the
# Markdown source. Not scanned: history (CHANGELOG.md,
# UPDATE.md), any `skills/` directory (generated SKILL.md files) apart from
# its hand-written `skills/<name>/references/*.md`, which are scanned, `tests/`
# under plugins/ (bench fixtures), and hidden directories (.git, .sharpen,
# .claude, a .venv). scripts/tests/ is scanned.
# ponytail: fragments kept here, far from the docs, fail CI twice on a copy edit; move to an inline <!-- host-subset --> marker beside the sentence if this list passes 15 entries or a docs PR fails on a stale fragment twice
HOST_LIST_ALLOWLIST = (
    # Each names the hosts a statement is true of: the two with TS adapters,
    # the two that read hooks/hooks.json, the ones with a given gap.
    ("docs/hosts.md", "pi and OpenCode show the auto-init hook's output"),
    ("docs/hosts.md", "pi and OpenCode run the scripts through one runner"),
    ("docs/hosts.md", "Codex and pi: no rule about"),
    # prove-chain.py: the hosts it can load a checkout copy into, and the ones
    # still awaiting a real-model run.
    ("docs/hosts.md", "Claude Code, pi and OpenCode load a copy"),
    ("docs/hosts.md", "still to run are OpenCode and Codex"),
    ("docs/opencode.md", "as on Codex and pi"),
    ("plugins/grumpy/README.md", "as on Codex and pi"),
    ("plugins/sdlc/README.md", "which the pi and OpenCode grumpy adapters export"),
    (
        "plugins/sdlc/README.md",
        "(Claude Code's and Codex's version-nested plugin cache",
    ),
    (
        "scripts/tests/fixtures/hook-payloads/README.md",
        "pi and OpenCode have no fixtures here",
    ),
)
# ponytail: UPDATE.md is skipped whole because its upgrade list is history; scan its top section if a current-release note there ever names a host subset
HOST_LIST_SKIP_FILES = {"CHANGELOG.md", "UPDATE.md"}
HOST_LIST_SKIP_DIRS = {"node_modules", "skills"}
# A fence's run and what follows it; it closes only on a run of the same
# character at least as long with nothing after it (CommonMark).
_CODE_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_CODE_SPAN = re.compile(r"`[^`]*`")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# `*`/`_` runs that open or close emphasis; a `_` inside a word (pr_paths) stays.
_EMPHASIS = re.compile(r"(?<!\w)[*_]+|[*_]+(?!\w)")
_BLOCK_START = re.compile(r"^\s*([-*+|#>]|\d+\.)\s")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_BLOCKQUOTE = re.compile(r"^\s*> ?")
_HEADING = re.compile(r"^\s*#{1,6}(\s+|$)")
_TABLE_ROW = re.compile(r"^\s*\|")
_TABLE_DELIMITER = re.compile(r"^[\s:-]*$")
_LIST_MARKER = re.compile(r"^\s*([-*+>]|\d+\.)\s+")
# ponytail: splits after "e.g." too; handle abbreviations if a host list right after one is found slipping past the check
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _closes_fence(fence, fenced):
    """Whether the fence-shaped line `fence` closes the open run `fenced`:
    the same character, a run at least as long, nothing after it."""
    return bool(
        fence
        and fence.group(1)[0] == fenced[0]
        and len(fence.group(1)) >= len(fenced)
        and not fence.group(2).strip()
    )


def _table_or_heading(line, n):
    """The (line, text) paragraphs a heading or table row stands for: the
    heading text, or each non-empty cell; a delimiter row gives none."""
    if _HEADING.match(line):
        return [(n, _HEADING.sub("", line).strip())]
    cells = [c.strip() for c in line.split("|")]
    if all(_TABLE_DELIMITER.match(c) for c in cells):
        return []
    return [(n, c) for c in cells if c]


def _paragraphs(text):
    """([(line, paragraph)], line of an unclosed fence or 0) for the prose of a
    Markdown file: code fences dropped, wrapped lines joined, a heading and
    each table cell a paragraph of its own, `line` 1-based."""
    paragraphs, current, fenced = [], [], None  # fenced: the open fence's run
    fence_line = start = 0
    # A comment becomes a space plus one NUL per newline it held, so the
    # lines after it keep their numbers.
    text = _HTML_COMMENT.sub(lambda m: " " + "\0" * m.group(0).count("\n"), text)
    next_line = 1
    for line in text.splitlines():
        n, next_line = next_line, next_line + 1 + line.count("\0")
        # A blockquote line reads as a plain line, so a quote can wrap.
        line = _BLOCKQUOTE.sub("", line.replace("\0", ""), count=1)
        fence = _CODE_FENCE.match(line)
        if fenced:
            if _closes_fence(fence, fenced):
                fenced = None
            continue
        # A backtick run with a backtick after it is inline code, not a fence.
        if fence and not (fence.group(1)[0] == "`" and "`" in fence.group(2)):
            fenced = fence.group(1)
            fence_line = n
            continue
        # A heading is a paragraph of its own, and so is each table cell; a
        # table's delimiter row (only `-`, `:` and spaces) is dropped.
        if _HEADING.match(line) or _TABLE_ROW.match(line):
            if current:
                paragraphs.append((start, " ".join(current)))
            current = []
            paragraphs.extend(_table_or_heading(line, n))
            continue
        if not line.strip() or _BLOCK_START.match(line):
            if current:
                paragraphs.append((start, " ".join(current)))
            current = [line.strip()] if line.strip() else []
            start = n
            continue
        if not current:
            start = n
        current.append(line.strip())
    if current:
        paragraphs.append((start, " ".join(current)))
    return paragraphs, (fence_line if fenced else 0)


def _prose_sentences(text, problems=None):
    """(line, sentence) for each sentence of a Markdown file's prose, `line`
    being the 1-based line its paragraph starts on. Code and link targets are
    cut out and wrapped lines joined, so a list split over two lines still
    reads as one list. When `problems` is a list, it also receives (line, message)
    for what hides prose from this scan: a code fence left open, and a
    paragraph with an odd number of backticks."""
    paragraphs, open_fence = _paragraphs(text)
    for start, para in paragraphs:
        if problems is not None and para.count("`") % 2:
            problems.append(
                (start, "unbalanced backtick; the paragraph is not checked")
            )
        para = _LIST_MARKER.sub("", para)
        para = _LINK.sub(r"\1", _CODE_SPAN.sub(" ", para))
        para = _EMPHASIS.sub("", para)
        para = re.sub(r"\s+", " ", para)
        for sentence in _SENTENCE_END.split(para):
            if sentence.strip():
                yield start, sentence.strip()
    if open_fence and problems is not None:
        problems.append(
            (open_fence, "unclosed code fence; nothing after it is checked")
        )


def host_list_problems(sentences, native):
    """(line, sentence, named hosts) for each of the prose `sentences`
    ((line, sentence) pairs from _prose_sentences) that lists two or more of
    the `native` hosts ({host: prose names}) without naming them all."""

    # Only a name's first letter may change case ("Pi" opens a sentence), so
    # "PI" and "/pi" in a URL are not the pi host.
    def fold(name):
        return name[:1].lower() + name[1:]

    name_to_host = {}
    for host, names in native.items():
        for n in names:
            name_to_host[fold(n)] = host
    alt = "|".join(
        "[{}{}]{}".format(n[0].upper(), n[0], re.escape(n[1:]))
        for n in sorted(name_to_host, key=len, reverse=True)
    )
    # `/` bounds a name too ("example.com/pi"), so the boundaries sit at the
    # ends of a list, not between names a separator joins ("Claude Code/pi").
    name = r"({})(?:'s)?".format(alt)
    sep = r"\)?(?:,\s*(?:\(?(?:and|or)\s+)?|\s+\(?(?:and|or)\s+|\s*/\s*)"
    listed = re.compile(
        r"(?<![\w/-]){name}(?:{sep}{name})+(?![\w/-])".format(name=name, sep=sep)
    )
    inner = re.compile(name)
    each = re.compile(r"(?<![\w/-]){}(?![\w/-])".format(name))
    problems = []
    for line, sentence in sentences:
        lists = [
            {name_to_host[fold(n)] for n in inner.findall(m.group(0))}
            for m in listed.finditer(sentence)
        ]
        if not any(len(hosts) >= 2 for hosts in lists):
            continue
        named = {name_to_host[fold(n)] for n in each.findall(sentence)}
        named.update(*lists)
        if named == set(native):
            continue
        problems.append((line, sentence, named))
    return problems


def _doc_files():
    """([(repo-relative path, text)], directories skipped) for the Markdown
    files the host-list check scans: skips history, generated SKILL.md files
    (but reads each skill's hand-written references/*.md), plugin tests and
    hidden directories. Undecodable bytes are replaced, not raised, so a
    stray non-UTF-8 file can't crash the whole check."""
    files, skipped = [], 0

    def read(path):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                files.append((rel, f.read()))
        except OSError as e:
            err("{}: {}".format(rel, e))

    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel_dir = os.path.relpath(dirpath, ROOT).replace(os.sep, "/")
        in_plugins = rel_dir.startswith("plugins")
        kept = sorted(
            d
            for d in dirnames
            if d not in HOST_LIST_SKIP_DIRS
            and not d.startswith(".")
            and not (d == "tests" and in_plugins)
        )
        skipped += len(dirnames) - len(kept)
        if "skills" in dirnames and "skills" not in kept:
            for path in _skill_reference_files(os.path.join(dirpath, "skills")):
                read(path)
        dirnames[:] = kept
        for fn in sorted(filenames):
            if fn.endswith(".md") and fn not in HOST_LIST_SKIP_FILES:
                read(os.path.join(dirpath, fn))
    return files, skipped


def check_host_lists():
    """Every prose host list in the docs names every native host in HOSTS."""
    hosts = _load_hosts()
    if hosts is None:
        return
    try:
        native = hosts.native_hosts()
    except ValueError as e:
        err("plugins/sdlc/scripts/hosts.py: {}".format(e))
        return
    by_path = {}
    for path, frag in HOST_LIST_ALLOWLIST:
        by_path.setdefault(path, []).append(frag)
    used = set()
    files, skipped = _doc_files()
    scanned = sum(
        _check_host_list_file(rel, text, native, by_path.get(rel, []), used)
        for rel, text in files
    )
    for path, frag in HOST_LIST_ALLOWLIST:
        if (path, frag) not in used and os.path.isfile(os.path.join(ROOT, path)):
            err(
                "HOST_LIST_ALLOWLIST: ({!r}, {!r}) matches no sentence; "
                "remove it (if every entry went stale at once, suspect the "
                "parser, not the docs)".format(path, frag)
            )
    print(
        "host lists: {} files, {} sentences, {} allowlist entries used, "
        "{} directories skipped".format(len(files), scanned, len(used), skipped)
    )


def _check_host_list_file(rel, text, native, frags, used):
    """Report one doc's host-list problems, adding the allowlist entries
    (`frags`, this file's fragments) that covered one to `used`. Returns the
    number of sentences scanned."""
    found = []
    sentences = list(_prose_sentences(text, found))
    for line, message in found:
        err("{}:{}: {}".format(rel, line, message))
    covered = {}
    for line, sentence, named in host_list_problems(sentences, native):
        # An entry counts as used only when it covers a real problem, so
        # one whose sentence now names every host shows up as stale.
        covering = [frag for frag in frags if frag in sentence]
        used.update((rel, frag) for frag in covering)
        for frag in covering:
            covered[frag] = covered.get(frag, 0) + 1
        if covering:
            continue
        missing = [native[h][0] for h in native if h not in named]
        err(
            '{}:{}: host list leaves out {}: "{}" (name every native '
            "host in plugins/sdlc/scripts/hosts.py, or add the sentence "
            "to HOST_LIST_ALLOWLIST in scripts/check-marketplace.py if "
            "the subset is deliberate, with the fragment copied from the "
            "quoted sentence as printed here, which is normalized)".format(
                rel, line, ", ".join(missing), sentence
            )
        )
    for frag, count in covered.items():
        if count > 1:
            err(
                "HOST_LIST_ALLOWLIST: ({!r}, {!r}) matches {} sentences; "
                "make the fragment specific to one".format(rel, frag, count)
            )
    return len(sentences)


# Extensions shell out to hook scripts by bare filename (runHook("name.py")
# / runGuard("name.py") / join(HOOKS_DIR, "name.py")). Match only `.py`
# filenames that appear as quoted string literals — actual call sites — and
# resolve them against both the `scripts/` and `hooks/` dirs below. A bare
# `.py` in prose or a backtick-wrapped comment ref is not a hook script the
# extension runs, so it must not trip the existence check.
PI_SCRIPT_REF = re.compile(r"['\"]([\w-]+\.py)['\"]")


def _glob_has_skill_dir(path):
    """True if `path` (a pi.skills entry, glob chars already handled by the
    caller) is a directory containing at least one SKILL.md under it, or a
    file ending in SKILL.md. pi loads skills by discovering SKILL.md; a
    manifest entry that points at a dir with none would silently load
    nothing, so the checker fails on it."""
    if os.path.isfile(path):
        return os.path.basename(path) == "SKILL.md"
    if not os.path.isdir(path):
        return False
    return any(
        fn == "SKILL.md" for dirpath, _dirs, files in os.walk(path) for fn in files
    )


def check_pi_manifests(plugin_dir, name, version):
    """pi support (docs/pi.md) lives in each plugin's package.json under a
    `pi` key, plus a top-level bundle package.json that is pi's analog of the
    marketplace listing. Claude users get hooks via hooks.json; pi users get
    them via a pi extension that shells out to the SAME pure-stdlib scripts,
    so the pi contract must not be allowed to rot silently:
      - every plugin has a package.json with a `pi` key
      - its `pi` version matches the plugin's own version (the pi analog of
        the two-place bump — now three)
      - every pi.skills entry resolves to a dir/file that pi will actually
        load as a skill, and every pi.extensions entry resolves to a file
      - every extension's referenced hook script (scripts/*.py for sdlc,
        hooks/_block-main-commits.py for guardrails) exists
    Errors are hard failures, matching the Claude-side checks above."""
    pj_path = os.path.join(plugin_dir, "package.json")
    pj = load_json(pj_path)
    if not pj:
        return
    if "pi" not in pj:
        err(
            "{}: package.json has no `pi` manifest (pi install won't work)".format(name)
        )
        return
    if pj.get("version") != version:
        err(
            "{}: pi package.json version drift (plugin.json='{}', "
            "package.json='{}')".format(name, version, pj.get("version"))
        )
    if "pi-package" not in pj.get("keywords", []):
        warn("{}: pi package.json is missing the 'pi-package' keyword".format(name))

    pi = pj["pi"]
    for entry in pi.get("skills", []):
        if entry.startswith("!"):
            continue  # exclusion — nothing to load, nothing to check
        target = os.path.normpath(os.path.join(plugin_dir, entry.lstrip("./")))
        if any(c in entry for c in "*?["):
            # A glob whose directory prefix must at least exist.
            prefix = os.path.dirname(target)
            if not os.path.isdir(prefix):
                err(
                    "{}: pi.skills entry '{}' glob prefix missing: {}".format(
                        name, entry, target
                    )
                )
            continue
        if not _glob_has_skill_dir(target):
            err(
                "{}: pi.skills entry '{}' resolves to {} with no SKILL.md".format(
                    name, entry, os.path.relpath(target, ROOT)
                )
            )

    for entry in pi.get("extensions", []):
        target = os.path.normpath(os.path.join(plugin_dir, entry.lstrip("./")))
        if not os.path.isfile(target):
            err(
                "{}: pi.extensions entry '{}' is not a file: {}".format(
                    name, entry, target
                )
            )
            continue
        check_adapter_script_refs(plugin_dir, name, target, "pi extension " + entry)


def check_adapter_script_refs(plugin_dir, name, path, label):
    """Every hook script a TS adapter (pi extension, OpenCode plugin) shells
    out to must still exist in the plugin's scripts/ or hooks/."""
    try:
        src = open(path, encoding="utf-8").read()
    except OSError as e:
        warn("{}: could not read {} ({})".format(name, label, e))
        return
    for ref in PI_SCRIPT_REF.findall(src):
        if any(
            os.path.isfile(os.path.join(plugin_dir, sub, ref))
            for sub in ("scripts", "hooks")
        ):
            continue
        err("{}: {} references missing hook script {}".format(name, label, ref))


def check_opencode_plugin(plugin_dir, name):
    """OpenCode support (docs/opencode.md): each plugin ships one plugin file
    at `opencode/<file>.ts`, which `opencode.json` names in its `plugin` list.
    Every hook script it runs must exist. OpenCode reads no manifest, so
    there is no version to keep in step."""
    oc_dir = os.path.join(plugin_dir, "opencode")
    entries = (
        sorted(f for f in os.listdir(oc_dir) if f.endswith(".ts"))
        if os.path.isdir(oc_dir)
        else []
    )
    if not entries:
        err("{}: no OpenCode plugin at opencode/*.ts (docs/opencode.md)".format(name))
    for f in entries:
        check_adapter_script_refs(
            plugin_dir, name, os.path.join(oc_dir, f), "OpenCode plugin opencode/" + f
        )


# The plugin whose version the top-level pi bundle carries. marketplace.json
# has no version of its own, and the bundle is sdlc plus what sdlc composes
# with, so it moves with sdlc (as it did when #49 created it).
BUNDLE_TRACKS = "sdlc"


def check_top_level_pi_bundle(listed=None):
    """The top-level package.json is pi's analog of marketplace.json: one
    `pi install` pulls in all three plugins. Its skills/extensions entries
    must resolve to real SKILL.md dirs / files (minus `!` exclusions), and
    its version must equal the marketplace's listed version of
    `BUNDLE_TRACKS` (when that plugin is listed)."""
    pkg = load_json(os.path.join(ROOT, "package.json"))
    if not pkg or "pi" not in pkg:
        err("top-level package.json has no `pi` manifest")
        return
    tracked = (listed or {}).get(BUNDLE_TRACKS)
    if tracked is not None and pkg.get("version") != tracked.get("version"):
        err(
            "top-level package.json: version drift (bundle='{}', "
            "marketplace {}='{}'); the pi bundle moves with {}".format(
                pkg.get("version"),
                BUNDLE_TRACKS,
                tracked.get("version"),
                BUNDLE_TRACKS,
            )
        )
    for entry in pkg["pi"].get("skills", []):
        if entry.startswith("!"):
            continue
        target = os.path.normpath(os.path.join(ROOT, entry.lstrip("./")))
        if not _glob_has_skill_dir(target):
            err(
                "top-level pi.skills entry '{}' resolves to {} with no SKILL.md".format(
                    entry, os.path.relpath(target, ROOT)
                )
            )
    for entry in pkg["pi"].get("extensions", []):
        target = os.path.normpath(os.path.join(ROOT, entry.lstrip("./")))
        if not os.path.isfile(target):
            err(
                "top-level pi.extensions entry '{}' is not a file: {}".format(
                    entry, target
                )
            )


def check_local_imports(script, ref, name):
    """A hook script that survives a sibling module's deletion only fails at
    hook-runtime, silently (each hook's own except-and-report pattern can't
    catch an ImportError raised before its own code runs). Flag any
    `import X`/`from X import ...` whose X is neither stdlib nor an existing
    same-directory file — this repo's hook scripts are pure stdlib plus
    same-plugin siblings by convention (see root CLAUDE.md), so anything
    else is exactly the drift this check exists to catch.

    Parsed with `ast`, not a regex over the raw text: a regex anchored on
    line-start also matches "from committing to main by habit" inside a
    docstring — this doesn't, since only real Import/ImportFrom nodes count."""
    try:
        with open(script) as f:
            source = f.read()
    except OSError as e:
        # check_hooks already confirmed this file exists, so a read failure
        # past that point is unexpected, not routine — say so rather than
        # skipping quietly.
        warn("{}: could not read {} to check its imports ({})".format(name, ref, e))
        return
    try:
        tree = ast.parse(source, filename=script)
    except SyntaxError:
        # Not this checker's job — CI's lint job (`ruff check`) already has
        # to parse every file, so a real syntax error surfaces there. Not a
        # substitute for that check, just not a second one.
        return
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])  # level > 0 is a relative import
    script_dir = os.path.dirname(script)
    for mod in sorted(mods):
        if mod == "__future__" or _is_stdlib(mod):
            continue
        if not os.path.isfile(os.path.join(script_dir, mod + ".py")):
            err(
                '{}: {} imports "{}", which is neither stdlib nor a sibling '
                "module in the same directory".format(name, ref, mod)
            )


def check_skill_name_collisions(plugin_dirs):
    """pi and OpenCode register skills by bare directory name, so a skill two
    plugins both ship loads once and the other copy is shadowed with no error.
    `plugin_dirs` maps each listed plugin's name to its directory."""
    owners = {}
    for name in sorted(plugin_dirs):
        skills_dir = os.path.join(plugin_dirs[name], "skills")
        if not os.path.isdir(skills_dir):
            continue
        for skill in sorted(os.listdir(skills_dir)):
            if os.path.isfile(os.path.join(skills_dir, skill, "SKILL.md")):
                owners.setdefault(skill, []).append(name)
    for skill, names in sorted(owners.items()):
        if len(names) > 1:
            err(
                "skill '{}' is shipped by more than one plugin ({}): pi and "
                "OpenCode register skills by bare name, so one shadows the "
                "other; rename one".format(skill, ", ".join(names))
            )


def main():
    market = load_json(MARKETPLACE)
    if not market:
        return _finish()

    listed = {}
    plugin_dirs = {}
    for entry in market.get("plugins", []):
        name = entry.get("name", "<unnamed>")
        listed[name] = entry
        source = entry.get("source", "")
        plugin_dir = os.path.normpath(os.path.join(ROOT, source))

        if not os.path.isdir(plugin_dir):
            err("{}: source dir does not exist: {}".format(name, source))
            continue
        plugin_dirs[name] = plugin_dir

        pj = load_json(os.path.join(plugin_dir, ".claude-plugin", "plugin.json"))
        if not pj:
            continue

        if pj.get("name") != name:
            err(
                "{}: name mismatch (marketplace='{}', plugin.json='{}')".format(
                    name, name, pj.get("name")
                )
            )

        mv, pv = entry.get("version"), pj.get("version")
        if mv != pv:
            err(
                "{}: version drift (marketplace='{}', plugin.json='{}')".format(
                    name, mv, pv
                )
            )

        check_commands(plugin_dir, name)
        check_hooks(plugin_dir, name)
        check_skills(plugin_dir, name)
        check_plugin_roots(plugin_dir, name)
        check_reference_files(plugin_dir, name)
        check_pi_manifests(plugin_dir, name, pv)
        check_opencode_plugin(plugin_dir, name)

    check_top_level_pi_bundle(listed)
    check_hosts_matrix()
    check_host_lists()
    check_skill_name_collisions(plugin_dirs)

    # Plugin dirs on disk but not in the marketplace listing.
    plugins_root = os.path.join(ROOT, "plugins")
    if os.path.isdir(plugins_root):
        for d in sorted(os.listdir(plugins_root)):
            pj_path = os.path.join(plugins_root, d, ".claude-plugin", "plugin.json")
            if os.path.isfile(pj_path):
                pj = load_json(pj_path)
                if pj and pj.get("name") not in listed:
                    warn(
                        "plugins/{} exists on disk but is not listed in "
                        "marketplace.json".format(d)
                    )

    return _finish()


def _finish():
    for w in warnings:
        print("WARN: {}".format(w))
    for e in errors:
        print("ERROR: {}".format(e))
    if errors:
        print("\nmarketplace check FAILED ({} error(s))".format(len(errors)))
        return 1
    print("marketplace check OK ({} warning(s))".format(len(warnings)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
