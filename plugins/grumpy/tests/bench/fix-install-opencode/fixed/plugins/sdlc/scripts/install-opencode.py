#!/usr/bin/env python3
"""Add sharpen's OpenCode plugins to an `opencode.json`, or take them out.

OpenCode loads a plugin from an absolute file path listed in its config's
`plugin` array (it doesn't expand `~`, and skips a path it can't load without
an error). This script writes those paths for the sharpen checkout it lives
in, so a setup step, such as one in a Ramp Inspect sandbox image, can run:

    git clone https://github.com/buritica/sharpen /opt/sharpen
    python3 /opt/sharpen/plugins/sdlc/scripts/install-opencode.py --global

Targets (pick one; `--global` is the default):
    --global          ${XDG_CONFIG_HOME:-~/.config}/opencode/opencode.json
    --project DIR     DIR/opencode.json, to commit with the repo
    --config PATH     any other file

Options:
    --guardrails      also add sdlc-guardrails (the opt-in main-branch guard);
                      a later run keeps it while the file lists it, and only
                      `--uninstall`, then a fresh install, drops it
    --uninstall       remove every sharpen entry instead
    --check           change nothing; exit 0 when the file lists this
                      checkout's plugins and they exist, else 1

Exit 2 means the file can't be read as plain JSON or can't be written; the
script then prints what to do by hand: the entries to add (install) or look
for (`--check`), or the pattern of entries to remove (`--uninstall`).

Entries from another sharpen checkout are replaced, so running it again after
moving the clone leaves one set, and sdlc-guardrails stays when the file
already lists it, so a plain rerun after a `git pull` doesn't drop the guard
(`--uninstall` then a fresh install takes it out). Other plugin entries and
keys are kept. A file that isn't plain JSON (an `opencode.jsonc` with
comments, say) is never rewritten: the script exits 2 and prints what to do
by hand.

Stdlib only.
"""

import argparse
import json
import os
import re
import stat
import sys

# plugins/sdlc/scripts/ -> the checkout's plugins/ directory.
PLUGINS_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
CORE = (("sdlc", "sdlc.ts"), ("grumpy", "grumpy.ts"))
GUARDRAILS = (("sdlc-guardrails", "guardrails.ts"),)
# Any sharpen plugin file, from this checkout or another one.
SHARPEN_ENTRY = re.compile(
    r"/plugins/(?:sdlc|grumpy|sdlc-guardrails)/opencode/[\w-]+\.ts$"
)
# The sdlc-guardrails plugin file, from this checkout or another one.
GUARD_ENTRY = re.compile(r"/plugins/sdlc-guardrails/opencode/[\w-]+\.ts$")


def plugin_paths(guardrails=False):
    return [
        os.path.join(PLUGINS_DIR, name, "opencode", f)
        for name, f in CORE + (GUARDRAILS if guardrails else ())
    ]


def global_config():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return config_in(os.path.join(base, "opencode"))


def config_in(directory):
    """The config file OpenCode reads in `directory`: `opencode.jsonc` when
    only that exists (so main refuses it rather than writing a second file
    beside it), else `opencode.json`."""
    jsonc = os.path.join(directory, "opencode.jsonc")
    json_path = os.path.join(directory, "opencode.json")
    if os.path.exists(jsonc) and not os.path.exists(json_path):
        return jsonc
    return json_path


def _entry_path(entry):
    """The path of a `plugin` entry: a string, or [string, options]."""
    if isinstance(entry, list) and entry and isinstance(entry[0], str):
        return entry[0]
    return entry if isinstance(entry, str) else None


def is_sharpen(entry):
    path = _entry_path(entry)
    return bool(path) and bool(SHARPEN_ENTRY.search(path.replace("\\", "/")))


def is_guard(entry):
    """Whether a `plugin` entry is sdlc-guardrails, from any checkout."""
    path = _entry_path(entry)
    return bool(path) and bool(GUARD_ENTRY.search(path.replace("\\", "/")))


def lists_guardrails(config):
    """Whether `config` already lists sdlc-guardrails, from any checkout."""
    plugins = config.get("plugin")
    return isinstance(plugins, list) and any(is_guard(e) for e in plugins)


# A JSON string, or a `//` or `/* */` comment, matched together: a `//`
# inside a string is then not a comment, and a commented-out entry is not a
# string.
_STRING_OR_COMMENT = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/', re.S)


def names_guardrails(path):
    """Whether the file at `path` names an sdlc-guardrails entry, read as
    text: for a file that isn't plain JSON (a JSONC with comments, say),
    where lists_guardrails has no config to look in. Only a string that
    is_guard accepts counts, as in lists_guardrails, so a commented-out
    guard doesn't. None when the file can't be read, so whether it names
    the guard is unknown."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    for m in _STRING_OR_COMMENT.finditer(text):
        if not m.group().startswith('"'):
            continue
        try:
            entry = json.loads(m.group())
        except ValueError:
            continue
        if is_guard(entry):
            return True
    return False


def merged(config, paths):
    """`config` with every sharpen entry replaced by `paths` (none when
    `paths` is empty). Other entries keep their order."""
    out = dict(config)
    kept = [e for e in config.get("plugin") or [] if not is_sharpen(e)]
    out["plugin"] = kept + list(paths)
    if not out["plugin"]:
        del out["plugin"]
    return out


def read_config(path):
    """(config dict, None) or (None, why it can't be rewritten)."""
    if not os.path.exists(path):
        return {}, None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except ValueError as e:
        return None, f"{path} is not plain JSON ({e})"
    except OSError as e:
        return None, f"can't read {path} ({e})"
    if not isinstance(data, dict):
        return None, f"{path} is not a JSON object"
    if not isinstance(data.get("plugin", []), list):
        return None, f"{path} has a `plugin` that is not a list"
    return data, None


def check(config, paths):
    """Problems with an installed config, as a list of strings."""
    listed = [_entry_path(e) for e in config.get("plugin") or []]
    problems = [f"not listed: {p}" for p in paths if p not in listed]
    problems += [f"missing on disk: {p}" for p in paths if not os.path.isfile(p)]
    return problems


def target_path(args):
    if args.config:
        return os.path.abspath(args.config)
    if args.project:
        return config_in(os.path.abspath(args.project))
    return global_config()


def write_config(path, config):
    """Replace `path` atomically. A symlink (a dotfiles checkout) is written
    through, not replaced, and the old file's mode is kept: opencode.json can
    hold provider API keys, so a 0600 file must not come back 0644."""
    real = os.path.realpath(path)
    os.makedirs(os.path.dirname(real), exist_ok=True)
    # ponytail: no lock, and one fixed temp name; take a lock file if two setup steps are ever seen writing the same opencode.json at once
    tmp = real + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
            f.write("\n")
        if os.path.exists(real):
            os.chmod(tmp, stat.S_IMODE(os.stat(real).st_mode))
        os.replace(tmp, real)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


REFUSAL_ADVICE = {
    "install": "Add these to its `plugin` array by hand",
    "uninstall": "Remove sharpen's entries (paths ending in "
    "plugins/<plugin>/opencode/<name>.ts) from its `plugin` array by hand",
    "check": "Look for these in its `plugin` array by hand",
}


def refuse(why, paths, mode="install"):
    """Exit 2, the code for every file this script won't or can't rewrite,
    with what to do by hand in this `mode` (install, uninstall or check)."""
    listed = (
        "" if mode == "uninstall" else "".join(f"  {json.dumps(x)}\n" for x in paths)
    )
    sys.stderr.write(
        f"install-opencode: {why}. {REFUSAL_ADVICE[mode]}"
        + (":\n" + listed if listed else ".\n")
    )
    return 2


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Add sharpen's OpenCode plugins to opencode.json."
    )
    where = p.add_mutually_exclusive_group()
    where.add_argument(
        "--global",
        dest="glob",
        action="store_true",
        help="the user's opencode.json (the default)",
    )
    where.add_argument(
        "--project", metavar="DIR", help="DIR/opencode.json, to commit with the repo"
    )
    where.add_argument("--config", metavar="PATH", help="any other file")
    p.add_argument(
        "--guardrails",
        action="store_true",
        help="also add sdlc-guardrails, the opt-in main-branch guard; a later run "
        "keeps it while the file lists it, and only --uninstall then a fresh "
        "install drops it",
    )
    what = p.add_mutually_exclusive_group()
    what.add_argument(
        "--uninstall", action="store_true", help="remove every sharpen entry instead"
    )
    what.add_argument(
        "--check",
        action="store_true",
        help="change nothing; exit 0 when the file lists this checkout's plugins "
        "(a listed guard counts) and they exist, else 1",
    )
    args = p.parse_args(argv)

    path = target_path(args)
    mode = "uninstall" if args.uninstall else "check" if args.check else "install"
    config, problem = read_config(path)
    # True or False, or None when the file can't be read to tell.
    guard = args.guardrails or (
        lists_guardrails(config) if config is not None else names_guardrails(path)
    )
    if problem or path.endswith(".jsonc"):
        why = problem or f"{path} is JSONC, and rewriting it would drop its comments"
        if guard is None:
            # Listing a guard the file may not name beats dropping one it does.
            guard = True
            if mode != "uninstall":
                why += (
                    "; whether it lists sdlc-guardrails is unknown, so it is included"
                )
        return refuse(why, plugin_paths(guard), mode)
    paths = plugin_paths(guard)

    if args.check:
        problems = check(config, paths)
        if guard and not args.guardrails and f"not listed: {paths[-1]}" in problems:
            # The guard is wanted because of an entry the file already holds,
            # not because anyone asked: say so, or a check that was green
            # before the guard counted reads as a demand from nowhere.
            problems.append(
                "sdlc-guardrails is wanted because the file lists it from another "
                "checkout (a stale path); run the installer once to replace it"
            )
        for line in problems:
            print(f"install-opencode: {line}")
        if not problems:
            print(f"install-opencode: {path} lists sharpen's plugins")
        return 1 if problems else 0

    new = merged(config, [] if args.uninstall else paths)
    if new == config:
        print(f"install-opencode: {path} already up to date")
        return 0
    try:
        write_config(path, new)
    except OSError as e:
        return refuse(f"can't write {path} ({e})", paths, mode)
    if args.uninstall:
        print(f"install-opencode: removed sharpen from {path}")
        return 0
    names = ", ".join(n for n, _ in CORE + (GUARDRAILS if guard else ()))
    kept = (
        " (sdlc-guardrails kept: the file listed it)"
        if guard and not args.guardrails
        else ""
    )
    print(f"install-opencode: wrote {names} to {path}{kept}")
    print("Restart OpenCode to load them; `opencode debug skill` lists the skills.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
