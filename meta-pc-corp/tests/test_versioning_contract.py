"""A37 W4 contract — four-parameter versioning (auditor report, 2026-12-28).

The manifests must expose FOUR independent versioning parameters so the global
plugin can update independently of individual attics with an explicit
compatibility check:

    product_version        — the shipped product release (== legacy "version")
    build_id               — 12-hex build marker of the release commit
    adapter_api_version    — OpenCode adapter API generation (plugin apiVersion)
    workspace_schema_version — attic workspace layout generation

The legacy "version" field is RETAINED (equal to product_version) so existing
consumers and the integrity pin keep working; the new parameters are additive.
Fail-closed: a package whose adapter_api_version or workspace_schema_version is
outside the supported set must be REFUSED by update_attic before any write.
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1]
MANIFESTS = [
    PRODUCT / "plugin.json",
    PRODUCT / ".claude-plugin" / "plugin.json",
    PRODUCT / ".cursor-plugin" / "plugin.json",
    PRODUCT / "gemini-extension.json",
]
BUILD_ID_RE = re.compile(r"^[0-9a-f]{12}$")
SUPPORTED_ADAPTER_API = {2}
SUPPORTED_WORKSPACE_SCHEMA = {1}


def _manifest(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestVersioningParameters(unittest.TestCase):
    def test_all_manifests_carry_four_parameters_consistent(self):
        for path in MANIFESTS:
            data = _manifest(path)
            self.assertIn("product_version", data, path.name)
            self.assertIn("build_id", data, path.name)
            self.assertIn("adapter_api_version", data, path.name)
            self.assertIn("workspace_schema_version", data, path.name)
            self.assertEqual(data["product_version"], data.get("version"), path.name)
            self.assertRegex(str(data["build_id"]), BUILD_ID_RE, path.name)
            self.assertIn(data["adapter_api_version"], SUPPORTED_ADAPTER_API, path.name)
            self.assertIn(data["workspace_schema_version"], SUPPORTED_WORKSPACE_SCHEMA, path.name)

    def test_check_package_reports_versioning_block(self):
        proc = subprocess.run(
            [sys.executable, str(PRODUCT / "scripts" / "check_package.py"),
             "--package", str(PRODUCT), "--json"],
            capture_output=True, text=True, cwd=str(PRODUCT),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        block = data.get("versioning")
        self.assertIsInstance(block, dict)
        self.assertEqual(block.get("product_version"), _manifest(MANIFESTS[0])["product_version"])
        self.assertTrue(block.get("consistent"), block)
        self.assertIn(block.get("adapter_api_version"), SUPPORTED_ADAPTER_API)
        self.assertIn(block.get("workspace_schema_version"), SUPPORTED_WORKSPACE_SCHEMA)


class TestUpdateCompatibilityRefusals(unittest.TestCase):
    """update_attic must refuse (fail-closed, before any write) a package whose
    adapter API or workspace schema generation is unsupported."""

    def _write_pkg(self, root: Path, **overrides) -> Path:
        pkg = root / "pkg"
        pkg.mkdir(parents=True)
        base = _manifest(MANIFESTS[0])
        base.update(overrides)
        (pkg / "plugin.json").write_text(json.dumps(base), encoding="utf-8")
        (pkg / "scripts").mkdir()
        for name in ("update_attic.py", "_delivery.py", "init_attic.py", "check_package.py"):
            (pkg / "scripts" / name).write_text(
                (PRODUCT / "scripts" / name).read_text(encoding="utf-8"),
                encoding="utf-8",
            )
        return pkg

    def _write_attic(self, root: Path) -> Path:
        attic = root / "attic"
        (attic / ".attic").mkdir(parents=True)
        return attic

    def _run_check(self, pkg: Path, attic: Path):
        proc = subprocess.run(
            [sys.executable, str(PRODUCT / "scripts" / "update_attic.py"),
             "check", "--source", str(pkg), "--target", str(attic), "--json"],
            capture_output=True, text=True,
        )
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            self.fail(f"update_attic check produced no JSON: {proc.stdout!r} {proc.stderr!r}")

    def test_unsupported_adapter_api_version_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = self._run_check(self._write_pkg(root, adapter_api_version=1), self._write_attic(root))
            self.assertNotEqual(data.get("status"), "UP_TO_DATE", data)
            self.assertIn("INCOMPATIBLE", str(data.get("status", "")) + str(data.get("reason", "")))

    def test_unsupported_workspace_schema_version_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = self._run_check(self._write_pkg(root, workspace_schema_version=99), self._write_attic(root))
            self.assertNotEqual(data.get("status"), "UP_TO_DATE", data)
            self.assertIn("INCOMPATIBLE", str(data.get("status", "")) + str(data.get("reason", "")))

    def test_supported_package_not_refused_on_versioning(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = self._run_check(self._write_pkg(root), self._write_attic(root))
            self.assertNotIn("INCOMPATIBLE", str(data.get("status", "")) + str(data.get("reason", "")))


if __name__ == "__main__":
    unittest.main()