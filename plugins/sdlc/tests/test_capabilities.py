#!/usr/bin/env python3
"""Stdlib tests for portable capability manifests."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)

import capabilities  # noqa: E402


def manifest(**overrides):
    data = {
        "protocol_version": "1",
        "provider": {"name": "unit-test"},
        "capabilities": ["test", "lint", "typecheck"],
    }
    data.update(overrides)
    return data


class ManifestValidationTest(unittest.TestCase):
    def test_valid_manifest_normalizes_capability_order(self):
        result = capabilities.validate_manifest(
            manifest(capabilities=["typecheck", "lint", "test"])
        )
        self.assertEqual(result["capabilities"], ["lint", "test", "typecheck"])

    def test_missing_or_incorrect_protocol_version_fails(self):
        for value in (None, 1, "2"):
            with self.subTest(value=value):
                data = manifest()
                if value is None:
                    data.pop("protocol_version")
                else:
                    data["protocol_version"] = value
                with self.assertRaisesRegex(ValueError, "protocol_version"):
                    capabilities.validate_manifest(data)

    def test_empty_provider_name_fails(self):
        for value in ("", "   ", None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "provider.name"):
                    capabilities.validate_manifest(manifest(provider={"name": value}))

    def test_duplicate_capability_fails(self):
        with self.assertRaisesRegex(ValueError, "duplicates"):
            capabilities.validate_manifest(
                manifest(capabilities=["test", "lint", "test"])
            )

    def test_unknown_capability_fails(self):
        with self.assertRaisesRegex(ValueError, "unknown capability"):
            capabilities.validate_manifest(
                manifest(capabilities=["test", "lint", "typecheck", "reviw"])
            )

    def test_unknown_extension_survives(self):
        result = capabilities.validate_manifest(
            manifest(**{"x-host": {"review": "/review"}})
        )
        self.assertEqual(result["x-host"], {"review": "/review"})


if __name__ == "__main__":
    unittest.main()
