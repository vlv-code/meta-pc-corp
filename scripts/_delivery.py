"""Single source of truth for meta-pc-corp delivery composition, local manifest,
and user-profile attic trust registry (W3 / W4 / W5 / W6 / W8).

Shared across init_attic, inspect_attic, repair_attic, update_attic,
check_package, sync_dist_branch, and the OpenCode adapter.

Zero external dependencies: Python 3.10+ stdlib only.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DELIVERY_EXCLUDED_SCRIPTS,
        ATTIC_DIR,
        atomic_write_text,
        is_attic_delivery_excluded,
        normalize_relpath,
        utc_now_iso,
    )
except ImportError:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DELIVERY_EXCLUDED_SCRIPTS,
        ATTIC_DIR,
        atomic_write_text,
        is_attic_delivery_excluded,
        normalize_relpath,
        utc_now_iso,
    )

PRODUCT_PACKAGE_NAME = "meta-pc-corp"
IDENTITY_MANIFEST_NAME = "plugin.json"
MANIFEST_FORMAT_VERSION = 1
MANIFEST_RELPATH = f"{ATTIC_DIR}/manifest.json"
TRUST_REGISTRY_ENV = "META_PC_CORP_TRUST_REGISTRY"
_SKIP_WALK_DIRS = frozenset({"__pycache__", ".git"})

EXPECTED_MANAGED_SCRIPTS = frozenset(
    {
        "__init__.py",
        "_common.py",
        "_delivery.py",
        "_privacy.py",
        "_realstate.py",
        "_toolcards.py",
        "_workpolicy.py",
        "build_index.py",
        "check_access.py",
        "check_boundaries.py",
        "check_git_metadata.py",
        "check_package.py",
        "check_privacy.py",
        "compact_memory.py",
        "curate_inbox.py",
        "export_sanitized.py",
        "init_attic.py",
        "inspect_attic.py",
        "pref_ledger.py",
        "recall.py",
        "record_exp.py",
        "repair_attic.py",
        "task_ledger.py",
        "triage_incident.py",
        "tune_attic.py",
        "update_attic.py",
    }
)

EXPECTED_MANAGED_SKILLS = frozenset(
    {
        "curate-attic",
        "export-sanitized",
        "ground-attic",
        "harvest-artifact",
        "init-attic",
        "push-to-hive-attic",
        "record-experience",
        "scan-attic",
        "triage-attic",
        "tune-attic",
        "update-attic",
    }
)

EXPECTED_MANAGED_HOOKS = frozenset(
    {
        "dispatch.py",
        "install.py",
        "hooks.json",
        "README.md",
    }
)

EXPECTED_MANAGED_ADAPTERS = frozenset(
    {
        "opencode/bridge.py",
        "opencode/plugin.js",
        "opencode/README.md",
    }
)

MANAGED_COMPONENTS = ("scripts", "skills", "hooks", "adapters")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_normalized_payload(path: Path) -> tuple[bool, str, bytes]:
    """Read UTF-8 text with LF normalization, or raw bytes for binary files."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
        return True, text, text.encode("utf-8")
    except UnicodeDecodeError:
        return False, "", raw


def is_managed_relpath(relpath: str) -> bool:
    """Explicit allowlist for managed runtime files inside an attic workspace.

    Never turns arbitrary paths from a manifest into write permission (W6 #2).
    """
    if "\x00" in relpath:
        return False
    parts = relpath.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if parts[0] != ATTIC_DIR:
        return False
    if relpath == MANIFEST_RELPATH:
        return True
    if "__pycache__" in parts or parts[-1].endswith(".pyc"):
        return False
    if len(parts) == 3 and parts[1] == "scripts" and parts[2].endswith(".py"):
        return not is_attic_delivery_excluded(parts[2])
    if len(parts) >= 3 and parts[1] in ("skills", "hooks", "adapters"):
        return True
    return False


def component_for_relpath(relpath: str) -> str | None:
    if relpath == MANIFEST_RELPATH:
        return "manifest"
    parts = relpath.split("/")
    if len(parts) >= 3 and parts[0] == ATTIC_DIR and parts[1] in MANAGED_COMPONENTS:
        return parts[1]
    return None


def read_package_metadata(pkg: Path) -> dict[str, Any]:
    """Read plugin.json identity metadata from a product package root."""
    manifest = Path(pkg) / IDENTITY_MANIFEST_NAME
    if not manifest.is_file():
        return {}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def is_product_package(pkg: Path) -> bool:
    """True when ``pkg/plugin.json`` identifies meta-pc-corp."""
    data = read_package_metadata(pkg)
    return data.get("name") == PRODUCT_PACKAGE_NAME


def _walk_component_files(base_dir: Path) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    if not base_dir.is_dir():
        return items
    for dirpath, dirnames, filenames in os.walk(base_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            full = Path(dirpath) / name
            if not full.is_file():
                continue
            rel = normalize_relpath(full, base_dir)
            items.append((full, rel))
    items.sort(key=lambda pair: pair[1])
    return items


def collect_delivery_items(
    source_pkg: Path,
    *,
    include_optional: bool = True,
) -> list[tuple[Path, str, str]]:
    """Collect ``(src_path, dest_rel, component)`` across the unified delivery set.

    Components:
      - ``scripts``: ``scripts/*.py`` excluding dev-only tools -> ``.attic/scripts/<name>``
      - ``skills``: ``skills/<skill>/**`` -> ``.attic/skills/<skill>/<rel>``
      - ``hooks``: ``hooks/**`` -> ``.attic/hooks/<rel>``
      - ``adapters``: ``adapters/**`` -> ``.attic/adapters/<rel>``
    """
    src_root = Path(source_pkg).resolve()
    out: list[tuple[Path, str, str]] = []

    scripts_dir = src_root / "scripts"
    if scripts_dir.is_dir():
        for src in sorted(scripts_dir.glob("*.py"), key=lambda p: p.name):
            if not src.is_file() or is_attic_delivery_excluded(src.name):
                continue
            dest_rel = f"{ATTIC_DIR}/scripts/{src.name}"
            if is_managed_relpath(dest_rel):
                out.append((src, dest_rel, "scripts"))

    skills_dir = src_root / "skills"
    if skills_dir.is_dir():
        for folder in sorted(skills_dir.iterdir(), key=lambda p: p.name):
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            for full, rel_in in _walk_component_files(folder):
                dest_rel = f"{ATTIC_DIR}/skills/{folder.name}/{rel_in}"
                if is_managed_relpath(dest_rel):
                    out.append((full, dest_rel, "skills"))

    if include_optional:
        hooks_dir = src_root / "hooks"
        if hooks_dir.is_dir():
            for full, rel_in in _walk_component_files(hooks_dir):
                dest_rel = f"{ATTIC_DIR}/hooks/{rel_in}"
                if is_managed_relpath(dest_rel):
                    out.append((full, dest_rel, "hooks"))

        adapters_dir = src_root / "adapters"
        if adapters_dir.is_dir():
            for full, rel_in in _walk_component_files(adapters_dir):
                dest_rel = f"{ATTIC_DIR}/adapters/{rel_in}"
                if is_managed_relpath(dest_rel):
                    out.append((full, dest_rel, "adapters"))

    out.sort(key=lambda item: item[1])
    return out


def verify_source_inventory(
    pkg: Path,
    *,
    require_hooks: bool = False,
    require_adapters: bool = False,
) -> dict[str, list[str]]:
    """Verify the pinned managed composition of ``pkg``.

    Returns dict of missing items per component; empty lists mean valid.
    """
    pkg_res = Path(pkg).resolve()
    scripts_dir = pkg_res / "scripts"
    present_scripts = (
        {
            p.name
            for p in scripts_dir.glob("*.py")
            if p.is_file() and not is_attic_delivery_excluded(p.name)
        }
        if scripts_dir.is_dir()
        else set()
    )
    missing_scripts = sorted(EXPECTED_MANAGED_SCRIPTS - present_scripts)

    skills_dir = pkg_res / "skills"
    missing_skills: list[str] = []
    for name in sorted(EXPECTED_MANAGED_SKILLS):
        if not (skills_dir / name / "SKILL.md").is_file():
            missing_skills.append(name)

    missing_hooks: list[str] = []
    if require_hooks:
        hooks_dir = pkg_res / "hooks"
        for rel in sorted(EXPECTED_MANAGED_HOOKS):
            if not (hooks_dir / rel).is_file():
                missing_hooks.append(rel)

    missing_adapters: list[str] = []
    if require_adapters:
        adapters_dir = pkg_res / "adapters"
        for rel in sorted(EXPECTED_MANAGED_ADAPTERS):
            if not (adapters_dir / rel).is_file():
                missing_adapters.append(rel)

    return {
        "scripts": missing_scripts,
        "skills": missing_skills,
        "hooks": missing_hooks,
        "adapters": missing_adapters,
    }


def compute_source_fingerprint(items: list[tuple[Path, str, str]]) -> str:
    """Canonical SHA-256 fingerprint over every delivered file path and normalized hash."""
    pairs: list[list[str]] = []
    for src_path, dest_rel, _comp in items:
        _, _, norm_bytes = read_normalized_payload(src_path)
        pairs.append([dest_rel, sha256_bytes(norm_bytes)])
    pairs.sort()
    return sha256_bytes(json.dumps(pairs, ensure_ascii=False).encode("utf-8"))


def build_delivery_manifest(
    source_pkg: Path,
    *,
    preserve_from: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the deterministic ``.attic/manifest.json`` payload for ``source_pkg``.

    Never includes machine paths, client names, or personalization data (W3 #1).
    When ``preserve_from`` is supplied (an existing valid installed manifest)
    and ``source_pkg`` omits an optional component directory (e.g. a
    scripts+skills-only test fixture without ``hooks/`` or ``adapters/``),
    entries for those absent components are preserved rather than silently
    dropped from the installed manifest.
    """
    pkg_res = Path(source_pkg).resolve()
    meta = read_package_metadata(pkg_res)
    version = str(meta.get("version") or "unknown")
    items = collect_delivery_items(pkg_res)

    present_components: set[str] = {
        comp for comp in MANAGED_COMPONENTS if (pkg_res / comp).is_dir()
    }

    files_by_path: dict[str, dict[str, str]] = {}
    for src_path, dest_rel, comp in items:
        is_text, _, norm_bytes = read_normalized_payload(src_path)
        digest = sha256_bytes(norm_bytes)
        files_by_path[dest_rel] = {
            "path": dest_rel,
            "component": comp,
            "sha256": digest,
            "kind": "text" if is_text else "binary",
        }

    if isinstance(preserve_from, dict) and isinstance(preserve_from.get("files"), list):
        for entry in preserve_from["files"]:
            if not isinstance(entry, dict):
                continue
            rel = entry.get("path")
            comp = entry.get("component")
            digest = entry.get("sha256")
            if (
                isinstance(rel, str)
                and isinstance(comp, str)
                and isinstance(digest, str)
                and comp not in present_components
                and rel not in files_by_path
                and is_managed_relpath(rel)
                and rel != MANIFEST_RELPATH
            ):
                files_by_path[rel] = {
                    "path": rel,
                    "component": comp,
                    "sha256": digest,
                    "kind": str(entry.get("kind") or "text"),
                }

    files_list = [files_by_path[k] for k in sorted(files_by_path)]
    pairs = [[e["path"], e["sha256"]] for e in files_list]
    fingerprint = sha256_bytes(json.dumps(pairs, ensure_ascii=False).encode("utf-8"))
    build_id = sha256_bytes(f"{PRODUCT_PACKAGE_NAME}:{version}:{fingerprint}".encode("utf-8"))[:12]

    return {
        "format_version": MANIFEST_FORMAT_VERSION,
        "package_name": PRODUCT_PACKAGE_NAME,
        "package_version": version,
        "build_id": build_id,
        "source_fingerprint": fingerprint,
        "files": files_list,
    }


def render_manifest_json(manifest: dict[str, Any]) -> str:
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def read_installed_manifest(target_root: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read and validate ``<target>/.attic/manifest.json`` without writes."""
    mpath = Path(target_root).resolve() / MANIFEST_RELPATH
    if not mpath.is_file():
        return None, None
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"unreadable or invalid {MANIFEST_RELPATH}: {exc}"
    if not isinstance(data, dict):
        return None, f"{MANIFEST_RELPATH} must be a JSON object"
    fmt = data.get("format_version")
    if isinstance(fmt, bool) or not isinstance(fmt, int) or fmt != MANIFEST_FORMAT_VERSION:
        return None, f"unsupported manifest format_version: {fmt!r}"
    files = data.get("files")
    if not isinstance(files, list):
        return None, f"{MANIFEST_RELPATH} missing valid 'files' list"
    for entry in files:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not isinstance(entry.get("sha256"), str)
            or not isinstance(entry.get("component"), str)
        ):
            return None, f"{MANIFEST_RELPATH} contains malformed file entry"
        if not is_managed_relpath(entry["path"]) or entry["path"] == MANIFEST_RELPATH:
            return None, f"{MANIFEST_RELPATH} references disallowed path: {entry['path']!r}"
    return data, None


def verify_manifest_integrity(target_root: Path) -> dict[str, Any]:
    """Verify an installed attic against its local ``.attic/manifest.json`` (no source needed)."""
    target_res = Path(target_root).resolve()
    manifest, err = read_installed_manifest(target_res)
    by_component: dict[str, dict[str, list[str]]] = {
        comp: {"missing": [], "modified": []} for comp in MANAGED_COMPONENTS
    }
    if err is not None:
        return {
            "present": True,
            "valid": False,
            "error": err,
            "package_version": None,
            "build_id": None,
            "source_fingerprint": None,
            "missing": [],
            "modified": [],
            "by_component": by_component,
            "checked_files": 0,
        }
    if manifest is None:
        return {
            "present": False,
            "valid": False,
            "error": None,
            "package_version": None,
            "build_id": None,
            "source_fingerprint": None,
            "missing": [],
            "modified": [],
            "by_component": by_component,
            "checked_files": 0,
        }

    missing: list[str] = []
    modified: list[str] = []
    checked = 0
    for entry in manifest["files"]:
        rel = str(entry["path"])
        comp = str(entry["component"])
        expected_sha = str(entry["sha256"])
        dest = target_res / rel
        checked += 1
        if not dest.is_file():
            missing.append(rel)
            if comp in by_component:
                by_component[comp]["missing"].append(rel)
            continue
        try:
            _, _, cur_bytes = read_normalized_payload(dest)
            cur_sha = sha256_bytes(cur_bytes)
        except OSError:
            modified.append(rel)
            if comp in by_component:
                by_component[comp]["modified"].append(rel)
            continue
        if cur_sha != expected_sha:
            modified.append(rel)
            if comp in by_component:
                by_component[comp]["modified"].append(rel)

    return {
        "present": True,
        "valid": not missing and not modified,
        "error": None,
        "package_version": manifest.get("package_version"),
        "build_id": manifest.get("build_id"),
        "source_fingerprint": manifest.get("source_fingerprint"),
        "missing": sorted(missing),
        "modified": sorted(modified),
        "by_component": by_component,
        "checked_files": checked,
    }


# ---------------------------------------------------------------------------
# User-profile trust registry (W4 #4): opening an arbitrary folder carrying
# fake .attic/ markers never executes code from it; trust is anchored to
# explicit init-attic or client registration.
# ---------------------------------------------------------------------------


def trust_registry_path() -> Path:
    override = os.environ.get(TRUST_REGISTRY_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return (base / PRODUCT_PACKAGE_NAME / "trusted-attics.json").resolve()


def _canonical_key(target_root: Path) -> str:
    # X-binding: MUST match adapters/opencode/plugin.js canonicalKey -
    # POSIX separators, case-folded on Windows. os.path.normcase is NOT
    # cross-language stable (it rewrites "/" to "\" on Windows), which
    # breaks trust-registry lookups across the Python/JS boundary.
    resolved = Path(target_root).resolve().as_posix()
    return resolved.lower() if os.name == "nt" else resolved


def _load_trust_registry() -> dict[str, Any]:
    path = trust_registry_path()
    if not path.is_file():
        return {"schema_version": 1, "attics": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("attics"), dict):
            return data
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    # Fail closed on corrupt registry (no implicit trust)
    return {"schema_version": 1, "attics": {}, "_corrupt": True}


def register_trusted_attic(
    target_root: Path,
    *,
    harness: str | None = None,
    build_id: str | None = None,
) -> Path:
    """Register ``target_root`` as a user-trusted attic in the profile registry."""
    path = trust_registry_path()
    reg = _load_trust_registry()
    if reg.pop("_corrupt", False):
        reg = {"schema_version": 1, "attics": {}}
    attics: dict[str, Any] = dict(reg.get("attics", {}))
    key = _canonical_key(target_root)
    existing = attics.get(key) if isinstance(attics.get(key), dict) else {}
    harnesses = list(existing.get("harnesses", [])) if isinstance(existing.get("harnesses"), list) else []
    if harness and harness not in harnesses:
        harnesses.append(harness)
        harnesses.sort()
    attics[key] = {
        "root": Path(target_root).resolve().as_posix(),
        "trusted_at": existing.get("trusted_at") or utc_now_iso(),
        "updated_at": utc_now_iso(),
        "harnesses": harnesses,
        "build_id": build_id or existing.get("build_id"),
    }
    payload = {"schema_version": 1, "attics": attics}
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return path


def unregister_trusted_attic(target_root: Path) -> bool:
    """Remove ``target_root`` from the user-profile trust registry."""
    path = trust_registry_path()
    if not path.is_file():
        return False
    reg = _load_trust_registry()
    if reg.get("_corrupt"):
        return False
    attics = dict(reg.get("attics", {}))
    key = _canonical_key(target_root)
    if key not in attics:
        return False
    del attics[key]
    payload = {"schema_version": 1, "attics": attics}
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return True


def is_trusted_attic(target_root: Path) -> bool:
    """True only when ``target_root`` is explicitly registered in the user trust registry."""
    reg = _load_trust_registry()
    if reg.get("_corrupt"):
        return False
    attics = reg.get("attics")
    if not isinstance(attics, dict):
        return False
    return _canonical_key(target_root) in attics


def list_trusted_attics() -> list[dict[str, Any]]:
    reg = _load_trust_registry()
    if reg.get("_corrupt"):
        return []
    attics = reg.get("attics")
    if not isinstance(attics, dict):
        return []
    return [dict(v) for k, v in sorted(attics.items()) if isinstance(v, dict)]


__all__ = [
    "ATTIC_DELIVERY_EXCLUDED_SCRIPTS",
    "EXPECTED_MANAGED_ADAPTERS",
    "EXPECTED_MANAGED_HOOKS",
    "EXPECTED_MANAGED_SCRIPTS",
    "EXPECTED_MANAGED_SKILLS",
    "IDENTITY_MANIFEST_NAME",
    "MANAGED_COMPONENTS",
    "MANIFEST_FORMAT_VERSION",
    "MANIFEST_RELPATH",
    "PRODUCT_PACKAGE_NAME",
    "TRUST_REGISTRY_ENV",
    "build_delivery_manifest",
    "collect_delivery_items",
    "component_for_relpath",
    "compute_source_fingerprint",
    "is_managed_relpath",
    "is_product_package",
    "is_trusted_attic",
    "list_trusted_attics",
    "read_installed_manifest",
    "read_normalized_payload",
    "read_package_metadata",
    "register_trusted_attic",
    "render_manifest_json",
    "sha256_bytes",
    "trust_registry_path",
    "unregister_trusted_attic",
    "verify_manifest_integrity",
    "verify_source_inventory",
]
