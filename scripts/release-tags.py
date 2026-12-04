#!/usr/bin/env python3
"""Tag each plugin release: `<plugin>-v<version>` at the commit that bumped it.

    release-tags.py [--remote origin]          list the missing tags
    release-tags.py [--remote origin] --push   create and push them

A version's commit is the oldest commit on HEAD's first-parent history whose
.claude-plugin/marketplace.json carries that version for that plugin: the tag
names the commit that bumped the version, and a recipe can pin `sdlc-v4.29.0`
instead of a bare commit. The Release tags workflow runs `--push` each time CI
passes on main, so a tag is only created by a run after CI passed on main at
or after that commit. The tagged commit itself may not have passed CI: a bump
that broke CI and was fixed by a later merge is tagged at the bump.

Which versions get a tag:

- the plugin's current version, when it has no tag;
- every version the plugin was bumped to after the commit of its newest
  existing tag, when it has no tag. So once a plugin has a tag, a run that was
  cancelled or finished out of order leaves no gap: the next green run fills it.

A plugin with no tag yet gets only its current version, not its whole history:
if its first runs fail across two bumps, the earlier version is never tagged.
Tags are lightweight and never moved: one that already exists is left
where it is, wherever it points. The history walk needs a full clone
(`fetch-depth: 0` in CI).

Existing tags are read from the remote (`git ls-remote`), not the local clone,
whose tags can lag behind the remote's. Exit 0 when nothing is missing or every
missing tag was pushed; 1 when git fails, or when marketplace.json at HEAD
can't be read or lists no plugin versions (rather than report all tagged).
"""

import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKETPLACE = ".claude-plugin/marketplace.json"


class ReleaseTagsError(Exception):
    """A reason to exit 1 that isn't a failed git command."""


def _git(*args):
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout


def _versions_at(sha):
    """{plugin: version} in marketplace.json at `sha`, or None if unreadable."""
    try:
        plugins = json.loads(_git("show", f"{sha}:{MARKETPLACE}"))["plugins"]
        return {p["name"]: p["version"] for p in plugins}
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        return None


def introductions():
    """{plugin: [(version, sha), ...]} oldest first: where each version first
    appears on HEAD's first-parent history."""
    shas = _git("log", "--first-parent", "--format=%H", "--", MARKETPLACE).split()
    intro = {}
    seen = set()
    for sha in reversed(shas):
        versions = _versions_at(sha)
        for name, version in (versions or {}).items():
            if (name, version) not in seen:
                seen.add((name, version))
                intro.setdefault(name, []).append((version, sha))
    return intro


def remote_tags(remote):
    """{tag: commit sha} on the remote. An annotated tag's peeled `^{}` line
    names its commit, so it wins over the tag object's own sha."""
    tags = {}
    for line in _git("ls-remote", "--tags", remote).splitlines():
        sha, _, ref = line.partition("\t")
        if not ref.startswith("refs/tags/"):
            continue
        name = ref[len("refs/tags/") :]
        if name.endswith("^{}"):
            tags[name[:-3]] = sha
        else:
            tags.setdefault(name, sha)
    return tags


def missing_tags(existing):
    """[(tag, sha), ...] to create, in marketplace order then history order."""
    current = _versions_at("HEAD")
    if not current:
        raise ReleaseTagsError(
            f"no plugin versions in {MARKETPLACE} at HEAD"
            " (missing, unparsable or empty); nothing checked"
        )
    intro = introductions()
    # Position on the first-parent chain, 0 = HEAD: lower is newer.
    position = {
        sha: i
        for i, sha in enumerate(_git("rev-list", "--first-parent", "HEAD").split())
    }
    out = []
    for name, version in current.items():
        history = intro.get(name, [])
        tagged = [
            position[existing[f"{name}-v{v}"]]
            for v, _ in history
            if existing.get(f"{name}-v{v}") in position
        ]
        newest = min(tagged) if tagged else None
        for v, sha in history:
            tag = f"{name}-v{v}"
            if tag in existing:
                continue
            if v == version or (newest is not None and position[sha] < newest):
                out.append((tag, sha))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--push", action="store_true", help="push missing tags")
    args = parser.parse_args(argv)
    try:
        missing = missing_tags(remote_tags(args.remote))
        if not missing:
            print("every plugin version is tagged")
            return 0
        if not args.push:
            print("\n".join(f"{t} {sha[:12]}" for t, sha in missing))
            return 0
        refspecs = [f"{sha}:refs/tags/{t}" for t, sha in missing]
        # --atomic: every tag lands or none does, so a rejected one can't leave
        # half a run behind.
        subprocess.run(
            ["git", "push", "--atomic", args.remote, *refspecs], cwd=ROOT, check=True
        )
    except subprocess.CalledProcessError as exc:
        print(f"release-tags: {exc}: {exc.stderr or ''}".rstrip(), file=sys.stderr)
        return 1
    except ReleaseTagsError as exc:
        print(f"release-tags: {exc}", file=sys.stderr)
        return 1
    for t, sha in missing:
        print(f"tagged {t} at {sha[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
