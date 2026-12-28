"""A38 floor re-pin contract — _diag.py in EXPECTED_MANAGED_SCRIPTS (H14/I2).

The unified installation-view helper scripts/_diag.py is auto-delivered via the
scripts/*.py glob, so it was deliberately UNFLOORED in A37 W3. H14/I2 (with the
operator word «делай») sanctions re-pinning it into the managed floor: foreign or
older packages that lack it must then be REFUSED by the composition gate BEFORE
any write. A34 commit-ordering precedent honored: the re-pin is committed BEFORE
the verification battery (a floored-but-uncommitted file flips the HEAD-pinned
dist-sync acceptance fixtures).
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1]
if str(PRODUCT) not in sys.path:
    sys.path.insert(0, str(PRODUCT))

from scripts._delivery import EXPECTED_MANAGED_SCRIPTS  # noqa: E402


def _make_package(root: Path, include_diag: bool):
    pkg = root / "pkg"
    (pkg / "scripts").mkdir(parents=True)
    (pkg / "skills").mkdir(parents=True)
    for src in sorted((PRODUCT / "scripts").glob("*.py")):
        if src.name == "_diag.py" and not include_diag:
            continue
        shutil.copy(src, pkg / "scripts" / src.name)
    for d in sorted((PRODUCT / "skills").iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            dst = pkg / "skills" / d.name
            dst.mkdir()
            shutil.copy(d / "SKILL.md", dst / "SKILL.md")
    shutil.copy(PRODUCT / "plugin.json", pkg / "plugin.json")
    attic = root / "attic"
    (attic / ".attic").mkdir(parents=True)
    return pkg, attic


def _check(pkg: Path, attic: Path):
    proc = subprocess.run(
        [sys.executable, str(PRODUCT / "scripts" / "update_attic.py"),
         "check", "--source", str(pkg), "--target", str(attic), "--json"],
        capture_output=True, text=True,
    )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise AssertionError(f"no JSON: {proc.stdout!r} {proc.stderr!r}")


class TestManagedFloorDiag(unittest.TestCase):
    def test_diag_is_floored(self):
        self.assertIn("_diag.py", EXPECTED_MANAGED_SCRIPTS)

    def test_package_without_diag_refused_by_floor(self):
        with tempfile.TemporaryDirectory() as td:
            pkg, attic = _make_package(Path(td), include_diag=False)
            data = _check(pkg, attic)
            self.assertEqual(data.get("status"), "REFUSED_SOURCE_COMPOSITION", data)
            self.assertIn("_diag.py", str(data.get("reason", "")))

    def test_package_with_diag_not_refused_for_diag(self):
        with tempfile.TemporaryDirectory() as td:
            pkg, attic = _make_package(Path(td), include_diag=True)
            data = _check(pkg, attic)
            if data.get("status") == "REFUSED_SOURCE_COMPOSITION":
                self.assertNotIn("_diag.py", str(data.get("reason", "")))


if __name__ == "__main__":
    unittest.main()