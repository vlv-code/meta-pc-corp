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
import shlex
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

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
OPENCODE_CLIENT_PLUGIN_RELPATH = ".opencode/plugins/meta-pc-corp.js"
TRUST_REGISTRY_ENV = "META_PC_CORP_TRUST_REGISTRY"
_SKIP_WALK_DIRS = frozenset({"__pycache__", ".git"})
_VALID_RED_POLICIES = frozenset({"ask", "force_ask", "deny"})

EXPECTED_MANAGED_SCRIPTS = frozenset(
    {
        "__init__.py",
        "_common.py",
        "_credential_io.py",
        "_credential_windows.py",
        "_delivery.py",
        # A38 floor re-pin (H14/I2 + operator word «делай»): _diag.py is
        # floored now; auto-delivery via the scripts/*.py glob still applies,
        # the floor ENFORCES its presence for foreign/older packages. A34
        # commit-ordering precedent honored: the re-pin is committed BEFORE
        # the verification battery (a floored-but-uncommitted file flips the
        # HEAD-pinned dist-sync acceptance fixtures).
        "_diag.py",
        "_privacy.py",
        "_realstate.py",
        "_toolcards.py",
        "_workpolicy.py",
        # A44 floor re-pin (audit-report W1 wave, packet h-9c40b013329d
        # residual D3 delegation): _write_routes.py is floored now;
        # auto-delivery via the scripts/*.py glob still applies, the floor
        # ENFORCES its presence for foreign/older packages. A34/A38
        # commit-ordering precedent honored: the re-pin rides the SAME commit
        # as the new file (a floored-but-uncommitted file flips the
        # HEAD-pinned dist-sync acceptance fixtures).
        "_write_routes.py",
        "apply_changes.py",
        "build_index.py",
        "check_access.py",
        "check_boundaries.py",
        "check_git_metadata.py",
        "check_package.py",
        "check_privacy.py",
        "compact_memory.py",
        "credentials.py",
        "curate_inbox.py",
        "export_sanitized.py",
        "import_attic.py",
        "init_attic.py",
        "inspect_attic.py",
        "manage_policy.py",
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
        "import-attic",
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


def trust_status(target_root: Path) -> dict[str, Any]:
    """Diagnostic view of the trust registry entry for ``target_root`` (A32 P0-1).

    Additive surface for inspect/verify/update: reports registration state,
    the registry path in play, and the stored provenance. Never mutates and
    never grants trust — a MISSING entry is reported, not repaired.
    """
    reg = _load_trust_registry()
    attics = reg.get("attics")
    entry = attics.get(_canonical_key(target_root)) if isinstance(attics, dict) else None
    entry = entry if isinstance(entry, dict) else {}
    harnesses = entry.get("harnesses")
    return {
        "registered": bool(entry),
        "registry": trust_registry_path().as_posix(),
        "trusted_at": entry.get("trusted_at"),
        "harnesses": list(harnesses) if isinstance(harnesses, list) else [],
    }


def list_trusted_attics() -> list[dict[str, Any]]:
    reg = _load_trust_registry()
    if reg.get("_corrupt"):
        return []
    attics = reg.get("attics")
    if not isinstance(attics, dict):
        return []
    return [dict(v) for k, v in sorted(attics.items()) if isinstance(v, dict)]


# ---------------------------------------------------------------------------
# Unified read-only adapter detector (W4 / P1): lets init-attic, inspect_attic,
# hooks/install.py, and check_package see ALREADY installed local & global
# adapters and their actual capabilities (prevents agents from claiming
# "OpenCode is unsupported" when an OpenCode adapter is already active).
# ---------------------------------------------------------------------------

SUPPORTED_ADAPTER_HARNESSES = (
    "claude-code",
    "zcode",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
    "opencode",
)

_LOCAL_ADAPTER_PATHS: tuple[tuple[str, str], ...] = (
    ("opencode", ".opencode/plugins/meta-pc-corp.js"),
    ("claude-code", ".claude/settings.json"),
    ("antigravity", ".attic/hooks.json"),
    ("codex", ".codex/hooks.json"),
    ("gemini", ".gemini/settings.json"),
    ("cursor", ".cursor/hooks.json"),
    ("copilot", ".github/hooks/meta-pc-corp.json"),
)


def _extract_harness_flags(text: str) -> list[str]:
    import re

    return sorted(set(re.findall(r"--harness\s+([A-Za-z0-9_-]+)", text)))


def has_opencode_v2_contract(text: str) -> bool:
    """True when OpenCode plugin source implements the V2 setup(ctx) definition contract."""
    if not isinstance(text, str) or not text:
        return False
    has_id = ('id: "meta-pc-corp"' in text) or ('PLUGIN_ID = "meta-pc-corp"' in text and "id: PLUGIN_ID" in text)
    has_setup = "async setup(" in text or "setup(ctx" in text
    has_v2_hooks = (
        ".permission" in text
        and ".session" in text
        and ".tool" in text
        and ".hook(" in text
    )
    return bool(has_id and has_setup and has_v2_hooks)


def extract_opencode_plugin_settings(text: str) -> dict[str, Any]:
    """Parse ownership, API version, bridge path, and red_policy from an OpenCode plugin JS file."""
    import re

    owned = f"_owner: {PRODUCT_PACKAGE_NAME}" in text
    v2 = has_opencode_v2_contract(text)
    m_rp = re.search(r'DEFAULT_RED_POLICY\s*=\s*"([^"]+)"', text)
    red_policy = m_rp.group(1) if (m_rp and m_rp.group(1) in _VALID_RED_POLICIES) else "ask"
    m_br = re.search(r'FALLBACK_BRIDGE_PATH\s*=\s*"([^"]+)"', text)
    bridge_path = m_br.group(1) if (m_br and not m_br.group(1).startswith("__")) else ""
    return {
        "owned": owned,
        "v2_compatible": v2,
        "api_version": 2 if v2 else 1,
        "red_policy": red_policy,
        "bridge_path": bridge_path,
    }


def render_opencode_client_plugin(
    template_path: Path,
    *,
    bridge_path: Path,
    red_policy: str = "ask",
) -> str:
    """Render adapters/opencode/plugin.js with concrete bridge path and red_policy."""
    rp = red_policy if red_policy in _VALID_RED_POLICIES else "ask"
    raw = Path(template_path).read_text(encoding="utf-8").replace("\r\n", "\n")
    return (
        raw.replace("__META_PC_CORP_BRIDGE_PATH__", Path(bridge_path).resolve().as_posix())
        .replace("__META_PC_CORP_RED_POLICY__", rp)
    )


def expected_opencode_client_plugin_text(
    target_root: Path,
    template_path: Path,
    *,
    existing_text: str,
    fallback_bridge: Path | None = None,
) -> str:
    """Render the expected managed .opencode/plugins/meta-pc-corp.js preserving path/red_policy."""
    settings = extract_opencode_plugin_settings(existing_text)
    target_res = Path(target_root).resolve()
    local_bridge = (target_res / ATTIC_DIR / "adapters" / "opencode" / "bridge.py").resolve()
    source_bridge = (Path(template_path).resolve().parent / "bridge.py").resolve()
    if local_bridge.is_file() or source_bridge.is_file():
        chosen_bridge = local_bridge
    elif settings["bridge_path"] and Path(settings["bridge_path"]).is_file():
        chosen_bridge = Path(settings["bridge_path"]).resolve()
    elif fallback_bridge is not None:
        chosen_bridge = Path(fallback_bridge).resolve()
    else:
        chosen_bridge = local_bridge
    return render_opencode_client_plugin(
        template_path,
        bridge_path=chosen_bridge,
        red_policy=str(settings["red_policy"]),
    )


def _inspect_opencode_js(path: Path, scope: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    settings = extract_opencode_plugin_settings(text)
    owned = bool(settings["owned"])
    v2_ok = bool(settings["v2_compatible"])
    legacy = (not owned) and (
        "dispatch.py" in text or PRODUCT_PACKAGE_NAME in text or "meta-pc-corp" in text
    )
    spoofed = None
    if "--harness claude-code" in text:
        spoofed = "claude-code"
    elif "--harness zcode" in text:
        spoofed = "zcode"
    bridge_alive: bool | None = None
    if owned and settings["bridge_path"]:
        bridge_alive = Path(str(settings["bridge_path"])).is_file()
    caps = (
        [
            "permission-evaluate",
            "session-context",
            "pre-tool-use",
            "post-tool-use",
            "pre-compact",
            "operator-dialog-passthrough",
        ]
        if (owned and v2_ok)
        else (
            [
                "session-context",
                "pre-tool-use",
                "post-tool-use",
                "pre-compact",
                "operator-dialog-passthrough",
            ]
            if owned
            else (["legacy-hook-bridge"] if legacy else [])
        )
    )
    return {
        "harness": "opencode",
        "scope": scope,
        "path": path.as_posix(),
        "managed_by_meta_pc_corp": owned,
        "api_version": int(settings["api_version"]) if owned else None,
        "v2_compatible": v2_ok if owned else False,
        "legacy_bridge": legacy,
        "spoofed_identity": spoofed,
        "trust_gated": owned,
        "operator_dialog_safe": "OPERATOR_DIALOG_TOOLS" in text,
        "bridge_alive": bridge_alive,
        "capabilities": caps,
    }


def detect_installed_adapters(
    target_root: Path | None = None,
    *,
    client_config_dir: Path | None = None,
) -> dict[str, Any]:
    """Read-only inventory of installed meta-pc-corp adapters (local and global).

    Never writes files and never executes code from the inspected paths.
    """
    adapters: list[dict[str, Any]] = []
    identity_mismatches: list[str] = []

    # 1. Global OpenCode plugins directory
    if client_config_dir is not None:
        oc_cfg_dir = Path(client_config_dir).expanduser().resolve()
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
        oc_cfg_dir = (base / "opencode").resolve()
    oc_plugins_dir = oc_cfg_dir / "plugins"
    if oc_plugins_dir.is_dir():
        try:
            entries = sorted(oc_plugins_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            entries = []
        for entry in entries:
            if not entry.is_file() or entry.suffix.lower() not in (".js", ".mjs", ".ts"):
                continue
            info = _inspect_opencode_js(entry, "global")
            if info["managed_by_meta_pc_corp"] or info["legacy_bridge"]:
                adapters.append(info)
                if info["managed_by_meta_pc_corp"] and not info.get("v2_compatible"):
                    identity_mismatches.append(
                        f"global OpenCode plugin ({entry.name}) uses legacy V1 export instead of "
                        "OpenCode V2 setup(ctx) — re-install with hooks/install.py install-global --harness opencode"
                    )
                if info["legacy_bridge"] and info["spoofed_identity"]:
                    identity_mismatches.append(
                        f"global legacy OpenCode plugin ({entry.name}) invokes "
                        f"--harness {info['spoofed_identity']} instead of native 'opencode'"
                    )

    # 2. Local target workspace adapters (if supplied)
    target_res = Path(target_root).resolve() if target_root is not None else None
    local_configs_present: list[str] = []
    if target_res is not None and target_res.is_dir():
        for harness_name, rel in _LOCAL_ADAPTER_PATHS:
            cfg = target_res / rel
            if not cfg.is_file():
                continue
            if harness_name == "opencode":
                info = _inspect_opencode_js(cfg, "local")
                local_bridge = target_res / ATTIC_DIR / "adapters" / "opencode" / "bridge.py"
                if local_bridge.is_file():
                    info["local_runtime_bridge"] = True
                    if info["bridge_alive"] is None:
                        info["bridge_alive"] = True
                if info["managed_by_meta_pc_corp"] or info["legacy_bridge"]:
                    adapters.append(info)
                    local_configs_present.append(rel)
                    if info["managed_by_meta_pc_corp"] and not info.get("v2_compatible"):
                        identity_mismatches.append(
                            f"local OpenCode plugin ({rel}) uses legacy V1 export instead of "
                            "OpenCode V2 setup(ctx) — update via update_attic.py or hooks/install.py install --harness opencode"
                        )
            else:
                try:
                    text = cfg.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                owned = PRODUCT_PACKAGE_NAME in text
                if not owned:
                    continue
                stored_ids = _extract_harness_flags(text)
                local_configs_present.append(rel)
                adapters.append(
                    {
                        "harness": harness_name,
                        "scope": "local",
                        "path": cfg.as_posix(),
                        "managed_by_meta_pc_corp": True,
                        "legacy_bridge": False,
                        "stored_identities": stored_ids,
                        "capabilities": ["session-start", "pre-tool-use"],
                    }
                )

        # Cross-check attic.json harnesses vs policies/access.md allowed_harnesses
        attic_json = target_res / ATTIC_DIR / "attic.json"
        access_md = target_res / "policies" / "access.md"
        if attic_json.is_file() and access_md.is_file():
            try:
                aj = json.loads(attic_json.read_text(encoding="utf-8"))
                reg_h = [
                    str(h).strip().lower()
                    for h in (aj.get("harnesses") or [])
                    if isinstance(h, str) and h.strip()
                ]
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                reg_h = []
            try:
                from scripts.check_access import parse_access_policy

                ap = parse_access_policy(access_md)
                if ap.parse_error is None:
                    allowed_h = {h.strip().lower() for h in ap.allowed_harnesses}
                    for rh in reg_h:
                        if rh not in allowed_h and "*" not in allowed_h:
                            identity_mismatches.append(
                                f".attic/attic.json registers '{rh}', but policies/access.md "
                                f"allowed_harnesses does not permit '{rh}'"
                            )
            except Exception:
                pass

    detected_harnesses = sorted(
        {str(a["harness"]) for a in adapters if a.get("managed_by_meta_pc_corp")}
    )
    active_opencode = any(
        a.get("harness") == "opencode" and (a.get("managed_by_meta_pc_corp") or a.get("legacy_bridge"))
        for a in adapters
    )

    # A37 W1: duplicate-topology view (ADDITIVE keys; the fields above are the
    # legacy contract and keep working). Client-loadable copies = the global
    # client plugin(s) + the per-attic rendered client copy; the deployed
    # .attic runtime copy is enumerated with role="runtime" (OpenCode never
    # loads it from there) and never flips the verdict on its own. Unmanaged
    # files at the canonical paths are enumerated with owner=None so migration
    # fails closed instead of moving user files.
    adapter_copies: list[dict[str, Any]] = []
    seen_copy_paths: set[str] = set()

    def _copy_entry(
        scope: str,
        path_str: str,
        *,
        role: str,
        loaded: bool,
        managed: bool,
        v2: bool,
        legacy: bool,
    ) -> dict[str, Any]:
        return {
            "scope": scope,
            "harness": "opencode",
            "path": path_str,
            "role": role,
            "loaded_by_client": loaded,
            "owner": PRODUCT_PACKAGE_NAME if managed else None,
            "managed_by_meta_pc_corp": managed,
            "v2_compatible": v2,
            "legacy_bridge": legacy,
        }

    for a in adapters:
        if a.get("harness") != "opencode" or a.get("scope") not in ("global", "local"):
            continue
        scope = "global" if a.get("scope") == "global" else "local-client"
        entry = _copy_entry(
            scope,
            str(a.get("path")),
            role="client",
            loaded=True,
            managed=bool(a.get("managed_by_meta_pc_corp")),
            v2=bool(a.get("v2_compatible")),
            legacy=bool(a.get("legacy_bridge")),
        )
        if entry["path"] not in seen_copy_paths:
            seen_copy_paths.add(entry["path"])
            adapter_copies.append(entry)

    if oc_plugins_dir.is_dir():
        for canonical_name in ("meta-pc-corp.js", "meta-pc-corp.mjs", "meta-pc-corp.ts"):
            canonical_path = oc_plugins_dir / canonical_name
            if canonical_path.is_file() and canonical_path.as_posix() not in seen_copy_paths:
                seen_copy_paths.add(canonical_path.as_posix())
                adapter_copies.append(
                    _copy_entry(
                        "global", canonical_path.as_posix(),
                        role="client", loaded=True,
                        managed=False, v2=False, legacy=False,
                    )
                )
    if target_res is not None:
        local_client = target_res / OPENCODE_CLIENT_PLUGIN_RELPATH
        if local_client.is_file() and local_client.as_posix() not in seen_copy_paths:
            seen_copy_paths.add(local_client.as_posix())
            adapter_copies.append(
                _copy_entry(
                    "local-client", local_client.as_posix(),
                    role="client", loaded=True,
                    managed=False, v2=False, legacy=False,
                )
            )
        runtime_plugin = target_res / ATTIC_DIR / "adapters" / "opencode" / "plugin.js"
        if runtime_plugin.is_file():
            try:
                runtime_head = runtime_plugin.read_text(encoding="utf-8", errors="replace")[:200]
            except OSError:
                runtime_head = ""
            adapter_copies.append(
                _copy_entry(
                    "local-runtime", runtime_plugin.as_posix(),
                    role="runtime", loaded=False,
                    managed=f"_owner: {PRODUCT_PACKAGE_NAME}" in runtime_head,
                    v2=False, legacy=False,
                )
            )

    client_copies = [c for c in adapter_copies if c["role"] == "client"]
    copy_count = len(client_copies)
    if copy_count == 0:
        duplicate_verdict = "NONE"
        canonical_scope: str | None = None
        duplicate_reason = "no meta-pc-corp OpenCode client plugin copies found"
    elif copy_count == 1:
        duplicate_verdict = "SINGLE"
        canonical_scope = str(client_copies[0]["scope"])
        duplicate_reason = (
            f"one client copy ({canonical_scope}); deployed runtime copies are "
            "enumerated separately and are not client-loadable"
        )
    else:
        duplicate_verdict = "DUPLICATE"
        managed_v2_globals = [
            c for c in client_copies
            if c["scope"] == "global" and c["managed_by_meta_pc_corp"]
            and c["v2_compatible"] and not c["legacy_bridge"]
        ]
        managed_locals = [
            c for c in client_copies
            if c["scope"] == "local-client" and c["managed_by_meta_pc_corp"]
        ]
        if len(managed_v2_globals) == 1 and len(managed_locals) == 1 and copy_count == 2:
            canonical_scope = "global"
            duplicate_reason = (
                f"{copy_count} client copies coexist (global + per-attic); OpenCode "
                "evaluates co-installed copies exactly once in-process, but the copies "
                "can drift — consent-gated migration quarantines the per-attic client "
                "copy when the managed v2 global adapter is canonical (never deletes "
                "user files)"
            )
        else:
            canonical_scope = None
            duplicate_reason = (
                f"{copy_count} client copies coexist and no single canonical selection "
                "is possible (unmanaged/foreign copies involved, or multiple managed "
                "globals); migration fails closed — resolve the topology manually"
            )

    return {
        "status": "OK",
        "target": target_res.as_posix() if target_res is not None else None,
        "supported_harnesses": list(SUPPORTED_ADAPTER_HARNESSES),
        "opencode_supported": True,
        "detected_adapters": adapters,
        "detected_harnesses": detected_harnesses,
        "local_configs_present": sorted(local_configs_present),
        "active_opencode": active_opencode,
        "identity_mismatches": identity_mismatches,
        "adapter_copies": adapter_copies,
        "duplicate_verdict": duplicate_verdict,
        "canonical_scope": canonical_scope,
        "duplicate_reason": duplicate_reason,
        "recommendation": (
            "Connect only your current harness during init-attic; "
            "avoid --harness all unless you explicitly want configs for every harness."
        ),
        "rc": 0,
    }


def adapter_topology_view(detect_result: Mapping[str, Any] | None) -> dict[str, Any]:
    """A37 W1: slim additive projection of a ``detect_installed_adapters`` result.

    Consumed by the init/update adapter notices and the W3 unified diagnostics
    view; carries exactly the duplicate-topology keys (copies list + verdict +
    canonical scope + honest reason).
    """
    det: Mapping[str, Any] = detect_result or {}
    return {
        "adapter_copies": list(det.get("adapter_copies") or []),
        "duplicate_verdict": det.get("duplicate_verdict"),
        "canonical_scope": det.get("canonical_scope"),
        "duplicate_reason": det.get("duplicate_reason"),
    }


def migrate_duplicate_adapters(
    target_root: Path | None,
    *,
    client_config_dir: Path | None = None,
    consent: bool = False,
) -> dict[str, Any]:
    """A37 W1: consent-gated managed migration of duplicate adapter copies.

    Global-first architecture: ONE managed v2 global JS plugin is canonical per
    user; per-attic client copies are QUARANTINED (moved, never deleted) under
    ``.attic/runtime/deprecated-adapters/`` with a provenance sidecar. Rules:

      * no consent -> ``REFUSED_NO_CONSENT`` (zero mutations, proposal listed);
      * ambiguous topology (foreign/unmanaged copies involved, multiple managed
        globals) -> ``REFUSED_AMBIGUOUS`` with an honest reason (zero mutations);
      * verdict != DUPLICATE -> ``NOT_DUPLICATE`` honest no-op;
      * global and runtime copies are NEVER touched by migration.
    """
    target_res = Path(target_root).resolve() if target_root is not None else None
    det = detect_installed_adapters(target_res, client_config_dir=client_config_dir)
    view = adapter_topology_view(det)
    verdict = view["duplicate_verdict"]
    result: dict[str, Any] = {
        "consent": bool(consent),
        "verdict": verdict,
        "canonical_scope": view["canonical_scope"],
        "moved": [],
        "preserved": [],
        "proposed": [],
    }
    if verdict != "DUPLICATE":
        result["status"] = "NOT_DUPLICATE"
        result["reason"] = (
            f"duplicate topology not present (verdict={verdict}); nothing to migrate"
        )
        return result
    if target_res is None:
        result["status"] = "REFUSED_NO_TARGET"
        result["reason"] = "migration requires a target attic workspace"
        return result

    client_copies = [c for c in view["adapter_copies"] if c["role"] == "client"]
    local_copies = [c for c in client_copies if c["scope"] == "local-client"]
    global_copies = [c for c in client_copies if c["scope"] == "global"]
    result["preserved"] = [str(c["path"]) for c in global_copies]

    if not consent:
        qrel = f"{ATTIC_DIR}/runtime/deprecated-adapters"
        for c in local_copies:
            result["proposed"].append(
                {
                    "from": str(c["path"]),
                    "action": "quarantine",
                    "to": f"<attic>/{qrel}/{Path(str(c['path'])).name}.quarantined-<UTC stamp>",
                }
            )
        result["status"] = "REFUSED_NO_CONSENT"
        result["reason"] = (
            "consent required (consent=True / --migrate-adapters); no files were moved"
        )
        return result

    if not view["canonical_scope"]:
        result["status"] = "REFUSED_AMBIGUOUS"
        result["reason"] = str(view["duplicate_reason"])
        result["preserved"] = [str(c["path"]) for c in client_copies]
        return result

    # Defense in depth: refuse if ANY client copy is unmanaged — user files are
    # never moved by managed migration (the canonical selection above already
    # requires fully managed copies; this guard keeps that invariant local).
    unmanaged = [c for c in client_copies if not c["managed_by_meta_pc_corp"]]
    if unmanaged:
        result["status"] = "REFUSED_AMBIGUOUS"
        result["reason"] = (
            "user-authored (unowned) client copies present: "
            + ", ".join(str(c["path"]) for c in unmanaged)
            + " — never moved by managed migration"
        )
        result["preserved"] = [str(c["path"]) for c in client_copies]
        return result
    if len(local_copies) != 1:
        result["status"] = "REFUSED_AMBIGUOUS"
        result["reason"] = (
            f"expected exactly one per-attic client copy, found {len(local_copies)}"
        )
        result["preserved"] = [str(c["path"]) for c in client_copies]
        return result

    src = Path(str(local_copies[0]["path"]))
    if not src.is_file():
        result["status"] = "REFUSED_AMBIGUOUS"
        result["reason"] = f"listed local client copy vanished before migration: {src}"
        return result

    qdir = target_res / ATTIC_DIR / "runtime" / "deprecated-adapters"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    moved_ok = False
    dest: Path | None = None
    sidecar: Path | None = None
    try:
        qdir.mkdir(parents=True, exist_ok=True)
        dest = qdir / f"{src.name}.quarantined-{stamp}"
        seq = 1
        while dest.exists():
            dest = qdir / f"{src.name}.quarantined-{stamp}-{seq}"
            seq += 1
        shutil.move(str(src), str(dest))  # MOVED, never deleted
        moved_ok = True
        sidecar = dest.parent / f"{dest.name}.provenance.json"
        sidecar.write_text(
            json.dumps(
                {
                    "moved_at": stamp,
                    "old_path": src.as_posix(),
                    "new_path": dest.as_posix(),
                    "verdict_before": verdict,
                    "canonical_scope": view["canonical_scope"],
                    "reason": (
                        "A37-W1 consent-gated adapter migration: per-attic client "
                        "copy quarantined so the managed v2 global adapter is the "
                        "single canonical client copy"
                    ),
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        result["status"] = "REFUSED_IO"
        result["reason"] = (
            "migration aborted ("
            + (
                "PARTIAL state: the copy was already MOVED to quarantine, "
                "the provenance sidecar is missing"
                if moved_ok
                else "no files were moved"
            )
            + f"): {exc}"
        )
        return result

    result["moved"].append(
        {
            "from": src.as_posix(),
            "to": dest.as_posix(),
            "provenance": sidecar.as_posix(),
        }
    )
    result["status"] = "OK"
    result["reason"] = (
        "per-attic client copy quarantined; managed v2 global adapter is canonical"
    )
    return result


# ---------------------------------------------------------------------------
# A45-W4 (report §6): hook-migration survey — READ-ONLY classification of the
# MANAGED hook records for old installations. Discipline: stored command text
# is NEVER executed (parse-only tokenization of the installer grammar); whole
# configs are NEVER printed (only paths, counters and classifications leave
# this function); missing clients are NEVER installed by the survey.
# ---------------------------------------------------------------------------

_HOOK_CONFIG_RELPATHS: tuple[tuple[str, str], ...] = (
    ("claude-code", ".claude/settings.json"),
    ("zcode", ".claude/settings.json"),  # shared family — one file, two identities
    ("antigravity", ".attic/hooks.json"),
    ("codex", ".codex/hooks.json"),
    ("gemini", ".gemini/settings.json"),
    ("cursor", ".cursor/hooks.json"),
    ("copilot", ".github/hooks/meta-pc-corp.json"),
)

_HOOK_COMMAND_KEYS = ("command", "bash", "powershell")

# States whose records are rebindable by migrate-hooks --apply (never under
# restore_first / operator_decision conditions — report §6).
_MIGRATABLE_STATES = frozenset({"old_package_binding", "missing_path"})

# States demanding operator attention (top-level migration_needed).
_MIGRATION_ATTENTION_STATES = frozenset(
    {"old_package_binding", "missing_path", "mixed_config", "config_unreadable"}
)


def _parse_owned_command(text: str) -> dict[str, Any]:
    """Parse-only extraction of ONE owned command's routing fields.

    Mirrors the installer grammar ``BIN "PATH" --harness H --event E
    [--red-policy P]``; the text is tokenized, NEVER executed. Unparseable
    text yields ``parseable: False`` — an ambiguity signal for the survey,
    never a license to run anything.
    """
    rec: dict[str, Any] = {
        "parseable": False,
        "path": None,
        "path_exists": False,
        "book_local": False,
        "identity": None,
        "event": None,
    }
    try:
        tokens = shlex.split(text, posix=False)
    except ValueError:
        return rec
    if len(tokens) < 2:
        return rec
    rec["parseable"] = True
    path_token = tokens[1].strip("\"'")
    rec["path"] = path_token
    try:
        rec["path_exists"] = Path(path_token).is_file()
    except OSError:
        rec["path_exists"] = False
    i = 2
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("--harness", "--event") and i + 1 < len(tokens):
            if tok == "--harness":
                rec["identity"] = tokens[i + 1]
            else:
                rec["event"] = tokens[i + 1]
            i += 2
        else:
            i += 1
    return rec


def _survey_owned_records(cfg: Path) -> tuple[list[dict[str, Any]], int]:
    """(records, foreign_count) of one hook config; foreign_count == -1 marks
    an unreadable config (OSError / invalid JSON — classified, never raised)."""
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return [], -1
    records: list[dict[str, Any]] = []
    foreign_count = 0

    def walk(node: Any) -> None:
        nonlocal foreign_count
        if isinstance(node, dict):
            owned = node.get("_owner") == PRODUCT_PACKAGE_NAME or (
                isinstance(node.get("name"), str)
                and node["name"].startswith(PRODUCT_PACKAGE_NAME)
            )
            if owned:
                for key in _HOOK_COMMAND_KEYS:
                    value = node.get(key)
                    if isinstance(value, str):
                        records.append(_parse_owned_command(value))
            elif any(isinstance(node.get(key), str) for key in _HOOK_COMMAND_KEYS):
                foreign_count += 1  # counted only — foreign content is NEVER printed
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return records, foreign_count


def _analyse_hook_config(
    cfg: Path, intended_local: str, runtime_ok: bool
) -> dict[str, Any]:
    """Classify ONE hook config file (report §6 taxonomy — states never conflated).

    ``state`` describes the STORED records; ``restore_first`` is the ORTHOGONAL
    runtime condition (book-local runtime missing/uncompilable -> canonical
    restore proposed first, never a rebind to an unverified file).
    """
    base: dict[str, Any] = {"client_readiness": "NOT_CHECKED"}
    if not cfg.is_file():
        return {
            **base,
            "state": "client_absent",
            "migration_needed": False,
            "restore_first": False,
            "operator_decision": False,
            "managed_records": [],
            "foreign_entries": 0,
        }
    records, foreign_count = _survey_owned_records(cfg)
    if foreign_count < 0:
        return {
            **base,
            "state": "config_unreadable",
            "migration_needed": True,
            "restore_first": False,
            "operator_decision": True,
            "managed_records": [],
            "foreign_entries": 0,
        }
    base["managed_records"] = records
    base["foreign_entries"] = max(foreign_count, 0)
    for rec in records:
        rec["book_local"] = bool(rec.get("path")) and rec["path"] == intended_local
    if not records:
        return {
            **base,
            "state": "foreign_only",
            "migration_needed": False,
            "restore_first": False,
            "operator_decision": False,
        }
    owned = [r for r in records if r.get("parseable") and r.get("path")]
    unparseable = [r for r in records if not r.get("parseable")]
    distinct_foreign = sorted(
        {r["path"] for r in owned if not r["book_local"] and r.get("path_exists")}
    )
    if unparseable or len(distinct_foreign) > 1:
        # Ambiguous grammar or conflicting foreign targets -> the operator decides.
        return {
            **base,
            "state": "mixed_config",
            "migration_needed": True,
            "restore_first": False,
            "operator_decision": True,
        }
    if all(r["book_local"] for r in owned) and len(owned) == len(records):
        if runtime_ok:
            return {
                **base,
                "state": "canonical_local",
                "migration_needed": False,
                "restore_first": False,
                "operator_decision": False,
            }
        # Records point at the book-local runtime, but it is missing/uncompilable.
        return {
            **base,
            "state": "canonical_local",
            "migration_needed": True,
            "restore_first": True,
            "operator_decision": False,
        }
    any_missing = any(not r["path_exists"] for r in owned)
    return {
        **base,
        "state": "missing_path" if any_missing else "old_package_binding",
        "migration_needed": True,
        "restore_first": not runtime_ok,
        "operator_decision": False,
    }


def survey_hook_migration(
    target_root: Path,
    *,
    client_config_dir: Path | None = None,
) -> dict[str, Any]:
    """A45-W4 (report §6): READ-ONLY migration survey of the managed hook records.

    Classifies every known client config WITHOUT executing any stored command
    text (parse-only) and WITHOUT printing whole configs. Taxonomy:
    ``canonical_local`` / ``old_package_binding`` / ``missing_path`` /
    ``mixed_config`` (ambiguous -> left to the operator) / ``foreign_only`` /
    ``client_absent`` (never installed here) / ``config_unreadable``.
    Syntax / trust / path-consistency / client readiness stay SEPARATE (verify
    keys); this survey reports ``client_readiness: NOT_CHECKED`` always — no
    live probe happens here. The global OpenCode adapter and the local+global
    adapter DUPLICATION are reported as separate scopes; the duplication
    migration remains the separate consent-gated ``migrate_duplicate_adapters``
    mechanism (update_attic apply --migrate-adapters) — never run under the
    hook migration's implicit permission.
    """
    target_res = Path(target_root).resolve()
    local_dispatch = target_res / ".attic" / "hooks" / "dispatch.py"
    intended_local = local_dispatch.resolve().as_posix()
    runtime_ok = False
    if local_dispatch.is_file():
        try:
            # In-memory compile of the book's OWN deployed runtime — parse-only,
            # zero writes (the report's «не перепривязывать к непроверенному файлу»).
            src = local_dispatch.read_text(encoding="utf-8", errors="replace")
            compile(src, str(local_dispatch), "exec")
            runtime_ok = True
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
            runtime_ok = False

    harnesses: dict[str, Any] = {}
    analyses_by_rel: dict[str, dict[str, Any]] = {}
    for harness_name, rel in _HOOK_CONFIG_RELPATHS:
        if rel in analyses_by_rel:
            harnesses[harness_name] = {**analyses_by_rel[rel], "config": (target_res / rel).as_posix()}
            continue
        analysis = _analyse_hook_config(target_res / rel, intended_local, runtime_ok)
        analyses_by_rel[rel] = analysis
        harnesses[harness_name] = {
            **analysis,
            "config": (target_res / rel).as_posix() if (target_res / rel).is_file() else None,
        }

    # Rebindable records = potential changes under --apply (dry-run changes none).
    records_total = 0
    for rel, analysis in analyses_by_rel.items():
        if (
            analysis["state"] in _MIGRATABLE_STATES
            and not analysis["restore_first"]
            and not analysis["operator_decision"]
        ):
            records_total += sum(
                1
                for r in analysis["managed_records"]
                if r.get("parseable") and r.get("path") and r["path"] != intended_local
            )

    migration_needed = any(
        h["state"] in _MIGRATION_ATTENTION_STATES for h in harnesses.values()
    )

    # Global OpenCode scope (book-independent by design — resolveBridgeScript
    # prefers the trusted book's local bridge; the survey only reports it).
    if client_config_dir is not None:
        oc_cfg_dir = Path(client_config_dir).expanduser().resolve()
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
        oc_cfg_dir = (base / "opencode").resolve()
    global_plugin = oc_cfg_dir / "plugins" / "meta-pc-corp.js"
    global_info: dict[str, Any] = {
        "present": global_plugin.is_file(),
        "managed": False,
        "path": global_plugin.as_posix(),
        "scope": "global",
        "v2_compatible": None,
        "migration_needed": False,
        "note": "no global client copy installed (local-only install is valid)",
    }
    if global_info["present"]:
        info = _inspect_opencode_js(global_plugin, "global")
        managed = bool(info.get("managed_by_meta_pc_corp"))
        v2 = bool(info.get("v2_compatible"))
        global_info.update(
            {
                "managed": managed,
                "v2_compatible": info.get("v2_compatible"),
                "migration_needed": bool(managed and not v2),
                "note": (
                    "legacy V1 export — re-install with hooks/install.py install-global"
                    if managed and not v2
                    else "managed global adapter (book-independent bridge resolution)"
                ),
            }
        )

    adapters = adapter_topology_view(
        detect_installed_adapters(target_res, client_config_dir=client_config_dir)
    )

    install_cli = (Path(__file__).resolve().parents[1] / "hooks" / "install.py").as_posix()
    next_step: str | None = None
    if any(h["state"] == "config_unreadable" or h["operator_decision"] for h in harnesses.values()):
        next_step = (
            "ambiguous or unreadable hook config(s) — left to the operator: review the "
            f"named config file(s) manually, then re-run {install_cli} migrate-hooks "
            f"--target {target_res.as_posix()} --dry-run --json"
        )
    elif any(h["restore_first"] for h in harnesses.values()):
        next_step = (
            "book-local runtime missing or uncompilable — canonical restore first: "
            f"python .attic/scripts/repair_attic.py --target {target_res.as_posix()}, "
            f"then re-install hooks idempotently ({install_cli} install --target "
            f"{target_res.as_posix()} --harness <harness>); never rebind to an unverified file"
        )
    elif migration_needed:
        next_step = (
            f"review then apply: python {install_cli} migrate-hooks --target "
            f"{target_res.as_posix()} --dry-run --json (report-only default), then --apply "
            "(separate explicit approval; originals saved under .attic/runtime/, excluded "
            "from Git and Hive; foreign hooks, order, settings, interpreter and red_policy "
            "preserved; affected configs restored on error)"
        )
    if adapters.get("duplicate_verdict") == "DUPLICATE":
        next_step = (
            (next_step + "; ") if next_step else ""
        ) + (
            "adapter duplication detected — quarantine runs ONLY via the SEPARATE "
            f"consent mechanism: python scripts/update_attic.py apply --target "
            f"{target_res.as_posix()} --migrate-adapters (its own confirmation; "
            "migrate-hooks never runs both under one implicit permission)"
        )

    return {
        "status": "OK",
        "target": target_res.as_posix(),
        "harnesses": harnesses,
        "global_opencode": global_info,
        "adapters": adapters,
        "migration_needed": migration_needed,
        "records_total": records_total,
        "next_step": next_step,
    }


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
    "OPENCODE_CLIENT_PLUGIN_RELPATH",
    "PRODUCT_PACKAGE_NAME",
    "SUPPORTED_ADAPTER_HARNESSES",
    "TRUST_REGISTRY_ENV",
    "adapter_topology_view",
    "build_delivery_manifest",
    "collect_delivery_items",
    "component_for_relpath",
    "compute_source_fingerprint",
    "detect_installed_adapters",
    "expected_opencode_client_plugin_text",
    "extract_opencode_plugin_settings",
    "has_opencode_v2_contract",
    "is_managed_relpath",
    "is_product_package",
    "is_trusted_attic",
    "list_trusted_attics",
    "migrate_duplicate_adapters",
    "read_installed_manifest",
    "read_normalized_payload",
    "read_package_metadata",
    "register_trusted_attic",
    "render_manifest_json",
    "render_opencode_client_plugin",
    "sha256_bytes",
    "survey_hook_migration",
    "trust_registry_path",
    "trust_status",
    "unregister_trusted_attic",
    "verify_manifest_integrity",
    "verify_source_inventory",
]
