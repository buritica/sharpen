#!/usr/bin/env python3
"""Portable capability manifest validation.

This module is deliberately host-neutral: callers provide declared capability
data; it does not inspect Claude commands, sibling plugin files, or process
state. Unknown manifest fields survive so adapters can attach `x-` metadata,
but unknown capability names are rejected to avoid falsely promising support.
"""

import json

KNOWN_CAPABILITIES = frozenset(
    {
        "plan",
        "simplify",
        "review",
        "imagine",
        "fix",
        "test",
        "lint",
        "typecheck",
        "ship",
    }
)


def validate_manifest(data):
    """Validate the documented v1 structural subset and return a normalized dict.

    The return value preserves all input fields, including unknown and `x-`
    extension keys, while normalizing `capabilities` into sorted deterministic
    form for storage and comparisons.
    """
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    if data.get("protocol_version") != "1":
        raise ValueError('manifest protocol_version must be "1"')

    provider = data.get("provider")
    if not isinstance(provider, dict):
        raise ValueError("manifest provider must be an object")
    name = provider.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("manifest provider.name must be a non-empty string")

    capabilities = data.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        raise ValueError("manifest capabilities must be a non-empty array")
    if len(capabilities) != len(set(capabilities)):
        raise ValueError("manifest capabilities must not contain duplicates")
    unknown = [c for c in capabilities if c not in KNOWN_CAPABILITIES]
    if unknown:
        raise ValueError(
            "manifest contains unknown capability "
            f"{unknown[0]!r}; valid capabilities: {', '.join(sorted(KNOWN_CAPABILITIES))}"
        )

    normalized = dict(data)
    normalized["capabilities"] = sorted(capabilities)
    return normalized


def load_manifest(path):
    """Load and validate a manifest from an explicit path.

    Raises ValueError with the path included so CLI callers can surface one
    actionable message without adding their own context.
    """
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"{path}: {e}") from e
    try:
        return validate_manifest(data)
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from e
