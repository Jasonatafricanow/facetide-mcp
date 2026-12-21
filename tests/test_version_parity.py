"""Guard against version drift across pyproject.toml, package __version__, and server.json."""

from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path

import facetide

ROOT = Path(__file__).resolve().parents[1]


class VersionParityTest(unittest.TestCase):
    def test_manifest_versions_stay_in_sync(self) -> None:
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        version = pyproject["project"]["version"]
        self.assertEqual(facetide.__version__, version)

        server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(server["version"], version)
        oci_pkgs = [p for p in server.get("packages", []) if p.get("registryType") == "oci"]
        self.assertTrue(oci_pkgs, "server.json must declare an OCI package entry")
        for pkg in oci_pkgs:
            self.assertTrue(pkg["identifier"].endswith(f":{version}"), pkg["identifier"])

        pypi_pkgs = [p for p in server.get("packages", []) if p.get("registryType") == "pypi"]
        self.assertTrue(pypi_pkgs, "server.json must declare a PyPI package entry")
        for pkg in pypi_pkgs:
            self.assertEqual(pkg["version"], version)

        gemini_ext = json.loads((ROOT / "gemini-extension.json").read_text(encoding="utf-8"))
        self.assertEqual(gemini_ext["version"], version)


if __name__ == "__main__":
    unittest.main()
