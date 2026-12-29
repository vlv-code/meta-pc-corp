#!/usr/bin/env python3
"""Managed framework updater (.attic/scripts/ and .attic/skills/) with journaled restore.

v1.3 U1: ONE verified source resolution shared by check and apply — product
package identity (plugin.json name) with single-nested-package resolution for
clean clones, a pinned managed-composition floor verified before any journal
or write, and apply-time re-verification of the check report's source
fingerprint + expected_before hashes (the meta-project plan-pin pattern at
product scale). Every source refusal performs ZERO workspace mutations.

v1.3 U2 (packet h-fe9300062ed3): structural update-drift MIGRATION surface —
a SEPARATE manifest family (``migrate-plan`` / ``migrate-apply`` /
``migrate-restore``) for whole-missing structural files (policies + books)
and the append-only ``.gitignore`` exclusion merge. The code journal above
stays CODE-ONLY (the ``_is_managed_relpath`` guard is inviolable for it —
C19 discipline); ``check`` surfaces the structural drift as
``migration_drift`` (F6 verdict side; the inventory itself lives in
``inspect_attic.structural_drift_inventory``). Authorization (F2): missing
components are recreated only under ``--accept-old-install`` or a
``policies/migration-intent.json`` declaration; neither → REFUSED_UNDECLARED
naming BOTH interpretations per component (never auto-create). Lifecycle
(F1): plan-hash binding, drift recomputation (stale → re-plan), manifest
``IN_PROGRESS → APPLIED / ROLLED_BACK`` under
``.attic/reports/update-snapshots/migration-<stamp>/``, restore marks
ROLLED_BACK. R3: whole-missing files only — existing files (including Red
files) are never edited in place.
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        ATTIC_DELIVERY_EXCLUDED_SCRIPTS,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        is_attic_delivery_excluded,
        normalize_relpath,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._delivery import (
        EXPECTED_MANAGED_SCRIPTS,
        EXPECTED_MANAGED_SKILLS,
        IDENTITY_MANIFEST_NAME,
        MANIFEST_RELPATH,
        OPENCODE_CLIENT_PLUGIN_RELPATH,
        PRODUCT_PACKAGE_NAME,
        adapter_topology_view,
        build_delivery_manifest,
        collect_delivery_items,
        detect_installed_adapters,
        expected_opencode_client_plugin_text,
        is_managed_relpath as _delivery_is_managed_relpath,
        migrate_duplicate_adapters,
        read_installed_manifest,
        register_trusted_attic,
        render_manifest_json,
        survey_hook_migration,
        trust_status,
        verify_manifest_integrity,
    )
    from scripts._diag import installation_view
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
    from scripts.check_access import evaluate_session_access, parse_access_policy
    from scripts.inspect_attic import (
        MIGRATION_GITIGNORE_LINES,
        MIGRATION_INTENT_RELPATH,
        STRUCTURAL_COMPONENTS,
        structural_drift_inventory,
    )
    from scripts.pref_ledger import set_page as _pref_set_page
    from scripts.record_exp import (
        IDENTITY_PAGE_RELPATH,
        IdentityUnresolved,
        KIND_TO_FILE,
        KIND_TO_PREFIX,
        _ID_LINE_RE,
        _book_files,
        _canonical_id,
        _normalize_lines,
        _parse_experience_table,
        _rebuild_text,
        _scan_id_cells,
        _split_row_cells,
        _upgrade_c2_header_lines,
        build_identity_scaffold,
        resolve_identity,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        ATTIC_DELIVERY_EXCLUDED_SCRIPTS,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        is_attic_delivery_excluded,
        normalize_relpath,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._delivery import (
        EXPECTED_MANAGED_SCRIPTS,
        EXPECTED_MANAGED_SKILLS,
        IDENTITY_MANIFEST_NAME,
        MANIFEST_RELPATH,
        OPENCODE_CLIENT_PLUGIN_RELPATH,
        PRODUCT_PACKAGE_NAME,
        adapter_topology_view,
        build_delivery_manifest,
        collect_delivery_items,
        detect_installed_adapters,
        expected_opencode_client_plugin_text,
        is_managed_relpath as _delivery_is_managed_relpath,
        migrate_duplicate_adapters,
        read_installed_manifest,
        register_trusted_attic,
        render_manifest_json,
        survey_hook_migration,
        trust_status,
        verify_manifest_integrity,
    )
    from scripts._diag import installation_view
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
    from scripts.check_access import evaluate_session_access, parse_access_policy
    from scripts.inspect_attic import (
        MIGRATION_GITIGNORE_LINES,
        MIGRATION_INTENT_RELPATH,
        STRUCTURAL_COMPONENTS,
        structural_drift_inventory,
    )
    from scripts.pref_ledger import set_page as _pref_set_page
    from scripts.record_exp import (
        IDENTITY_PAGE_RELPATH,
        IdentityUnresolved,
        KIND_TO_FILE,
        KIND_TO_PREFIX,
        _ID_LINE_RE,
        _book_files,
        _canonical_id,
        _normalize_lines,
        _parse_experience_table,
        _rebuild_text,
        _scan_id_cells,
        _split_row_cells,
        _upgrade_c2_header_lines,
        build_identity_scaffold,
        resolve_identity,
    )

_SKIP_WALK_DIRS = frozenset({"__pycache__", ".git"})

# -- v1.3 U1: product-package identity + pinned managed composition -----------
# The composition sets are a FLOOR pinned from the product tree at this
# release: a valid source carries ALL of them (extras tolerated — future
# versions may add files). The change that evolves the managed inventory
# re-pins these sets in the same step. Old same-name root manifests fail the
# floor (auditor acceptance: the manifest name alone is NOT sufficient
# identity).
class SourceIdentityError(ValueError):
    """The --source root is not a verified meta-pc-corp product package."""


class SourceCompositionError(ValueError):
    """The source package misses part of the pinned managed inventory."""


_MANAGED_CLIENT_ADAPTER_RELPATHS = frozenset({OPENCODE_CLIENT_PLUGIN_RELPATH})
_OWNER_MARKER_LINE = f"_owner: {PRODUCT_PACKAGE_NAME}"


def _is_managed_relpath(relpath: str) -> bool:
    """Explicit allowlist for managed runtime files (.attic/{scripts,skills,hooks,adapters,manifest.json})."""
    return _delivery_is_managed_relpath(relpath)


def _is_managed_client_adapter_relpath(relpath: str) -> bool:
    """Narrow allowlist for managed per-attic client copies (updated ONLY if already owned by meta-pc-corp)."""
    return relpath in _MANAGED_CLIENT_ADAPTER_RELPATHS


def _is_owned_client_adapter_file(path: Path) -> bool:
    """True strictly when an existing client adapter file carries the meta-pc-corp ownership marker."""
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return _OWNER_MARKER_LINE in text


def _is_allowed_update_path(relpath: str, target_res: Path) -> bool:
    if _is_managed_relpath(relpath):
        return True
    if _is_managed_client_adapter_relpath(relpath):
        return _is_owned_client_adapter_file(target_res / relpath)
    return False


def _policy_upgrade_notices(target_res: Path) -> list[dict[str, str]]:
    """Read-only upgrade advisories for preserved policies (e.g. v1.3.1 -> v1.4.2 opencode harness)."""
    notices: list[dict[str, str]] = []
    access_md = target_res / "policies" / "access.md"
    if not access_md.is_file():
        return notices
    try:
        policy = parse_access_policy(access_md)
    except Exception:
        return notices
    if policy.parse_error is not None:
        return notices
    allowed = {h.strip().lower() for h in policy.allowed_harnesses}
    if "opencode" not in allowed and "*" not in allowed:
        notices.append(
            {
                "code": "OPENCODE_NOT_IN_ALLOWED_HARNESSES",
                "path": "policies/access.md",
                "message": (
                    "Preserved policies/access.md does not list 'opencode' in allowed_harnesses "
                    "(expected on workspaces initialized under v1.3.1). Policies are never modified "
                    "automatically during update; add it explicitly with operator approval via "
                    ".attic/scripts/manage_policy.py plan --root . --add-harness opencode"
                ),
            }
        )
    return notices


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(str(tmp_path), str(target))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_normalized_payload(path: Path) -> tuple[bool, str, bytes]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
        return True, text, text.encode("utf-8")
    except UnicodeDecodeError:
        return False, "", raw


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# -- v1.3 U1: source identity, resolution, composition floor -------------------


def _is_product_package(pkg: Path) -> bool:
    """Identity probe: a product package carries plugin.json with our name."""
    manifest = pkg / IDENTITY_MANIFEST_NAME
    if not manifest.is_file():
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and data.get("name") == PRODUCT_PACKAGE_NAME


def _resolve_source_package(source_root: Path) -> Path:
    """Resolve ONE verified product package from --source (check AND apply).

    Resolution order: (1) the root itself when it carries the product identity
    manifest; (2) a clean-clone root without the identity — the SINGLE nested
    directory carrying it, surfaced explicitly via ``source_resolved``; more
    than one nested candidate is an ambiguity refusal. A root with no identity
    at all (foreign project) is refused; an old same-name root manifest passes
    identity but fails the composition floor below (name alone is never
    sufficient — auditor acceptance).
    """
    root = Path(source_root)
    if not root.is_dir():
        raise SourceIdentityError(f"source does not exist or is not a directory: {root}")
    if _is_product_package(root):
        return root.resolve()
    candidates = [
        child
        for child in sorted(root.iterdir())
        if child.is_dir() and not child.name.startswith(".") and _is_product_package(child)
    ]
    if len(candidates) == 1:
        return candidates[0].resolve()
    if len(candidates) > 1:
        raise SourceIdentityError(
            "ambiguous source: multiple nested product packages found ("
            + ", ".join(str(c) for c in candidates)
            + ") — point --source at ONE product package directory"
        )
    raise SourceIdentityError(
        "no product package identity: expected plugin.json with name "
        f"\"{PRODUCT_PACKAGE_NAME}\" at the source root or in a single nested "
        "package directory — refusing an unverified source"
    )


def _verify_source_composition(pkg: Path) -> None:
    """Managed-composition floor: the source must carry the FULL pinned
    inventory (scripts + skills). FLOOR semantics — extras are tolerated
    (future versions may add files); any missing pinned entry means the
    package is older than or foreign to this updater. Verified before any
    journal creation or write (v1.3 U1, backlog §A1 treatment item 2).
    """
    scripts_dir = pkg / "scripts"
    present_scripts = (
        {p.name for p in scripts_dir.glob("*.py") if p.is_file()}
        if scripts_dir.is_dir()
        else set()
    )
    missing_scripts = sorted(EXPECTED_MANAGED_SCRIPTS - present_scripts)
    skills_dir = pkg / "skills"
    present_skills = (
        {d.name for d in skills_dir.iterdir() if d.is_dir() and not d.name.startswith(".")}
        if skills_dir.is_dir()
        else set()
    )
    missing_skills = sorted(EXPECTED_MANAGED_SKILLS - present_skills)
    # A24 auditor finding #6b: a skill DIRECTORY is not a skill — every
    # expected skill must carry its SKILL.md payload (the floor covers what
    # the recalled skills and the repair surface actually NEED to run).
    if skills_dir.is_dir():
        missing_skills = sorted(
            set(missing_skills)
            | {
                name
                for name in EXPECTED_MANAGED_SKILLS
                if not (skills_dir / name / "SKILL.md").is_file()
            }
        )
    if missing_scripts or missing_skills:
        raise SourceCompositionError(
            "source managed composition does not carry the pinned product inventory "
            f"(missing scripts: {missing_scripts}; missing skills: {missing_skills}) — "
            "the package is older than or foreign to this updater; refusing before "
            "any journal or write"
        )


def _collect_managed_sources(source_repo: Path) -> list[tuple[Path, str]]:
    """Collect (src_path, target_relpath) pairs from the unified delivery composition."""
    src_root = Path(source_repo).resolve()
    scripts_dir = src_root / "scripts"
    if not scripts_dir.is_dir():
        raise ValueError(f"source_repo/scripts directory not found: {scripts_dir}")

    items: list[tuple[Path, str]] = [
        (src, dest_rel)
        for src, dest_rel, _comp in collect_delivery_items(src_root)
        if _is_managed_relpath(dest_rel)
    ]
    items.sort(key=lambda pair: pair[1])
    return items


def _plan_managed_diff(
    target_res: Path,
    source_repo: Path,
) -> tuple[list[tuple[Path, str, bool, str, bytes]], list[str], list[str], int]:
    """Compare source_repo managed files against target/.attic/ without modifying disk."""
    sources = _collect_managed_sources(source_repo)
    plan: list[tuple[Path, str, bool, str, bytes]] = []
    changed_files: list[str] = []
    added_files: list[str] = []
    unchanged_count = 0

    for src_path, dest_rel in sources:
        if not _is_managed_relpath(dest_rel):
            raise ValueError(f"inviolable guard rejected non-managed path: {dest_rel}")
        is_text, text_val, norm_bytes = _read_normalized_payload(src_path)
        src_hash = _sha256_bytes(norm_bytes)
        dest_path = target_res / dest_rel
        if not dest_path.is_file():
            added_files.append(dest_rel)
            plan.append((src_path, dest_rel, is_text, text_val, norm_bytes))
        else:
            _, _, cur_bytes = _read_normalized_payload(dest_path)
            if _sha256_bytes(cur_bytes) != src_hash:
                changed_files.append(dest_rel)
                plan.append((src_path, dest_rel, is_text, text_val, norm_bytes))
            else:
                unchanged_count += 1

    # Include synthetic .attic/manifest.json in the planned diff so updates keep
    # local manifest + build_id atomically synchronized and rollback-covered (W3/W6).
    existing_manifest, existing_err = read_installed_manifest(target_res)
    src_manifest = build_delivery_manifest(
        source_repo,
        preserve_from=existing_manifest if existing_err is None else None,
    )
    man_text = render_manifest_json(src_manifest)
    man_bytes = man_text.encode("utf-8")
    man_hash = _sha256_bytes(man_bytes)
    man_dest = target_res / MANIFEST_RELPATH
    if not man_dest.is_file():
        added_files.append(MANIFEST_RELPATH)
        plan.append((Path(source_repo).resolve() / IDENTITY_MANIFEST_NAME, MANIFEST_RELPATH, True, man_text, man_bytes))
    else:
        _, _, cur_man_bytes = _read_normalized_payload(man_dest)
        if _sha256_bytes(cur_man_bytes) != man_hash:
            changed_files.append(MANIFEST_RELPATH)
            plan.append((Path(source_repo).resolve() / IDENTITY_MANIFEST_NAME, MANIFEST_RELPATH, True, man_text, man_bytes))
        else:
            unchanged_count += 1

    # Synchronize an ALREADY-INSTALLED managed OpenCode client copy (.opencode/plugins/meta-pc-corp.js)
    # against the rendered source template, preserving local bridge path and red_policy.
    # Never creates the file if absent; never modifies foreign user plugins without our marker.
    oc_client_path = target_res / OPENCODE_CLIENT_PLUGIN_RELPATH
    oc_template_path = Path(source_repo).resolve() / "adapters" / "opencode" / "plugin.js"
    if oc_client_path.is_file() and oc_template_path.is_file() and _is_owned_client_adapter_file(oc_client_path):
        _, cur_oc_text, cur_oc_bytes = _read_normalized_payload(oc_client_path)
        expected_oc_text = expected_opencode_client_plugin_text(
            target_res,
            oc_template_path,
            existing_text=cur_oc_text,
        )
        expected_oc_bytes = expected_oc_text.encode("utf-8")
        if _sha256_bytes(cur_oc_bytes) != _sha256_bytes(expected_oc_bytes):
            changed_files.append(OPENCODE_CLIENT_PLUGIN_RELPATH)
            plan.append(
                (oc_template_path, OPENCODE_CLIENT_PLUGIN_RELPATH, True, expected_oc_text, expected_oc_bytes)
            )
        else:
            unchanged_count += 1

    return plan, changed_files, added_files, unchanged_count


# -- v1.3 U1: source fingerprint + expected_before + check-report re-verification


def _source_fingerprint(sources: list[tuple[Path, str]]) -> str:
    """Canonical hash of the FULL managed source set (dest_rel + content hash).

    Detects any version/content swap of the source package between check and
    apply — including swaps invisible in the planned diff (unchanged files).
    """
    pairs: list[list[str]] = []
    for src_path, dest_rel in sources:
        _, _, norm_bytes = _read_normalized_payload(src_path)
        pairs.append([dest_rel, _sha256_bytes(norm_bytes)])
    pairs.sort()
    return _sha256_bytes(json.dumps(pairs, ensure_ascii=False).encode("utf-8"))


def _expected_before_map(
    target_res: Path, plan: list[tuple[Path, str, bool, str, bytes]]
) -> dict[str, str | None]:
    """Target-side before-hashes for every planned path (None = absent)."""
    before: dict[str, str | None] = {}
    for _, dest_rel, _, _, _ in plan:
        dest_path = target_res / dest_rel
        if dest_path.is_file():
            _, _, cur_bytes = _read_normalized_payload(dest_path)
            before[dest_rel] = _sha256_bytes(cur_bytes)
        else:
            before[dest_rel] = None
    return before


def _verify_check_report(
    target_res: Path,
    plan: list[tuple[Path, str, bool, str, bytes]],
    report: dict[str, object],
    current_fingerprint: str,
) -> dict[str, object] | None:
    """Re-verify a check report at apply time (meta-project plan-pin pattern).

    Returns a REFUSED_STALE_CHECK dict on ANY deviation — source fingerprint
    mismatch first, then planned-set divergence, then per-file before-hash
    mismatch — or None when the report still holds. Zero writes on every path.
    """
    if not isinstance(report, dict):
        return {
            "status": "REFUSED_STALE_CHECK",
            "stale_kind": "source",
            "reason": "check report is not a JSON object",
        }
    recorded_fp = report.get("source_fingerprint")
    if not isinstance(recorded_fp, str) or not recorded_fp:
        return {
            "status": "REFUSED_STALE_CHECK",
            "stale_kind": "source",
            "reason": "check report lacks source_fingerprint — the checked source cannot be re-verified",
        }
    if recorded_fp != current_fingerprint:
        return {
            "status": "REFUSED_STALE_CHECK",
            "stale_kind": "source",
            "reason": "source package content changed since the check report "
            "(fingerprint mismatch): version/content swap between check and apply",
        }
    recorded_eb = report.get("expected_before")
    if not isinstance(recorded_eb, dict):
        return {
            "status": "REFUSED_STALE_CHECK",
            "stale_kind": "target",
            "reason": "check report lacks the expected_before map",
        }
    planned = {dest_rel for _, dest_rel, _, _, _ in plan}
    if set(recorded_eb) != planned:
        diverged = sorted(set(recorded_eb) ^ planned)
        return {
            "status": "REFUSED_STALE_CHECK",
            "stale_kind": "target",
            "path": diverged[0] if diverged else None,
            "reason": "planned file set changed since the check report: " + ", ".join(diverged),
        }
    for dest_rel, recorded_hash in recorded_eb.items():
        dest_path = target_res / str(dest_rel)
        if dest_path.is_file():
            _, _, cur_bytes = _read_normalized_payload(dest_path)
            current_hash: str | None = _sha256_bytes(cur_bytes)
        else:
            current_hash = None
        if current_hash != recorded_hash:
            return {
                "status": "REFUSED_STALE_CHECK",
                "stale_kind": "target",
                "path": str(dest_rel),
                "reason": f"target file changed since the check report: {dest_rel}",
            }
    return None


def _legacy_delivery_components(target_res: Path) -> list[dict[str, Any]]:
    """A24 auditor finding #6a: dev-side tool remnants inside an installed
    book — REPORTED (path + sha256 + reason), never silently kept as
    up-to-date and never silently deleted; removal is an explicit operator
    decision (the repair/migrate surface owns it)."""
    out: list[dict[str, Any]] = []
    scripts_dir = target_res / ATTIC_DIR / "scripts"
    if not scripts_dir.is_dir():
        return out
    for name in sorted(ATTIC_DELIVERY_EXCLUDED_SCRIPTS):
        remnant = scripts_dir / name
        if remnant.is_file():
            try:
                digest: str | None = _sha256_bytes(remnant.read_bytes())
            except OSError:
                digest = None
            out.append(
                {
                    "path": f"{ATTIC_DIR}/scripts/{name}",
                    "sha256": digest,
                    "reason": (
                        "dev-side tool outside the delivery composition — "
                        "deployed by an older init; removal is an explicit "
                        "operator decision"
                    ),
                }
            )
    return out


def _attic_hooks_mode(target_res: Path) -> str:
    """Deployed hooks-mode as recorded in .attic/attic.json (absent == optional)."""
    try:
        data = json.loads((target_res / ATTIC_DIR / "attic.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return "optional"
    mode = data.get("hooks_mode")
    return mode if isinstance(mode, str) and mode else "optional"


def _client_adapter_state(target_res: Path) -> str:
    path = target_res / OPENCODE_CLIENT_PLUGIN_RELPATH
    if not path.is_file():
        return "MISSING"
    return "INSTALLED" if _is_owned_client_adapter_file(path) else "FOREIGN"


def _probe_harness(target_res: Path) -> str:
    if (target_res / OPENCODE_CLIENT_PLUGIN_RELPATH).is_file():
        return "opencode"
    if (target_res / ".claude" / "settings.json").is_file():
        return "zcode"
    if (target_res / ".codex" / "hooks.json").is_file():
        return "codex"
    return "opencode"


def _model_access_probe(
    target_res: Path,
    probe_model: str | None,
    probe_endpoint: str | None,
) -> tuple[str, list[dict[str, str]]]:
    """A32 P0-3: declared-identity compatibility preflight (read-only).

    The server side cannot OBSERVE the live client identity; the operator
    declares what their client presents (--probe-model / --probe-endpoint)
    and the deployed policy is evaluated against it BEFORE guard activation
    turns a mismatch into a runtime self-lockout (loopback-only corp-strict
    denies any presented provider endpoint).
    """
    if not probe_model and not probe_endpoint:
        return "not_checked", []
    if not probe_model or not probe_endpoint:
        return "not_checked", [
            {"code": "PROBE_INCOMPLETE",
             "message": "model-access probe needs BOTH --probe-model and --probe-endpoint"}
        ]
    try:
        policy = parse_access_policy(target_res / "policies" / "access.md")
    except OSError as exc:
        return "DENY", [{"code": "ACCESS_POLICY_UNREADABLE", "message": str(exc)}]
    if policy.parse_error:
        return "DENY", [{"code": "ACCESS_POLICY_MALFORMED", "message": policy.parse_error}]
    harness = _probe_harness(target_res)
    notices: list[dict[str, str]] = []
    model_d = evaluate_session_access(policy, harness=harness, model=probe_model)
    if model_d.get("decision") != "allow":
        notices.append({"code": "MODEL_NOT_ALLOWED", "message": str(model_d.get("reason"))})
        return "DENY", notices
    endpoint_d = evaluate_session_access(
        policy, harness=harness, model=probe_model, endpoint=probe_endpoint
    )
    if endpoint_d.get("decision") != "allow":
        notices.append({"code": "ENDPOINT_NOT_ALLOWED", "message": str(endpoint_d.get("reason"))})
        return "PARTIAL", notices
    return "OK", notices


def _trust_migration_surface(
    target_res: Path,
    status: str,
    *,
    model_access: str = "not_checked",
    model_notices: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    """A32 P0-1/P0-2/P0-4: additive trust-migration surface for check/apply.

    Reports trust registration state, the migration notices a pre-1.4.2 attic
    needs (plugin.js silently noops for untrusted roots), the seven-field
    status split with an honest OVERALL, and the preserved hooks-mode.
    Never mutates the workspace or the registry.
    """
    trust = trust_status(target_res)
    hooks_mode = _attic_hooks_mode(target_res)
    client_state = _client_adapter_state(target_res)
    inventory = structural_drift_inventory(target_res)
    installed_manifest = verify_manifest_integrity(target_res)
    workspace_ok = (
        not inventory["missing_components"]
        and not inventory["gitignore_missing_lines"]
        and not installed_manifest.get("missing")
        and not installed_manifest.get("modified")
    )
    notices: list[dict[str, str]] = []
    if not trust["registered"]:
        notices.append({
            "code": "TRUST_NOT_REGISTERED",
            "message": (
                "no trust registry entry for this attic: the OpenCode client "
                "plugin noops for untrusted roots (guard INACTIVE, not deny); "
                "register with operator consent via "
                "update_attic.py apply --register-trust"
            ),
        })
    notices.extend(model_notices or [])
    guard = (
        "ACTIVE"
        if trust["registered"] and hooks_mode != "disabled" and client_state == "INSTALLED"
        else "INACTIVE"
    )
    overall = (
        "ACTION_REQUIRED"
        if (
            not trust["registered"]
            or model_access in ("DENY", "PARTIAL")
            or client_state in ("MISSING", "FOREIGN")
            or not workspace_ok
        )
        else "OK"
    )
    return {
        "trust": {**trust, "registered_after": trust["registered"]},
        "migration_notices": notices,
        "hooks_mode_preserved": hooks_mode,
        "status_split": {
            "framework": status,
            "workspace": "HEALTHY" if workspace_ok else "DRIFT",
            "client_adapter": client_state,
            "client_loader": "not_checked",
            "trust": "REGISTERED" if trust["registered"] else "MISSING",
            "model_access": model_access,
            "guard": guard,
            "overall": overall,
        },
    }


SUPPORTED_ADAPTER_API_VERSIONS = frozenset({2})
SUPPORTED_WORKSPACE_SCHEMA_VERSIONS = frozenset({1})


def _package_versioning_refusal(pkg: Path) -> dict[str, object] | None:
    """A37 W4 (auditor report 2026-12-28): fail-closed versioning gate.

    A source package declaring an adapter API generation or workspace schema
    generation outside the supported contract is refused BEFORE any diff or
    write; packages that predate the four-parameter schema (fields absent)
    pass this gate and remain governed by the identity/composition gates.
    """
    try:
        meta = json.loads((pkg / "plugin.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    problems: list[str] = []
    adapter = meta.get("adapter_api_version")
    if adapter is not None and adapter not in SUPPORTED_ADAPTER_API_VERSIONS:
        problems.append(
            f"adapter_api_version={adapter!r} (supported: {sorted(SUPPORTED_ADAPTER_API_VERSIONS)})"
        )
    schema = meta.get("workspace_schema_version")
    if schema is not None and schema not in SUPPORTED_WORKSPACE_SCHEMA_VERSIONS:
        problems.append(
            f"workspace_schema_version={schema!r} (supported: {sorted(SUPPORTED_WORKSPACE_SCHEMA_VERSIONS)})"
        )
    if not problems:
        return None
    return {
        "status": "REFUSED_INCOMPATIBLE_PACKAGE",
        "reason": "package versioning outside the supported contract: " + "; ".join(problems),
    }


def check_update(
    target: Path,
    source_repo: Path,
    *,
    probe_model: str | None = None,
    probe_endpoint: str | None = None,
) -> dict[str, object]:
    """Read-only SHA-256 comparison of managed framework files.

    v1.3 U1: the source is resolved and its managed composition verified
    BEFORE any diff; the JSON result surfaces ``source_resolved``, the source
    ``source_fingerprint`` and the target-side ``expected_before`` map that a
    later ``apply --check-report`` re-verifies.
    """
    target_res = Path(target).resolve()
    if not (target_res / ATTIC_DIR).is_dir():
        return {"status": "ERROR", "reason": f"target is not an attic workspace: {target_res}"}
    try:
        pkg = _resolve_source_package(Path(source_repo))
        versioning_refusal = _package_versioning_refusal(pkg)
        if versioning_refusal is not None:
            return versioning_refusal
        _verify_source_composition(pkg)
        sources = _collect_managed_sources(pkg)
        plan, changed_files, added_files, unchanged_count = _plan_managed_diff(target_res, pkg)
    except SourceIdentityError as exc:
        return {"status": "REFUSED_SOURCE", "reason": str(exc)}
    except SourceCompositionError as exc:
        return {"status": "REFUSED_SOURCE_COMPOSITION", "reason": str(exc)}
    except (ValueError, OSError) as exc:
        return {"status": "ERROR", "reason": str(exc)}

    status = "UPDATE_AVAILABLE" if (changed_files or added_files) else "UP_TO_DATE"
    model_access, m_notices = _model_access_probe(target_res, probe_model, probe_endpoint)
    inventory = structural_drift_inventory(target_res)
    installed_manifest = verify_manifest_integrity(target_res)
    source_manifest = build_delivery_manifest(pkg)
    client_adapter_updates = [p for p in changed_files if _is_managed_client_adapter_relpath(p)]
    client_adapter_notices: list[dict[str, str]] = []
    oc_client_path = target_res / OPENCODE_CLIENT_PLUGIN_RELPATH
    if oc_client_path.is_file() and not _is_owned_client_adapter_file(oc_client_path):
        client_adapter_notices.append(
            {
                "code": "FOREIGN_CLIENT_PLUGIN_PRESERVED",
                "path": OPENCODE_CLIENT_PLUGIN_RELPATH,
                "message": (
                    f"Existing {OPENCODE_CLIENT_PLUGIN_RELPATH} lacks '{_OWNER_MARKER_LINE}' marker — "
                    "preserved untouched as a user-authored adapter."
                ),
            }
        )
    check_result: dict[str, object] = {
        "status": status,
        "changed_files": changed_files,
        "added_files": added_files,
        "client_adapter_updates": client_adapter_updates,
        "client_adapter_notices": client_adapter_notices,
        "policy_notices": _policy_upgrade_notices(target_res),
        "unchanged_count": unchanged_count,
        "source_resolved": str(pkg),
        "source_fingerprint": _source_fingerprint(sources),
        "source_version": source_manifest.get("package_version"),
        "source_build_id": source_manifest.get("build_id"),
        "installed_version": installed_manifest.get("package_version"),
        "installed_build_id": installed_manifest.get("build_id"),
        "locally_modified": list(installed_manifest.get("modified", [])),
        "expected_before": _expected_before_map(target_res, plan),
        "legacy_components": _legacy_delivery_components(target_res),
        "migration_drift": {
            "missing_components": inventory["missing_components"],
            "gitignore_missing_lines": inventory["gitignore_missing_lines"],
            "intent_declared": inventory["intent_declared"],
        },
        **_trust_migration_surface(target_res, status, model_access=model_access, model_notices=m_notices),
    }
    # A37 W1: additive global-first adapter topology + DUPLICATE_ADAPTERS
    # notice (check stays READ-ONLY — migration runs only in apply with the
    # explicit --migrate-adapters consent flag).
    check_result["adapter_topology"] = adapter_topology_view(
        detect_installed_adapters(target_res)
    )
    if check_result["adapter_topology"]["duplicate_verdict"] == "DUPLICATE":
        notices_list = check_result.setdefault("migration_notices", [])
        notices_list.append(
            {
                "code": "DUPLICATE_ADAPTERS",
                "path": OPENCODE_CLIENT_PLUGIN_RELPATH,
                "message": (
                    f"{check_result['adapter_topology']['duplicate_reason']} "
                    "Consent-gated migration: apply --migrate-adapters quarantines "
                    "per-attic client copies under .attic/runtime/deprecated-adapters; "
                    "nothing is auto-deleted and ambiguous topologies fail closed."
                ),
            }
        )
    # A37 W3: unified installation view (ADDITIVE). Check's own probes (trust
    # surface, declared-model access preflight, build comparison) supply the
    # tool-component evidence; anything it did not probe stays NOT_CHECKED.
    check_result["installation_view"] = installation_view(
        target_res,
        package_source=pkg,
        probed=_check_view_probed(check_result, probe_model, probe_endpoint),
    )
    # A45-W4 (report §6): the hook-migration report surfaces through check —
    # a READ-ONLY survey (parse-only, no stored command executed, no whole
    # config printed). The migration itself runs ONLY via hooks/install.py
    # migrate-hooks --apply with its separate explicit approval; the adapter
    # duplication stays the separate --migrate-adapters consent mechanism.
    check_result["hooks_migration"] = survey_hook_migration(target_res)
    return check_result


def _rollback_applied(
    target_res: Path,
    snapshot_dir: Path,
    applied_entries: list[dict[str, Any]],
) -> None:
    for entry in reversed(applied_entries):
        rel = str(entry["path"])
        if not (_is_managed_relpath(rel) or (_is_managed_client_adapter_relpath(rel) and entry.get("existed"))):
            continue
        dest = target_res / rel
        if entry["existed"]:
            snap_file = snapshot_dir / str(entry["snapshot_file"])
            raw = snap_file.read_bytes()
            if _is_managed_client_adapter_relpath(rel) and _OWNER_MARKER_LINE.encode("utf-8") not in raw:
                continue
            try:
                atomic_write_text(dest, raw.decode("utf-8").replace("\r\n", "\n"))
            except UnicodeDecodeError:
                _atomic_write_bytes(dest, raw)
        else:
            if dest.exists():
                dest.unlink()


def _check_view_probed(
    check_result: dict[str, object],
    probe_model: str | None,
    probe_endpoint: str | None,
) -> dict[str, Any]:
    """A37 W3: map ``check_update``'s own probe outputs to view components.

    Only what check ACTUALLY probed this invocation becomes evidence; anything
    else stays absent and the shared builder reports it honestly as NOT_CHECKED.
    """
    probed: dict[str, Any] = {}
    split = check_result.get("status_split") or {}
    client_state = str(split.get("client_adapter") or "")
    if client_state == "INSTALLED":
        probed["hooks"] = {
            "status": "OK",
            "evidence": "client adapter state INSTALLED (trust migration surface)",
        }
    elif client_state:
        probed["hooks"] = {
            "status": "ACTION_REQUIRED",
            "evidence": f"client adapter state {client_state}",
        }
    model_access = str(split.get("model_access") or "")
    if model_access == "OK":
        probed["model_access"] = {
            "status": "OK",
            "evidence": f"declared model {probe_model!r} preflight OK under the deployed access policy",
        }
    elif model_access in ("PARTIAL", "DENY"):
        probed["model_access"] = {
            "status": "ACTION_REQUIRED",
            "evidence": f"model/endpoint access probe: {model_access}",
        }
    elif model_access:
        probed["model_access"] = {
            "status": "NOT_CHECKED",
            "evidence": "no --probe-model declared",
        }
    if probe_endpoint:
        notices = check_result.get("migration_notices") or []
        endpoint_denied = any(
            str(n.get("code")) == "ENDPOINT_NOT_ALLOWED"
            for n in notices
            if isinstance(n, dict)
        )
        probed["endpoint_access"] = {
            "status": "ACTION_REQUIRED" if endpoint_denied else "OK",
            "evidence": f"endpoint {probe_endpoint!r} evaluated during the access probe",
        }
    source_build = check_result.get("source_build_id")
    installed_build = check_result.get("installed_build_id")
    if source_build and installed_build and source_build == installed_build:
        probed["runtime_compatibility"] = {
            "status": "OK",
            "evidence": f"source build_id == installed build_id ({source_build})",
        }
    elif source_build and installed_build:
        probed["runtime_compatibility"] = {
            "status": "ACTION_REQUIRED",
            "evidence": (
                f"source build {source_build} differs from installed "
                f"{installed_build} — update available"
            ),
        }
    else:
        probed["runtime_compatibility"] = {
            "status": "NOT_CHECKED",
            "evidence": "build metadata incomplete",
        }
    return probed


def _post_adapter_topology(
    result: dict[str, object],
    target_res: Path,
    migrate_adapters: bool,
    package_source: Path | None = None,
) -> dict[str, object]:
    """A37 W1: additive adapter topology; migration ONLY with explicit consent.

    Runs after every successful apply path (including the UP_TO_DATE early
    return); refusal paths never reach here — a refused apply migrates nothing
    (fail closed). The migration itself re-detects the topology and enforces
    the consent/ambiguity rules inside ``migrate_duplicate_adapters``.

    A37 W3: with ``package_source`` the additive unified installation view is
    attached; apply probes no hooks/model/endpoint components itself, so those
    stay honestly NOT_CHECKED in the apply view.
    """
    result["adapter_topology"] = adapter_topology_view(
        detect_installed_adapters(target_res)
    )
    if migrate_adapters:
        result["adapter_migration"] = migrate_duplicate_adapters(target_res, consent=True)
    if package_source is not None:
        result["installation_view"] = installation_view(
            target_res, package_source=package_source
        )
    return result


def apply_update(
    target: Path,
    source_repo: Path,
    *,
    confirm: bool = False,
    write_log: dict[str, object] | None = None,
    check_report: dict[str, object] | None = None,
    register_trust: bool = False,
    migrate_adapters: bool = False,
) -> dict[str, object]:
    """Verify the source, then snapshot, journal, and atomically update ONLY
    .attic/scripts/ and .attic/skills/.

    v1.3 U1: source resolution, the managed-composition floor, and — when a
    check report is supplied — the expected_before re-verification ALL happen
    before the workspace lock, before journal creation, and before the first
    write; every refusal performs ZERO workspace mutations.

    The Write-Policy gate is enforced INSIDE the library (s4 enforcement,
    Assignment 4): a bare call under ``Write Policy: deny`` fails closed
    (REFUSED_WRITE_POLICY, zero mutations) — the former "bare apply_update is
    ungated" backward-compat note is retired; ``confirm=True`` (CLI
    ``--confirm-write`` passthrough) authorizes. ``write_log`` (v1.2 §B / s2,
    optional keyword): a pre-computed Write-Policy authorization fragment
    merged into the journal for honest visibility; when omitted the library
    derives it from its own gate decision. The journal stays byte-identical
    when the policy is inactive (uninitialized roots — empty fragment).
    ``check_report`` (v1.3 U1, optional keyword): the
    JSON object of a prior ``check`` run; when present, apply re-verifies its
    source fingerprint and expected_before hashes and refuses with
    REFUSED_STALE_CHECK on any drift. When absent, apply executes its own
    plan and reports ``re_planned: true`` (the meta-project RE-PLANNED
    pattern — an honest notice, not a silent re-plan).
    """
    target_res = Path(target).resolve()
    if register_trust:
        # A32 P0-2: the flag IS the operator consent; registration is a
        # user-profile operation, independent of the workspace Write-Policy
        # gate below (which governs workspace mutations only).
        register_trusted_attic(target_res)
    # s4 (library enforcement, Assignment 4): the Write-Policy gate is enforced
    # HERE, fail-closed — a bare call refuses under deny before any verification
    # or mutation (the CLI keeps its own gate-before-lock and passes confirm
    # through; a pre-computed write_log stays an idempotent override).
    auth = authorize_write(target_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    if write_log is None:
        write_log = write_log_fragment(auth)
    if not (target_res / ATTIC_DIR).is_dir():
        return {"status": "ERROR", "reason": f"target is not an attic workspace: {target_res}"}

    try:
        pkg = _resolve_source_package(Path(source_repo))
        versioning_refusal = _package_versioning_refusal(pkg)
        if versioning_refusal is not None:
            return versioning_refusal
        _verify_source_composition(pkg)
        sources = _collect_managed_sources(pkg)
        plan, changed_files, added_files, _ = _plan_managed_diff(target_res, pkg)
    except SourceIdentityError as exc:
        return {"status": "REFUSED_SOURCE", "reason": str(exc)}
    except SourceCompositionError as exc:
        return {"status": "REFUSED_SOURCE_COMPOSITION", "reason": str(exc)}
    except (ValueError, OSError) as exc:
        return {"status": "ERROR", "reason": str(exc)}

    if check_report is not None:
        stale = _verify_check_report(target_res, plan, check_report, _source_fingerprint(sources))
        if stale is not None:
            return stale

    if not plan:
        up_to_date: dict[str, object] = {
            "status": "UP_TO_DATE",
            "updated_files": [],
            "added_files": [],
            "client_adapter_updates": [],
            "policy_notices": _policy_upgrade_notices(target_res),
            "journal_path": None,
            "source_resolved": str(pkg),
            "re_planned": check_report is None,
            **_trust_migration_surface(target_res, "UP_TO_DATE"),
        }
        return _post_adapter_topology(up_to_date, target_res, migrate_adapters, package_source=pkg)

    result = _apply_update_locked(
        target_res,
        plan,
        changed_files,
        added_files,
        write_log=write_log,
        source_resolved=str(pkg),
        re_planned=check_report is None,
        source_repo=Path(source_repo).resolve(),
        check_report=check_report,
    )
    if str(result.get("status", "")).startswith("REFUSED"):
        # A refused apply migrates NOTHING (fail closed) — topology/view keys stay absent.
        return result
    return _post_adapter_topology(result, target_res, migrate_adapters, package_source=pkg)


@workspace_lock
def _apply_update_locked(
    target_res: Path,
    plan: list[tuple[Path, str, bool, str, bytes]],
    changed_files: list[str],
    added_files: list[str],
    *,
    write_log: dict[str, object] | None,
    source_resolved: str,
    re_planned: bool,
    source_repo: Path | None = None,
    check_report: dict[str, object] | None = None,
) -> dict[str, object]:
    """Write phase under the workspace lock (v1.3 U1: reached only after every
    verification gate passed — snapshots, journal, atomic replace, index).

    A24 auditor finding #4 (v1.4 HANDOFF.ru.md §4) — the check→write window:
    every pre-lock verification ran BEFORE the lock; between a passing check
    and lock acquisition a competing writer can land. When ``source_repo`` is
    supplied, the plan is RECOMPUTED and RE-VERIFIED INSIDE THE LOCK, before
    the first write: a pinned check report re-runs its verification
    (REFUSED_STALE_CHECK on any drift — zero writes, zero journal), and an
    unpinned apply plans against the CURRENT target state. The checked bytes
    are the installed bytes by construction."""
    if source_repo is not None:
        try:
            pkg_locked = _resolve_source_package(Path(source_repo))
            _verify_source_composition(pkg_locked)
            sources_locked = _collect_managed_sources(pkg_locked)
            plan, changed_files, added_files, _ = _plan_managed_diff(
                target_res, pkg_locked
            )
        except SourceIdentityError as exc:
            return {"status": "REFUSED_SOURCE", "reason": str(exc)}
        except SourceCompositionError as exc:
            return {"status": "REFUSED_SOURCE_COMPOSITION", "reason": str(exc)}
        except (ValueError, OSError) as exc:
            return {"status": "ERROR", "reason": str(exc)}
        if check_report is not None:
            stale = _verify_check_report(
                target_res, plan, check_report, _source_fingerprint(sources_locked)
            )
            if stale is not None:
                return stale
        if not plan:
            return {
                "status": "UP_TO_DATE",
                "updated_files": [],
                "added_files": [],
                "client_adapter_updates": [],
                "policy_notices": _policy_upgrade_notices(target_res),
                "journal_path": None,
                "source_resolved": str(pkg_locked),
                "re_planned": check_report is None,
            }
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot_rel = f"{ATTIC_DIR}/reports/update-snapshots/{stamp}"
    journal_rel = f"{ATTIC_DIR}/reports/update-{stamp}.json"
    seq = 2
    while (target_res / snapshot_rel).exists() or (target_res / journal_rel).exists():
        suffix = f"{stamp}-{seq}"
        snapshot_rel = f"{ATTIC_DIR}/reports/update-snapshots/{suffix}"
        journal_rel = f"{ATTIC_DIR}/reports/update-{suffix}.json"
        seq += 1

    snapshot_dir = target_res / snapshot_rel
    journal_entries: list[dict[str, Any]] = []
    for _, dest_rel, _, _, _ in plan:
        if not _is_allowed_update_path(dest_rel, target_res):
            return {"status": "REFUSED_PATH", "reason": f"non-managed path blocked: {dest_rel}"}
        dest_path = target_res / dest_rel
        if dest_path.is_file():
            snap_sub = f"files/{dest_rel}"
            _atomic_write_bytes(snapshot_dir / snap_sub, dest_path.read_bytes())
            journal_entries.append({"path": dest_rel, "existed": True, "snapshot_file": snap_sub})
        else:
            journal_entries.append({"path": dest_rel, "existed": False, "snapshot_file": None})

    journal_payload = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "update",
        "created_at": utc_now_iso(),
        "snapshot_dir": snapshot_rel,
        "updated_files": changed_files,
        "added_files": added_files,
        "entries": journal_entries,
        # v1.2 §B (s2): Write-Policy authorization log (empty when the gate
        # is inactive or no authorization was exercised via the CLI surface).
        **(write_log or {}),
    }
    atomic_write_text(
        target_res / journal_rel,
        json.dumps(journal_payload, indent=2, ensure_ascii=False) + "\n",
    )

    applied_entries: list[dict[str, Any]] = []
    index_path = target_res / ATTIC_DIR / "index.md"
    index_snap_bytes: bytes | None = index_path.read_bytes() if index_path.is_file() else None
    try:
        for idx, (_, dest_rel, is_text, text_val, norm_bytes) in enumerate(plan):
            dest_path = target_res / dest_rel
            if is_text:
                atomic_write_text(dest_path, text_val)
            else:
                _atomic_write_bytes(dest_path, norm_bytes)
            applied_entries.append(journal_entries[idx])

        # W6 #4: index rebuild + post-update manifest check run INSIDE the
        # rollback-protected block so a failure at build_index rolls back every
        # replaced file and restores the previous index cleanly.
        build_index(target_res, write=True)
        post_check = verify_manifest_integrity(target_res)
        if post_check["present"] and not post_check["valid"]:
            raise RuntimeError(
                "post-update manifest integrity failed "
                f"(missing={len(post_check['missing'])}, modified={len(post_check['modified'])})"
            )
    except Exception as exc:  # noqa: BLE001 - intentional atomic batch rollback
        _rollback_applied(target_res, snapshot_dir, applied_entries)
        if index_snap_bytes is not None:
            try:
                _atomic_write_bytes(index_path, index_snap_bytes)
            except OSError:
                pass
        return {
            "status": "ROLLED_BACK",
            "failed_path": dest_rel if "dest_rel" in locals() else f"{ATTIC_DIR}/index.md",
            "error": str(exc),
            "journal_path": journal_rel,
        }

    client_adapter_updates = [p for p in changed_files if _is_managed_client_adapter_relpath(p)]
    out_res: dict[str, object] = {
        "status": "UPDATED",
        "updated_files": changed_files,
        "added_files": added_files,
        "client_adapter_updates": client_adapter_updates,
        "policy_notices": _policy_upgrade_notices(target_res),
        "journal_path": journal_rel,
        "source_resolved": source_resolved,
        "re_planned": re_planned,
        **_trust_migration_surface(target_res, "UPDATED"),
    }
    if client_adapter_updates:
        out_res["client_reload_note"] = (
            "Managed client adapter copy was updated ("
            + ", ".join(client_adapter_updates)
            + "); restart OpenCode and verify the loaded plugin version."
        )
    return out_res


@workspace_lock
def restore_update(target: Path, journal_path: Path, *, confirm: bool = False) -> dict[str, object]:
    """Restore managed framework files from an update journal and remove newly added files."""
    # s4 family, A16 expansion (wave 6, operator ruling (a)): the Write-Policy
    # gate is enforced HERE, fail-closed — a bare call refuses before any
    # journal read or mutation (the CLI keeps its own gate and passes confirm
    # through; the apply_update block is the in-module precedent).
    target_res = Path(target).resolve()
    auth = authorize_write(target_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])

    # A24 auditor finding #6c (v1.4 HANDOFF.ru.md §6): apply RETURNS a
    # target-relative journal_path — restore resolves a RELATIVE journal path
    # against the TARGET (not the CWD): the journal handed back by apply must
    # restore from ANY working folder. Absolute paths are unchanged.
    j_path = Path(journal_path)
    if not j_path.is_absolute():
        j_path = target_res / j_path
    if not j_path.is_file():
        return {"status": "ERROR", "reason": f"journal file not found: {j_path}"}

    try:
        journal = json.loads(j_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"invalid journal JSON: {exc}"}

    if not isinstance(journal, dict) or not isinstance(journal.get("entries"), list):
        return {"status": "ERROR", "reason": "malformed update journal"}

    snap_rel = journal.get("snapshot_dir")
    if not isinstance(snap_rel, str) or not snap_rel.strip():
        return {"status": "ERROR", "reason": "journal missing snapshot_dir"}
    try:
        norm_snap_rel = normalize_relpath(snap_rel, target_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid snapshot_dir: {exc}"}
    expected_prefix = f"{ATTIC_DIR}/reports/update-snapshots/"
    if not norm_snap_rel.startswith(expected_prefix) or len(norm_snap_rel) <= len(expected_prefix):
        return {
            "status": "REFUSED_PATH",
            "reason": f"snapshot_dir must be confined under {expected_prefix}",
        }
    snapshot_dir = (target_res / norm_snap_rel).resolve()

    validated: list[dict[str, Any]] = []
    for entry in journal["entries"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            return {"status": "ERROR", "reason": "malformed journal entry"}
        try:
            rel = normalize_relpath(entry["path"], target_res)
        except ValueError as exc:
            return {"status": "REFUSED_PATH", "reason": f"path traversal in journal: {exc}"}
        is_client_adapter = _is_managed_client_adapter_relpath(rel)
        if not (_is_managed_relpath(rel) or is_client_adapter):
            return {
                "status": "REFUSED_PATH",
                "path": rel,
                "reason": f"inviolable guard blocked non-managed path in journal: {rel}",
            }
        if is_client_adapter and not entry.get("existed"):
            return {
                "status": "REFUSED_PATH",
                "path": rel,
                "reason": f"client adapter entry must reference a previously existing owned copy: {rel}",
            }
        snap_file: Path | None = None
        if entry.get("existed"):
            s_file_rel = entry.get("snapshot_file")
            if not isinstance(s_file_rel, str) or not s_file_rel.strip():
                return {"status": "ERROR", "reason": f"missing snapshot_file for {rel}"}
            snap_file = (snapshot_dir / s_file_rel).resolve()
            try:
                snap_file.relative_to(snapshot_dir)
            except ValueError:
                return {"status": "REFUSED_PATH", "reason": "snapshot traversal rejected"}
            if not snap_file.is_file():
                return {"status": "ERROR", "reason": f"snapshot file missing: {s_file_rel}"}
            if is_client_adapter:
                if not _is_owned_client_adapter_file(snap_file):
                    return {
                        "status": "REFUSED_PATH",
                        "path": rel,
                        "reason": f"refusing to restore client adapter snapshot lacking '{_OWNER_MARKER_LINE}' marker: {rel}",
                    }
                dest_existing = target_res / rel
                if dest_existing.is_file() and not _is_owned_client_adapter_file(dest_existing):
                    return {
                        "status": "REFUSED_PATH",
                        "path": rel,
                        "reason": f"refusing to overwrite foreign user plugin lacking '{_OWNER_MARKER_LINE}' marker: {rel}",
                    }
        validated.append({"path": rel, "existed": bool(entry.get("existed")), "snap_file": snap_file})

    restored_files: list[str] = []
    removed_files: list[str] = []
    try:
        for entry in validated:
            rel = str(entry["path"])
            dest = target_res / rel
            if entry["existed"]:
                snap_file = entry["snap_file"]
                assert isinstance(snap_file, Path)
                raw = snap_file.read_bytes()
                try:
                    atomic_write_text(dest, raw.decode("utf-8").replace("\r\n", "\n"))
                except UnicodeDecodeError:
                    _atomic_write_bytes(dest, raw)
                restored_files.append(rel)
            else:
                if dest.exists():
                    dest.unlink()
                removed_files.append(rel)

        if (target_res / ATTIC_DIR).is_dir():
            build_index(target_res, write=True)
    except Exception as exc:  # noqa: BLE001 — honest recovery plan if restore fails mid-way (W6 #4)
        return {
            "status": "RESTORE_INCOMPLETE",
            "error": str(exc),
            "restored_files": restored_files,
            "removed_files": removed_files,
            "journal_path": j_path.as_posix(),
            "recovery_plan": (
                "Snapshots and journal remain intact; resolve the filesystem error and "
                f"re-run update_attic.py restore --target {target_res.as_posix()} "
                f"--journal {j_path.as_posix()} --confirm-write"
            ),
        }

    return {
        "status": "RESTORED",
        "restored_files": restored_files,
        "removed_files": removed_files,
    }


# -- v1.3 U2: structural update-drift migration surface (packet h-fe9300062ed3) --
# The code journal above stays CODE-ONLY — the _is_managed_relpath guard is
# inviolable for it (C19 discipline). The migration surface is a SEPARATE,
# dedicated manifest family under .attic/reports/update-snapshots/migration-
# <stamp>/: whole-missing structural files (R3 — existing files, including
# Red files, are NEVER edited in place), the append-only .gitignore exclusion
# merge (F4), the policies/migration-intent.json authorization (F2), and the
# tune-pattern lifecycle (plan-hash binding; IN_PROGRESS -> APPLIED /
# ROLLED_BACK; restore marks ROLLED_BACK).


def _migration_plan_hash(plan: dict[str, Any]) -> str:
    """Canonical plan hash over every field EXCEPT ``plan_hash`` itself."""
    payload = {k: v for k, v in plan.items() if k != "plan_hash"}
    return _sha256_bytes(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def _migration_actions_key(actions: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Order-independent action identity for the staleness comparison."""
    key: list[tuple[str, str, str]] = []
    for action in actions:
        if not isinstance(action, dict):
            key.append((str(action), "?", "?"))
            continue
        if action.get("action") == "append":
            joined = ",".join(str(x) for x in action.get("missing_lines", []))
            key.append((str(action.get("path")), "append", joined))
        else:
            key.append((
                str(action.get("path")),
                str(action.get("action")),
                str(action.get("source_sha256")),
            ))
    return sorted(key)


def _migration_declared_intents(target_res: Path) -> tuple[dict[str, str], list[str]]:
    """(declared components, issues) from policies/migration-intent.json."""
    declared: dict[str, str] = {}
    issues: list[str] = []
    intent_path = target_res / MIGRATION_INTENT_RELPATH
    if not intent_path.is_file():
        return declared, issues
    try:
        raw = json.loads(intent_path.read_text(encoding="utf-8"))
        comps = raw.get("components") if isinstance(raw, dict) else None
        if isinstance(comps, dict):
            declared = {
                str(k): str(v)
                for k, v in comps.items()
                if v == "intentionally-absent" and str(k) in STRUCTURAL_COMPONENTS
            }
        else:
            issues.append(f"{MIGRATION_INTENT_RELPATH}: 'components' missing or not an object")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        issues.append(f"{MIGRATION_INTENT_RELPATH} unreadable: {exc}")
    return declared, issues


def _migration_gitignore_state(target_res: Path) -> tuple[bool, str, list[str]]:
    """(existed, text, missing_lines) for the .gitignore exclusion merge."""
    gi_path = target_res / ".gitignore"
    existed = gi_path.is_file()
    text = gi_path.read_text(encoding="utf-8") if existed else ""
    present = {ln.strip() for ln in text.replace("\r\n", "\n").split("\n")}
    missing = [ln for ln in MIGRATION_GITIGNORE_LINES if ln not in present]
    return existed, text, missing


def _migration_gitignore_diff(text: str, missing: list[str]) -> list[str]:
    """Unified-diff preview of the append-only merge (empty when nothing to add)."""
    if not missing:
        return []
    before = text.splitlines()
    after = before + list(missing)
    return list(difflib.unified_diff(
        before,
        after,
        fromfile=".gitignore",
        tofile=".gitignore (post-migration)",
        lineterm="",
    ))


def _migration_build_actions(
    pkg: Path,
    missing: list[str],
    declared: dict[str, str],
    gi_missing: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """(actions, skipped, template_missing) for the current drift state."""
    actions: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    template_missing: list[str] = []
    for rel in missing:
        if rel in declared:
            skipped.append({"path": rel, "note": declared[rel]})
            continue
        tmpl = pkg / "templates" / rel
        try:
            if not tmpl.is_file():
                template_missing.append(rel)
                continue
            src_hash = _sha256_bytes(tmpl.read_bytes())
        except OSError:
            template_missing.append(rel)
            continue
        actions.append({
            "path": rel,
            "action": "create",
            "template": f"templates/{rel}",
            "source_sha256": src_hash,
        })
    if gi_missing:
        actions.append({
            "path": ".gitignore",
            "action": "append",
            "missing_lines": list(gi_missing),
        })
    return actions, skipped, template_missing


# -- v1.3 WAVE C (C2/H2): content-level migration extensions ---------------
# Adjudicated F6 extensions 1-4 (packets h-6fab0e423f69 + Reading C
# ratification h-dda7583e5e06). The B2/U2 machinery is REUSED as-is
# (plan-hash binding, order-independent staleness keys, manifest state
# machine, snapshots, rollback) — NO new CLI family (R7). The four
# extensions: (1) prefix-assignment — idempotent prepend of the
# stamp-declared instance code to STAMPED bare-ID rows (bare records stay
# bare: the ratified no-retroactive-authorship clause); (2) provenance-
# backfill — the F4 book-level «unknown authorship» comment (once per book)
# + the R3 header-upgrade live+archives with R8 UTC-ISO stamps; (3)
# AGENTS.md section-merge — union/append of the marker section, NEVER
# replacing individual rules/policies/active identity (declared-intents
# protection is structural: append-only + marker idempotence); (4)
# identity-page deployment — create-if-missing through the pref_ledger
# gate, NEVER overwrites. Every content action binds source hashes for the
# staleness identity; every apply re-derives INSIDE the lock (the gitignore
# idiom) so a re-run is the recovery path.


PROVENANCE_MARKER = "attic-provenance:"
AGENTS_SECTION_MARKER = "<!-- attic-instance-identity:v1 -->"

#: created_by stamp shape "<CODE>:<role>" — the CODE segment is what the
#: prefix-assignment prepends (the record's OWN declared code; foreign
#: stamps travel with THEIR code — never re-coded locally).
_C2_STAMP_CODE_RE = re.compile(r"^([0-9A-F]{4}):")

_C2_CONTENT_REWRITE_ACTIONS = frozenset(
    {"prefix-assign", "provenance-backfill", "agents-section-merge"}
)
_C2_PREFIX_BY_REL = {
    relpath: KIND_TO_PREFIX[kind] for kind, relpath in KIND_TO_FILE.items()
}


def _c2_prepend_to_row(line: str, code: str) -> str | None:
    """Byte surgery on ONE row: prepend ``code-`` to the bare ID cell, every
    other byte of the line untouched (P5). None when the row is not a bare-ID
    row (already composite — the idempotent no-op)."""
    m = _ID_LINE_RE.match(line)
    if not m or m.group(1):
        return None
    cell = re.match(r"^(\|\s*)((?:SOL|FAIL|OBS)-\d+)(\s*\|.*)$", line, re.IGNORECASE)
    if not cell:
        return None
    return f"{cell.group(1)}{code}-{cell.group(2)}{cell.group(3)}"


def _c2_stamped_bare_rows(text: str) -> list[tuple[int, str, str, str]]:
    """[(line_no, from, to, code)] — stamped rows whose ID cell is still the
    BARE serial: the prefix-assignment repair set. Stamped = a 9-cell row
    whose created_by carries a 4-hex code. Unstamped and malformed-stamp rows
    are NOT in the set (they stay bare forever — no retroactive authorship)."""
    rows: list[tuple[int, str, str, str]] = []
    for lineno, line in enumerate(_normalize_lines(text).split("\n"), 1):
        m = _ID_LINE_RE.match(line)
        if not m or m.group(1):
            continue  # no ID cell, or already a composite
        cells = _split_row_cells(line)
        if len(cells) < 9:
            continue
        stamp_match = _C2_STAMP_CODE_RE.match(cells[6].strip())
        if not stamp_match:
            continue  # unstamped or malformed stamp — left untouched
        typ = m.group(2).upper()
        serial = int(m.group(3))
        code = stamp_match.group(1).upper()
        rows.append(
            (lineno, _canonical_id(None, typ, serial), _canonical_id(code, typ, serial), code)
        )
    return rows


def _c2_unattributed_serials(texts: list[str]) -> list[int]:
    """Serials of the records whose authorship is UNKNOWN: bare-ID rows that
    are not stamped (a stamped bare row carries created_by — its authorship
    is known; composites carry their code). The provenance range keys on
    these — F4 marks «происхождение неизвестно», never attributed records."""
    serials: list[int] = []
    for text in texts:
        for line in _normalize_lines(text).split("\n"):
            m = _ID_LINE_RE.match(line)
            if not m:
                continue
            canonical = _canonical_id(m.group(1), m.group(2), int(m.group(3)))
            if len(canonical.split("-")) != 2:
                continue  # composite — attributed by its code
            cells = _split_row_cells(line)
            if len(cells) >= 9 and cells[6].strip():
                continue  # stamped bare row — authorship known
            serials.append(int(m.group(3)))
    return serials


def _c2_read_book_texts(target_res: Path, relpath: str) -> list[tuple[Path, str]]:
    """[(path, normalized text)] for a book's live file + ALL archives —
    read-error tolerant (unreadable files are skipped, the P4 scan idiom)."""
    live, archives = _book_files(target_res, relpath)
    out: list[tuple[Path, str]] = []
    for path in ([live] if live is not None else []) + archives:
        try:
            out.append((path, _normalize_lines(path.read_text(encoding="utf-8"))))
        except (OSError, UnicodeDecodeError):
            continue
    return out


def _c2_identity_deploy_action(target_res: Path) -> dict[str, Any] | None:
    """F6 extension 4: the identity page deploys create-if-missing (the
    scaffold rides the pref_ledger gate at apply time). An EXISTING page is
    never touched — a corrupt page is the operator's to fix, not the
    migration's to overwrite."""
    page = target_res / IDENTITY_PAGE_RELPATH
    if page.is_file():
        return None
    content = build_identity_scaffold()
    return {
        "path": IDENTITY_PAGE_RELPATH,
        "action": "identity-deploy",
        "source_sha256": _sha256_bytes(content.encode("utf-8")),
        "content": content,
    }


def _c2_prefix_assign_actions(
    target_res: Path, identity_code: str | None, identity_note: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F6 extension 1: prefix-assignment plans (per file). The ratified gate:
    prefix-assignment is a CODE-path operation — without a configured,
    derivation-verified identity page it REFUSES (skip + explicit reason,
    zero prefix mutations). The stamped-bare rows stay untouched."""
    found: list[tuple[str, list[tuple[int, str, str, str]]]] = []
    for relpath in KIND_TO_FILE.values():
        for path, text in _c2_read_book_texts(target_res, relpath):
            rows = _c2_stamped_bare_rows(text)
            if rows:
                found.append((path.relative_to(target_res).as_posix(), rows))
    if not found:
        return [], []
    if identity_code is None:
        return [], [
            {
                "path": rel,
                "action": "prefix-assign",
                "note": (
                    "IDENTITY_UNRESOLVED — prefix assignment refused "
                    f"({identity_note}); the stamped-bare rows stay untouched"
                ),
            }
            for rel, _rows in found
        ]
    actions: list[dict[str, Any]] = []
    for rel, rows in found:
        path = target_res / rel
        actions.append({
            "path": rel,
            "action": "prefix-assign",
            "source_sha256": _sha256_bytes(path.read_bytes()),
            "rows": [
                {"line": lineno, "from": frm, "to": to}
                for lineno, frm, to, _code in rows
            ],
        })
    return actions, []


def _c2_provenance_actions(target_res: Path) -> list[dict[str, Any]]:
    """F6 extension 2 (F4c): provenance-backfill plans — the book-level
    «unknown authorship» comment (once per book, rides the LIVE file) + the
    R3 header-upgrade (live+archives, 6→9 cells). The range keys on the
    UNATTRIBUTED serials; the staleness hash binds every file the action can
    rewrite."""
    actions: list[dict[str, Any]] = []
    for kind, relpath in KIND_TO_FILE.items():
        live_path = target_res / relpath
        if not live_path.is_file():
            continue
        try:
            live_text = _normalize_lines(live_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if PROVENANCE_MARKER in live_text:
            continue  # once per book — idempotent
        pairs = _c2_read_book_texts(target_res, relpath)
        if not pairs:
            continue
        unattributed = _c2_unattributed_serials([text for _p, text in pairs])
        if not unattributed:
            continue  # nothing unattributed to mark (no IDs yet, or all attributed)
        prefix = KIND_TO_PREFIX[kind]
        rng = f"{prefix}-{min(unattributed):04d}..{prefix}-{max(unattributed):04d}"
        hu_files: list[str] = []
        for path, text in pairs:
            header_lines, _rows, _trail = _parse_experience_table(text)
            _nh, would_upgrade = _upgrade_c2_header_lines(header_lines)
            if would_upgrade:
                hu_files.append(path.relative_to(target_res).as_posix())
        digest_parts = [
            f"{path.relative_to(target_res).as_posix()}="
            f"{_sha256_bytes(text.encode('utf-8'))}"
            for path, text in pairs
        ]
        actions.append({
            "path": relpath,
            "action": "provenance-backfill",
            "source_sha256": _sha256_bytes("\n".join(digest_parts).encode("utf-8")),
            "range": rng,
            "header_upgrade": {"files": sorted(hu_files), "from": 6, "to": 9},
            "recorded_at": utc_now_iso(),
        })
    return actions


def _agents_section_content() -> str:
    """The F6 extension 3 marker section — union/append ONLY: the merge never
    replaces individual rules, policies, or the active identity. Content is
    mechanism documentation — NO identity literal, NO local code (the page
    stays local; the section only points at it)."""
    return (
        AGENTS_SECTION_MARKER + "\n"
        "## Instance Identity (C2)\n"
        "\n"
        "Experience records in this workspace may carry compact instance codes\n"
        "(F1: `<CODE>-<TYPE>-<SERIAL>` — the code prepends the B1 serial without\n"
        "renumbering). The code-to-identity mapping is LOCAL ONLY:\n"
        "`personalization/identity.md` (gitignored — the page never leaves this\n"
        "workspace; registry != identity != permissions). Authorship stamps\n"
        "(`created_by` = code:role) travel with the record data; bare records\n"
        "keep their B1 serials untouched (no retroactive authorship).\n"
        + "<!-- /attic-instance-identity:v1 -->\n"
    )


def _c2_agents_merge_action(target_res: Path) -> dict[str, Any] | None:
    """F6 extension 3: the AGENTS.md section-merge action — planned ONLY when
    AGENTS.md exists and lacks the marker section. Absent AGENTS.md: no
    action (creating it is init's job, never the migration's)."""
    agents = target_res / "AGENTS.md"
    if not agents.is_file():
        return None
    try:
        text = agents.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if AGENTS_SECTION_MARKER in text:
        return None  # union idempotence — the section exists exactly once
    return {
        "path": "AGENTS.md",
        "action": "agents-section-merge",
        "source_sha256": _sha256_bytes(agents.read_bytes()),
        "content": _agents_section_content(),
    }


def _migration_build_content_actions(
    target_res: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(actions, skipped) for the C2 content-level extensions — deterministic
    order: identity-deploy, prefix-assign (per file), provenance-backfill
    (per book), agents-section-merge."""
    actions: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    deploy = _c2_identity_deploy_action(target_res)
    if deploy is not None:
        actions.append(deploy)
    try:
        identity_code, identity_reason = resolve_identity(target_res)
        identity_note = identity_reason or "identity verified"
    except IdentityUnresolved as exc:
        identity_code, identity_note = None, f"corrupt identity page: {exc}"
    prefix_actions, prefix_skipped = _c2_prefix_assign_actions(
        target_res, identity_code, identity_note
    )
    actions.extend(prefix_actions)
    skipped.extend(prefix_skipped)
    actions.extend(_c2_provenance_actions(target_res))
    merge = _c2_agents_merge_action(target_res)
    if merge is not None:
        actions.append(merge)
    return actions, skipped


def migrate_plan(
    target: Path,
    source_repo: Path,
    *,
    accept_old_install: bool = False,
) -> dict[str, object]:
    """Structural drift inventory + actions + plan hash (v1.3 U2 F1/F2/F4).

    Read-only. Every create action binds the source template hash;
    ``migrate-apply`` re-verifies the plan hash (tune ``confirm_sha256``
    pattern) and recomputes the drift against the CURRENT state before any
    write. F2 authorization: a missing component is recreated ONLY when the
    operator accepts the old install (``--accept-old-install``) or an intent
    file exists (batch authorization; per-component ``intentionally-absent``
    declarations skip + note). Without either, the plan REFUSES naming BOTH
    interpretations per component — migration never auto-creates (R9: an
    intent declaration is inert data; it never reactivates a gate).
    """
    target_res = Path(target).resolve()
    if not (target_res / ATTIC_DIR).is_dir():
        return {"status": "ERROR", "reason": f"target is not an attic workspace: {target_res}"}
    try:
        pkg = _resolve_source_package(Path(source_repo))
        versioning_refusal = _package_versioning_refusal(pkg)
        if versioning_refusal is not None:
            return versioning_refusal
        _verify_source_composition(pkg)
        missing = [rel for rel in STRUCTURAL_COMPONENTS if not (target_res / rel).is_file()]
        declared, intent_issues = _migration_declared_intents(target_res)
        gi_existed, gi_text, gi_missing = _migration_gitignore_state(target_res)
    except SourceIdentityError as exc:
        return {"status": "REFUSED_SOURCE", "reason": str(exc)}
    except SourceCompositionError as exc:
        return {"status": "REFUSED_SOURCE_COMPOSITION", "reason": str(exc)}
    except (ValueError, OSError) as exc:
        return {"status": "ERROR", "reason": str(exc)}

    undecided = [rel for rel in missing if rel not in declared]
    intent_present = (target_res / MIGRATION_INTENT_RELPATH).is_file()
    if undecided and not accept_old_install and not intent_present:
        return {
            "status": "REFUSED_UNDECLARED",
            "reason": (
                f"{len(undecided)} structural component(s) missing with no migration "
                "intent: each must be EITHER declared intentionally-absent in "
                f"{MIGRATION_INTENT_RELPATH} OR explicitly accepted with "
                "--accept-old-install — migration never auto-creates undeclared components"
            ),
            "undecided": [
                {
                    "path": rel,
                    "interpretations": [
                        f"declare intentionally absent: {MIGRATION_INTENT_RELPATH} -> "
                        f'components["{rel}"] = "intentionally-absent"',
                        "re-run with --accept-old-install to recreate it from the source templates",
                    ],
                }
                for rel in undecided
            ],
            "drift": {
                "missing_components": missing,
                "gitignore_missing_lines": gi_missing,
            },
            "intent_issues": intent_issues,
        }

    actions, skipped, template_missing = _migration_build_actions(
        pkg, missing, declared, gi_missing
    )
    # C2/H2 F6: the content-level extensions ride the SAME plan machinery
    # (plan-hash binding, staleness keys, manifest, rollback) — structural
    # actions first, then the deterministic content order.
    content_actions, content_skipped = _migration_build_content_actions(target_res)
    actions = actions + content_actions
    skipped = skipped + content_skipped
    plan: dict[str, Any] = {
        "status": "PLANNED" if actions else "UP_TO_DATE",
        "schema_version": 1,
        "target": target_res.as_posix(),
        "source_resolved": str(pkg),
        "created_at": utc_now_iso(),
        "drift": {
            "missing_components": missing,
            "gitignore_missing_lines": gi_missing,
        },
        "actions": actions,
        "skipped": skipped,
        "template_missing": template_missing,
        "decision": {
            "accept_old_install": bool(accept_old_install),
            "intent_present": intent_present,
            "intent_declared": sorted(declared),
        },
        "intent_issues": intent_issues,
        "gitignore": {
            "existed": gi_existed,
            "missing_lines": gi_missing,
            "diff_preview": _migration_gitignore_diff(gi_text, gi_missing),
        },
    }
    plan["plan_hash"] = _migration_plan_hash(plan)
    return plan


def migrate_apply(
    target: Path,
    source_repo: Path,
    plan_path: Path,
    *,
    confirm: bool = False,
    write_log: dict[str, object] | None = None,
) -> dict[str, object]:
    """Apply a hash-bound migration plan (v1.3 U2 F1 lifecycle).

    Pre-lock verification chain (every refusal = ZERO mutations): plan file
    readable -> plan hash matches (tampered plan -> REFUSED_PLAN_HASH) ->
    source resolves + composition floor -> drift recomputed against the
    CURRENT state: no actions left -> UP_TO_DATE (idempotent re-run after a
    completed migration); actions differ from the plan -> REFUSED_STALE_PLAN
    (re-plan, never a silent re-plan). Mutations happen only inside
    ``_migrate_apply_locked`` under the workspace lock, with the manifest
    state machine IN_PROGRESS -> APPLIED / ROLLED_BACK.

    The Write-Policy gate is enforced INSIDE the library (s4 enforcement,
    Assignment 4): a bare call under ``Write Policy: deny`` fails closed
    (REFUSED_WRITE_POLICY, zero mutations) — the former "bare migrate_apply is
    ungated" backward-compat note is retired. ``write_log`` (v1.2 §B / s2,
    optional keyword) stays a pre-computed fragment override; when omitted the
    library derives it from its own gate decision (empty when the policy is
    inactive).

    Chain confirm inheritance (adjudication #3 / Assignment 4, packet
    ``h-bc9f1d9e7039``): the outer explicit consent (``confirm=True`` / CLI
    ``--confirm-write``) COVERS the constituent writes of the migration —
    including the identity-deploy action, which rides ``pref_ledger.set_page``
    under the same ``confirm``. Env-only authorization does NOT open the
    personalization book (flag-only stays): an env-authorized migration whose
    plan carries identity-deploy refuses inside the locked write phase and
    rolls back atomically (ROLLED_BACK, reason-bearing) — the honest
    fail-closed posture of the flag-only book scope (pinned by
    ``test_env_only_outer_auth_does_not_open_identity_deploy``).
    """
    target_res = Path(target).resolve()
    # s4 (library enforcement, Assignment 4): the Write-Policy gate is enforced
    # HERE, fail-closed — a bare call refuses under deny before any verification
    # or mutation (the CLI keeps its own gate-before-lock and passes confirm
    # through; a pre-computed write_log stays an idempotent override).
    auth = authorize_write(target_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    if write_log is None:
        write_log = write_log_fragment(auth)
    if not (target_res / ATTIC_DIR).is_dir():
        return {"status": "ERROR", "reason": f"target is not an attic workspace: {target_res}"}
    p_path = Path(plan_path)
    try:
        plan = json.loads(p_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"plan file unreadable: {p_path}: {exc}"}
    if not isinstance(plan, dict) or not isinstance(plan.get("plan_hash"), str):
        return {
            "status": "REFUSED_PLAN_HASH",
            "reason": "plan file carries no plan_hash — re-run migrate-plan",
        }
    recorded_hash = str(plan.pop("plan_hash"))
    if recorded_hash != _migration_plan_hash(plan):
        return {
            "status": "REFUSED_PLAN_HASH",
            "reason": (
                "plan hash mismatch — the plan file changed after migrate-plan; "
                "re-run migrate-plan (zero mutations)"
            ),
        }
    try:
        pkg = _resolve_source_package(Path(source_repo))
        versioning_refusal = _package_versioning_refusal(pkg)
        if versioning_refusal is not None:
            return versioning_refusal
        _verify_source_composition(pkg)
        missing = [rel for rel in STRUCTURAL_COMPONENTS if not (target_res / rel).is_file()]
        declared, _ = _migration_declared_intents(target_res)
        _existed, _text, gi_missing = _migration_gitignore_state(target_res)
        fresh_actions, fresh_skipped, _ = _migration_build_actions(
            pkg, missing, declared, gi_missing
        )
        # C2/H2 F6: the staleness identity covers the content extensions too
        # (content drift between plan and apply -> REFUSED_STALE_PLAN).
        content_actions, content_skipped = _migration_build_content_actions(target_res)
        fresh_actions = fresh_actions + content_actions
        fresh_skipped = fresh_skipped + content_skipped
    except SourceIdentityError as exc:
        return {"status": "REFUSED_SOURCE", "reason": str(exc)}
    except SourceCompositionError as exc:
        return {"status": "REFUSED_SOURCE_COMPOSITION", "reason": str(exc)}
    except (ValueError, OSError) as exc:
        return {"status": "ERROR", "reason": str(exc)}

    if not fresh_actions:
        return {
            "status": "UP_TO_DATE",
            "reason": "no migration drift against the current state (already migrated?)",
            "manifest_path": None,
        }
    plan_actions = plan.get("actions")
    if not isinstance(plan_actions, list) or (
        _migration_actions_key(plan_actions) != _migration_actions_key(fresh_actions)
    ):
        return {
            "status": "REFUSED_STALE_PLAN",
            "reason": "workspace drifted since the plan was created — re-run migrate-plan (zero mutations)",
            "planned_actions": _migration_actions_key(plan_actions if isinstance(plan_actions, list) else []),
            "current_actions": _migration_actions_key(fresh_actions),
        }
    plan["plan_hash"] = recorded_hash  # restored for the manifest record
    return _migrate_apply_locked(
        target_res,
        pkg,
        plan,
        fresh_skipped,
        plan_path_res=p_path.resolve(),
        write_log=write_log,
        confirm=confirm,
    )


def _rollback_migration(
    target_res: Path, stamp_dir: Path, entries: list[dict[str, Any]]
) -> None:
    """Best-effort inverse of the applied migration entries (F1 rollback)."""
    for entry in reversed(entries):
        rel = str(entry.get("path", ""))
        dest = target_res / rel
        try:
            if entry.get("action") == "append":
                if entry.get("existed"):
                    snap_name = entry.get("snapshot_file")
                    snap_file = stamp_dir / str(snap_name) if snap_name else None
                    if snap_file is not None and snap_file.is_file():
                        _atomic_write_bytes(dest, snap_file.read_bytes())
                elif dest.exists():
                    dest.unlink()
            elif entry.get("action") == "create":
                if dest.exists():
                    dest.unlink()
            elif entry.get("action") in _C2_CONTENT_REWRITE_ACTIONS:
                # C2 content rewrites: restore EVERY snapshotted file (the
                # entries are persisted before the writes — crash legibility).
                for snap in entry.get("snapshots", []):
                    snap_rel = str(snap.get("path", ""))
                    snap_file = stamp_dir / str(snap.get("file", ""))
                    if snap_rel and snap_file.is_file():
                        _atomic_write_bytes(target_res / snap_rel, snap_file.read_bytes())
            elif entry.get("action") == "identity-deploy":
                if not entry.get("existed") and dest.exists():
                    dest.unlink()
        except OSError:
            continue  # the honest error is reported regardless of rollback depth


@workspace_lock
def _migrate_apply_locked(
    target_res: Path,
    pkg: Path,
    plan: dict[str, Any],
    skipped: list[dict[str, Any]],
    *,
    plan_path_res: Path,
    write_log: dict[str, object] | None,
    confirm: bool,
) -> dict[str, object]:
    """Write phase under the workspace lock: manifest IN_PROGRESS -> writes ->
    APPLIED; any failure rolls the applied entries back and marks ROLLED_BACK.
    A crash therefore leaves an IN_PROGRESS manifest that stays legible and
    refuses re-apply (recovery rides ``migrate-restore``)."""
    snap_root = target_res / ATTIC_DIR / "reports" / "update-snapshots"
    # Crash legibility: an IN_PROGRESS manifest refuses re-apply honestly.
    if snap_root.is_dir():
        for manifest_file in sorted(snap_root.glob("migration-*/manifest.json")):
            try:
                prior = json.loads(manifest_file.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue  # unreadable manifests surface via restore/inspect, not a blocker
            if isinstance(prior, dict) and prior.get("state") == "IN_PROGRESS":
                rel = manifest_file.relative_to(target_res).as_posix()
                return {
                    "status": "REFUSED_EXISTS",
                    "reason": (
                        "a migration manifest is IN_PROGRESS (a crashed run left it "
                        f"legible) — inspect/restore it first: update_attic migrate-restore "
                        f"--manifest {rel} --target <workspace> (zero mutations)"
                    ),
                    "manifest_path": rel,
                    "manifest_state": "IN_PROGRESS",
                }

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stamp_rel = f"{ATTIC_DIR}/reports/update-snapshots/migration-{stamp}"
    seq = 2
    while (target_res / stamp_rel).exists():
        stamp_rel = f"{ATTIC_DIR}/reports/update-snapshots/migration-{stamp}-{seq}"
        seq += 1
    stamp_dir = target_res / stamp_rel
    stamp_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = stamp_dir / "manifest.json"
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "migration",
        "state": "IN_PROGRESS",
        "created_at": utc_now_iso(),
        "target": target_res.as_posix(),
        "source_resolved": str(pkg),
        "plan_path": plan_path_res.as_posix(),
        "plan_hash": plan.get("plan_hash"),
        "decision": plan.get("decision", {}),
        "skipped": skipped,
        "entries": [],
        # v1.2 §B (s2): Write-Policy authorization log (empty when the gate
        # is inactive or no authorization was exercised via the CLI surface).
        **(write_log or {}),
    }
    atomic_write_text(
        manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    )

    entries: list[dict[str, Any]] = []
    created_files: list[str] = []
    gitignore_appended: list[str] = []

    def _persist_manifest() -> None:
        # Crash legibility: the IN_PROGRESS manifest carries the entries
        # applied SO FAR after every step, so a crashed run is exactly
        # re-readable (and restorable) from the manifest alone.
        manifest["entries"] = entries
        atomic_write_text(
            manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
        )

    try:
        for action in plan.get("actions", []):
            kind = str(action.get("action"))
            if kind == "create":
                rel = str(action["path"])
                dest = target_res / rel
                if dest.is_file():
                    continue  # materialized since the staleness check — idempotent skip
                src = pkg / str(action.get("template", f"templates/{rel}"))
                src_bytes = src.read_bytes()
                if _sha256_bytes(src_bytes) != str(action.get("source_sha256")):
                    raise ValueError(f"source template changed since the plan: {rel}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_bytes(dest, src_bytes)
                entries.append({"path": rel, "action": "create", "existed": False})
                created_files.append(rel)
                _persist_manifest()
            elif kind == "append":
                rel = str(action["path"])
                gi_path = target_res / rel
                existed = gi_path.is_file()
                original = gi_path.read_bytes() if existed else None
                text = gi_path.read_text(encoding="utf-8") if existed else ""
                # Re-derive the missing lines INSIDE the lock: append-only and
                # idempotent even if the file changed after the staleness check.
                present = {ln.strip() for ln in text.replace("\r\n", "\n").split("\n")}
                lines_to_add = [ln for ln in MIGRATION_GITIGNORE_LINES if ln not in present]
                snap_name: str | None = None
                if existed:
                    snap_name = "gitignore.orig"
                    if original is not None:
                        _atomic_write_bytes(stamp_dir / snap_name, original)
                if lines_to_add:
                    new_text = text
                    if new_text and not new_text.endswith("\n"):
                        new_text += "\n"
                    new_text += "\n".join(lines_to_add) + "\n"
                    atomic_write_text(gi_path, new_text)
                    gitignore_appended = lines_to_add
                entries.append({
                    "path": rel,
                    "action": "append",
                    "existed": existed,
                    "snapshot_file": snap_name,
                    "appended_lines": lines_to_add,
                })
                _persist_manifest()
            elif kind == "identity-deploy":
                # C2 F6 extension 4: create-if-missing through the pref_ledger
                # GATE (privacy door + budget + atomic write). An existing page
                # is NEVER overwritten. The workspace lock is reentrant within
                # the process — the gate rides the SAME lock.
                rel = str(action["path"])
                dest = target_res / rel
                if dest.is_file():
                    continue  # materialized since the plan — idempotent skip
                content = str(action.get("content", ""))
                if _sha256_bytes(content.encode("utf-8")) != str(action.get("source_sha256")):
                    raise ValueError(f"identity scaffold changed since the plan: {rel}")
                # Chain confirm inheritance (adjudication #3, h-bc9f1d9e7039):
                # the outer explicit consent flows into the pref_ledger gate —
                # env-only outer authorization does NOT open the flag-only
                # personalization book (the migration rolls back honestly).
                gate = _pref_set_page(
                    target_res, page=Path(rel).stem, content=content, confirm=confirm
                )
                if gate.get("status") != "OK":
                    raise ValueError(
                        "identity page deployment refused by the pref_ledger gate: "
                        f"{gate.get('status')}"
                    )
                entries.append({"path": rel, "action": "identity-deploy", "existed": False})
                _persist_manifest()
            elif kind == "prefix-assign":
                # C2 F6 extension 1: re-derive INSIDE the lock (the gitignore
                # idiom); byte surgery on the ID cell only — the rest of every
                # row stays verbatim (P5). Bare records are never touched.
                rel = str(action["path"])
                fpath = target_res / rel
                if not fpath.is_file():
                    continue  # gone since the plan — honest skip
                try:
                    text = _normalize_lines(fpath.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError):
                    continue
                rows = _c2_stamped_bare_rows(text)
                new_lines = text.split("\n")
                changed = False
                for lineno, _frm, _to, code in rows:
                    idx = lineno - 1
                    if not (0 <= idx < len(new_lines)):
                        continue
                    spliced = _c2_prepend_to_row(new_lines[idx], code)
                    if spliced is not None and spliced != new_lines[idx]:
                        new_lines[idx] = spliced
                        changed = True
                if not changed:
                    continue  # already prefixed — idempotent no-op
                original = fpath.read_bytes()
                snap_name = f"prefix-assign-{len(entries)}.orig"
                _atomic_write_bytes(stamp_dir / snap_name, original)
                entries.append({
                    "path": rel,
                    "action": "prefix-assign",
                    "existed": True,
                    "snapshots": [{"path": rel, "file": snap_name}],
                    "prefixed": [to for _ln, _frm, to, _c in rows],
                })
                _persist_manifest()
                atomic_write_text(fpath, "\n".join(new_lines))
            elif kind == "provenance-backfill":
                # C2 F6 extension 2 (F4c): re-derive INSIDE the lock — marker
                # check + the unattributed range from the CURRENT state (rows
                # prefixed earlier in this same run are composites now). The
                # entry is persisted BEFORE the writes (crash legibility: the
                # IN_PROGRESS manifest lists every entry whose snapshots exist).
                rel = str(action["path"])
                live_path = target_res / rel
                if not live_path.is_file():
                    continue
                try:
                    live_text = _normalize_lines(live_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError):
                    continue
                if PROVENANCE_MARKER in live_text:
                    continue  # marked since the plan — idempotent skip
                prefix = _C2_PREFIX_BY_REL.get(rel)
                if prefix is None:
                    raise ValueError(f"provenance-backfill on an unknown book: {rel}")
                pairs = _c2_read_book_texts(target_res, rel)
                unattributed = _c2_unattributed_serials([text for _p, text in pairs])
                if not unattributed:
                    continue  # nothing unattributed anymore — honest no-op
                rng = f"{prefix}-{min(unattributed):04d}..{prefix}-{max(unattributed):04d}"
                recorded = str(action.get("recorded_at") or utc_now_iso())
                comment = (
                    f"<!-- {PROVENANCE_MARKER} pre-C2 records {rng} in this book "
                    f"have unknown authorship (provenance unknown); "
                    f"recorded {recorded} -->"
                )
                lines = live_text.split("\n")
                insert_at = 0
                for idx, ln in enumerate(lines):
                    if ln.startswith("# "):
                        insert_at = idx + 1
                        break
                lines.insert(insert_at, comment)
                header_lines, data_rows, trailing = _parse_experience_table("\n".join(lines))
                new_header, _upg = _upgrade_c2_header_lines(header_lines)
                writes: list[tuple[Path, str]] = [
                    (live_path, _rebuild_text(new_header, data_rows, trailing))
                ]
                snapshots: list[dict[str, str]] = []
                live_snap = f"provenance-{len(entries)}-live.orig"
                _atomic_write_bytes(stamp_dir / live_snap, live_path.read_bytes())
                snapshots.append({"path": rel, "file": live_snap})
                for path, text in pairs:
                    if path == live_path:
                        continue
                    arch_header, arch_rows, arch_trail = _parse_experience_table(text)
                    arch_new_header, would_upgrade = _upgrade_c2_header_lines(arch_header)
                    if not would_upgrade:
                        continue
                    arch_snap = f"provenance-{len(entries)}-{path.stem}.orig"
                    _atomic_write_bytes(stamp_dir / arch_snap, path.read_bytes())
                    snapshots.append({
                        "path": path.relative_to(target_res).as_posix(),
                        "file": arch_snap,
                    })
                    writes.append((path, _rebuild_text(arch_new_header, arch_rows, arch_trail)))
                entries.append({
                    "path": rel,
                    "action": "provenance-backfill",
                    "existed": True,
                    "snapshots": snapshots,
                    "range": rng,
                    "recorded_at": recorded,
                })
                _persist_manifest()
                for path, new_text in writes:
                    atomic_write_text(path, new_text)
            elif kind == "agents-section-merge":
                # C2 F6 extension 3: union/append of the marker section — the
                # merge NEVER replaces individual rules/policies/local content
                # (append-only + marker idempotence = the declared-intents
                # protection, exercised structurally).
                rel = str(action["path"])
                agents = target_res / rel
                if not agents.is_file():
                    continue  # gone since the plan — honest skip
                text = agents.read_text(encoding="utf-8")
                if AGENTS_SECTION_MARKER in text:
                    continue  # union idempotence — never duplicate the section
                content = str(action.get("content", ""))
                snap_name = f"agents-section-merge-{len(entries)}.orig"
                _atomic_write_bytes(stamp_dir / snap_name, agents.read_bytes())
                base = text if text.endswith("\n") else text + "\n"
                entries.append({
                    "path": rel,
                    "action": "agents-section-merge",
                    "existed": True,
                    "snapshots": [{"path": rel, "file": snap_name}],
                })
                _persist_manifest()
                atomic_write_text(agents, base + "\n" + content)
            else:
                raise ValueError(f"unknown migration action: {kind!r}")
        manifest["state"] = "APPLIED"
        manifest["updated_at"] = utc_now_iso()
        manifest["created_files"] = created_files
        manifest["gitignore_appended"] = gitignore_appended
        _persist_manifest()
    except Exception as exc:  # noqa: BLE001 — intentional atomic batch rollback
        _rollback_migration(target_res, stamp_dir, entries)
        manifest["state"] = "ROLLED_BACK"
        manifest["updated_at"] = utc_now_iso()
        manifest["error"] = str(exc)
        try:
            atomic_write_text(
                manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
            )
        except OSError:
            pass
        return {
            "status": "ROLLED_BACK",
            "error": str(exc),
            "manifest_path": manifest_path.relative_to(target_res).as_posix(),
        }

    if (target_res / ATTIC_DIR).is_dir():
        build_index(target_res, write=True)

    return {
        "status": "MIGRATED",
        "manifest_path": manifest_path.relative_to(target_res).as_posix(),
        "created_files": created_files,
        "gitignore_appended": gitignore_appended,
        "decision": manifest.get("decision", {}),
        "skipped": skipped,
        "source_resolved": str(pkg),
    }


def migrate_restore(target: Path, manifest_path: Path, *, confirm: bool = False) -> dict[str, object]:
    """Roll back a migration via its manifest (v1.3 U2 F1: marks ROLLED_BACK).

    Confinement mirrors the update-restore discipline: the manifest must sit
    at ``.attic/reports/update-snapshots/migration-<stamp>/manifest.json``
    inside the target workspace. Restoring an IN_PROGRESS (crashed) manifest
    is the sanctioned recovery path; an already ROLLED_BACK manifest is an
    honest no-op.
    """
    target_res = Path(target).resolve()
    # s4 family, A16 expansion (wave 6): the Write-Policy gate is enforced
    # HERE, fail-closed — the bare refusal precedes the confinement check and
    # the manifest read (the CLI keeps its own gate and passes confirm
    # through; the sanctioned recovery path rides confirm/env).
    auth = authorize_write(target_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])

    # W6: resolve relative manifest_path against target_res (mirrors restore_update)
    m_path_raw = Path(manifest_path)
    if not m_path_raw.is_absolute():
        m_path_raw = target_res / m_path_raw
    m_path = m_path_raw.resolve()
    snap_root = target_res / ATTIC_DIR / "reports" / "update-snapshots"
    try:
        rel_manifest = m_path.relative_to(snap_root)
    except ValueError:
        return {
            "status": "REFUSED_PATH",
            "reason": f"manifest must be confined under {snap_root.as_posix()}",
        }
    parts = rel_manifest.parts
    if len(parts) != 2 or parts[1] != "manifest.json" or not parts[0].startswith("migration-"):
        return {
            "status": "REFUSED_PATH",
            "reason": (
                "manifest must be .attic/reports/update-snapshots/"
                "migration-<stamp>/manifest.json"
            ),
        }
    if not m_path.is_file():
        return {"status": "ERROR", "reason": f"manifest file not found: {m_path}"}
    try:
        manifest = json.loads(m_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"invalid manifest JSON: {exc}"}
    if not isinstance(manifest, dict) or not isinstance(manifest.get("entries"), list):
        return {"status": "ERROR", "reason": "malformed migration manifest"}
    manifest_rel = m_path.relative_to(target_res).as_posix()
    if manifest.get("state") == "ROLLED_BACK":
        return {
            "status": "UP_TO_DATE",
            "reason": "manifest already ROLLED_BACK — nothing to restore",
            "manifest_path": manifest_rel,
        }
    return _migrate_restore_locked(target_res, m_path, manifest, manifest_rel)


@workspace_lock
def _migrate_restore_locked(
    target_res: Path, m_path: Path, manifest: dict[str, Any], manifest_rel: str
) -> dict[str, object]:
    """Restore phase under the workspace lock (entries inverted, ROLLED_BACK)."""
    stamp_dir = m_path.parent
    restored: list[str] = []
    removed: list[str] = []
    for entry in manifest["entries"]:
        if not isinstance(entry, dict):
            return {"status": "ERROR", "reason": "malformed manifest entry"}
        rel = str(entry.get("path", ""))
        try:
            norm = normalize_relpath(rel, target_res)
        except ValueError as exc:
            return {"status": "REFUSED_PATH", "reason": f"path traversal in manifest: {exc}"}
        dest = target_res / norm
        kind = str(entry.get("action", ""))
        if kind == "append":
            if entry.get("existed"):
                snap_name = str(entry.get("snapshot_file") or "")
                snap_file = (stamp_dir / snap_name).resolve()
                try:
                    snap_file.relative_to(stamp_dir.resolve())
                except ValueError:
                    return {"status": "REFUSED_PATH", "reason": "snapshot traversal rejected"}
                if not snap_file.is_file():
                    return {"status": "ERROR", "reason": f"snapshot file missing: {snap_name}"}
                _atomic_write_bytes(dest, snap_file.read_bytes())
                restored.append(norm)
            elif dest.exists():
                dest.unlink()
                removed.append(norm)
        elif kind == "create":
            if dest.exists():
                dest.unlink()
            removed.append(norm)
        elif kind == "identity-deploy":
            # C2 F6 extension 4 inverse: the deployed scaffold is removed
            # (it never existed before the migration).
            if not entry.get("existed") and dest.exists():
                dest.unlink()
                removed.append(norm)
        elif kind in _C2_CONTENT_REWRITE_ACTIONS:
            # C2 content rewrites: restore every snapshotted file (each path
            # confinement-validated like the entry itself).
            for snap in entry.get("snapshots", []):
                snap_rel = str(snap.get("path", ""))
                snap_name = str(snap.get("file", ""))
                try:
                    snap_norm = normalize_relpath(snap_rel, target_res)
                except ValueError as exc:
                    return {
                        "status": "REFUSED_PATH",
                        "reason": f"path traversal in manifest: {exc}",
                    }
                snap_file = (stamp_dir / snap_name).resolve()
                try:
                    snap_file.relative_to(stamp_dir.resolve())
                except ValueError:
                    return {"status": "REFUSED_PATH", "reason": "snapshot traversal rejected"}
                if not snap_file.is_file():
                    return {"status": "ERROR", "reason": f"snapshot file missing: {snap_name}"}
                _atomic_write_bytes(target_res / snap_norm, snap_file.read_bytes())
                restored.append(snap_norm)
        else:
            return {"status": "ERROR", "reason": f"unknown manifest entry action: {kind!r}"}

    manifest["state"] = "ROLLED_BACK"
    manifest["updated_at"] = utc_now_iso()
    manifest["restored_files"] = restored
    manifest["removed_files"] = removed
    atomic_write_text(m_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    if (target_res / ATTIC_DIR).is_dir():
        build_index(target_res, write=True)

    return {
        "status": "RESTORED",
        "restored_files": restored,
        "removed_files": removed,
        "manifest_path": manifest_rel,
        "manifest_state": "ROLLED_BACK",
    }


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[UPDATE-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="update_attic",
        description="Safe framework updater for .attic/scripts/ and .attic/skills/.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name, help_text in (
        ("check", "Check for managed framework updates"),
        ("apply", "Apply managed framework updates with snapshot and journal"),
    ):
        p = sub.add_parser(cmd_name, help=help_text)
        p.add_argument("--source", required=True, help="Source meta-pc-corp repository directory")
        p.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
        p.add_argument("--json", action="store_true", help="Emit JSON output")
        if cmd_name == "check":
            p.add_argument(
                "--probe-model",
                default=None,
                help="A32 P0-3: declared live model identifier for the compatibility preflight (used with --probe-endpoint)",
            )
            p.add_argument(
                "--probe-endpoint",
                default=None,
                help="A32 P0-3: declared provider endpoint the live client presents for the compatibility preflight",
            )
        if cmd_name == "apply":
            p.add_argument(
                "--confirm-write",
                action="store_true",
                help="Per-call Write-Policy authorization (v1.2 §B): explicit "
                "consent for this apply under `Write Policy: deny`; logged in "
                "the result and the update journal.",
            )
            p.add_argument(
                "--check-report",
                default=None,
                help="Path to a JSON `check` report (v1.3 U1): apply re-verifies "
                "its source fingerprint and expected_before hashes before any "
                "write and refuses with REFUSED_STALE_CHECK (zero mutations) on "
                "any drift. Without it, apply executes its own plan and reports "
                "re_planned=true (the meta-project RE-PLANNED pattern).",
            )
            p.add_argument(
                "--register-trust",
                action="store_true",
                help="A32 P0-2: operator consent to register this attic in the "
                "user trust registry during apply (the plugin noops for "
                "untrusted roots until registered)",
            )
            p.add_argument(
                "--migrate-adapters",
                action="store_true",
                help="A37 W1: operator consent to the managed duplicate-adapter "
                "migration during apply — quarantines per-attic client copies under "
                ".attic/runtime/deprecated-adapters when a managed v2 global adapter "
                "is canonical (never deletes; foreign copies and ambiguous topologies "
                "fail closed)",
            )

    p_rest = sub.add_parser("restore", help="Restore managed framework files from an update journal")
    p_rest.add_argument("--journal", required=True, help="Path to .attic/reports/update-<stamp>.json")
    p_rest.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
    p_rest.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this rollback under `Write Policy: deny`; logged in the result.",
    )
    p_rest.add_argument("--json", action="store_true", help="Emit JSON output")

    # v1.3 U2 (packet h-fe9300062ed3): structural migration family — a SEPARATE
    # manifest surface; the code journal + restore above stay code-only.
    p_mplan = sub.add_parser(
        "migrate-plan",
        help="Plan the structural update-drift migration (read-only)",
    )
    p_mplan.add_argument("--source", required=True, help="Source meta-pc-corp product package directory")
    p_mplan.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
    p_mplan.add_argument(
        "--accept-old-install",
        action="store_true",
        help="Authorize recreating missing structural components from the source "
        "templates (the decision is recorded in the migration manifest)",
    )
    p_mplan.add_argument(
        "--out",
        default=None,
        help="Write the plan JSON to this path (input for migrate-apply --plan)",
    )
    p_mplan.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mapply = sub.add_parser(
        "migrate-apply",
        help="Apply a hash-bound migration plan (manifest + snapshots; rollback on failure)",
    )
    p_mapply.add_argument("--source", required=True, help="Source meta-pc-corp product package directory")
    p_mapply.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
    p_mapply.add_argument(
        "--plan",
        required=True,
        help="Path to a migrate-plan JSON file (plan-hash bound)",
    )
    p_mapply.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B) for this apply; logged "
        "in the result and the migration manifest.",
    )
    p_mapply.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mrest = sub.add_parser(
        "migrate-restore",
        help="Roll back a migration via its manifest (marks ROLLED_BACK)",
    )
    p_mrest.add_argument(
        "--manifest",
        required=True,
        help="Path to .attic/reports/update-snapshots/migration-<stamp>/manifest.json",
    )
    p_mrest.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
    p_mrest.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this migration rollback under `Write Policy: deny`; logged in the result.",
    )
    p_mrest.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    target = Path(args.target).resolve() if args.target else (find_attic_root() or Path.cwd().resolve())
    if not target.is_dir():
        return _emit_error(f"target directory does not exist: {target}", as_json=args.json, rc=2)

    try:
        if args.command == "check":
            result = check_update(
                target, Path(args.source),
                probe_model=args.probe_model, probe_endpoint=args.probe_endpoint,
            )
        elif args.command == "apply":
            # v1.2 §B (s2): Write-Policy gate on the CLI apply surface, BEFORE
            # any mutation (activation: engages when policies/work.md exists).
            # s4 (Assignment 4): the LIBRARY now enforces the same gate
            # fail-closed — a bare apply_update under deny refuses too; confirm
            # is passed through so the CLI's authorization carries into it.
            auth = authorize_write(target, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                # v1.3 U1: optional check-report re-verification input (file
                # errors are operational ERRORs; content gaps refuse inside
                # apply_update as REFUSED_STALE_CHECK — zero writes).
                check_report = None
                report_error = None
                if args.check_report:
                    report_path = Path(args.check_report)
                    if not report_path.is_file():
                        report_error = f"check report not found: {report_path}"
                    else:
                        try:
                            check_report = json.loads(report_path.read_text(encoding="utf-8"))
                        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                            report_error = f"invalid check report JSON: {exc}"
                if report_error:
                    result = {"status": "ERROR", "reason": report_error}
                else:
                    write_log = write_log_fragment(auth)
                    result = apply_update(
                        target, Path(args.source), confirm=bool(args.confirm_write),
                        write_log=write_log, check_report=check_report,
                        register_trust=bool(args.register_trust),
                        migrate_adapters=bool(args.migrate_adapters),
                    )
                    result.update(write_log)
        elif args.command == "migrate-plan":
            result = migrate_plan(
                target, Path(args.source), accept_old_install=bool(args.accept_old_install)
            )
            if args.out and str(result.get("status")) in ("PLANNED", "UP_TO_DATE"):
                out_path = Path(args.out)
                out_path.write_text(
                    json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                result = {**result, "out_path": str(out_path)}
        elif args.command == "migrate-apply":
            # v1.2 §B (s2) discipline: Write-Policy gate on the CLI apply
            # surface, BEFORE any mutation. s4 (Assignment 4): the LIBRARY now
            # enforces the same gate fail-closed — a bare migrate_apply under
            # deny refuses too; confirm is passed through likewise.
            auth = authorize_write(target, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                write_log = write_log_fragment(auth)
                result = migrate_apply(
                    target, Path(args.source), Path(args.plan),
                    confirm=bool(args.confirm_write), write_log=write_log,
                )
                result.update(write_log)
        elif args.command == "migrate-restore":
            # A16 expansion (wave 6): same two-layer shape as migrate-apply —
            # CLI gate BEFORE any mutation; the library now enforces the same
            # gate fail-closed; confirm passes through.
            auth = authorize_write(target, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                mrest_log = write_log_fragment(auth)
                result = migrate_restore(
                    target, Path(args.manifest), confirm=bool(args.confirm_write),
                )
                result.update(mrest_log)
        else:
            # A16 expansion (wave 6): same two-layer shape (journal restore).
            auth = authorize_write(target, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                restore_log = write_log_fragment(auth)
                result = restore_update(
                    target, Path(args.journal), confirm=bool(args.confirm_write),
                )
                result.update(restore_log)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)

    status = str(result.get("status", "ERROR"))
    if status in ("UP_TO_DATE", "UPDATED", "RESTORED", "PLANNED", "MIGRATED"):
        rc = 0
    elif status == "UPDATE_AVAILABLE" or status.startswith("REFUSED_") or status == "ROLLED_BACK":
        rc = 1
    else:
        rc = 2

    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        if rc == 0 or status == "UPDATE_AVAILABLE":
            extra = ""
            if result.get("source_build_id"):
                extra += f" source_build={result['source_build_id']}"
            if result.get("installed_build_id"):
                extra += f" installed_build={result['installed_build_id']}"
            print(f"[UPDATE] status={status}{extra}")
            legacy = result.get("legacy_components")
            if isinstance(legacy, list) and legacy:
                for item in legacy:
                    print(f"  legacy: {item.get('path')} ({item.get('reason')})")
        else:
            msg = result.get("reason") or result.get("error") or status
            sys.stderr.write(f"[UPDATE-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
