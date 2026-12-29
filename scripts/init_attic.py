#!/usr/bin/env python3
"""Non-destructive, transactional attic workspace initializer for meta-pc-corp."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import platform
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        init_target_lock,
        is_attic_delivery_excluded,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
        utc_now_iso,
    )
    from scripts._delivery import (
        MANIFEST_RELPATH,
        adapter_topology_view,
        build_delivery_manifest,
        collect_delivery_items,
        detect_installed_adapters,
        is_product_package,
        migrate_duplicate_adapters,
        read_installed_manifest,
        read_normalized_payload,
        register_trusted_attic,
        render_manifest_json,
        sha256_bytes,
        verify_manifest_integrity,
    )
    from scripts._diag import installation_view
    from scripts.build_index import build_index
    from scripts.check_access import (
        AccessPolicy,
        DEFAULT_ACCESS_PROFILE,
        VALID_ACCESS_PROFILES,
        evaluate_session_access,
        get_access_profile,
        parse_access_policy,
    )
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.inspect_attic import inspect_workspace
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        init_target_lock,
        is_attic_delivery_excluded,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
        utc_now_iso,
    )
    from scripts._delivery import (
        MANIFEST_RELPATH,
        adapter_topology_view,
        build_delivery_manifest,
        collect_delivery_items,
        detect_installed_adapters,
        is_product_package,
        migrate_duplicate_adapters,
        read_installed_manifest,
        read_normalized_payload,
        register_trusted_attic,
        render_manifest_json,
        sha256_bytes,
        verify_manifest_integrity,
    )
    from scripts._diag import installation_view
    from scripts.build_index import build_index
    from scripts.check_access import (
        AccessPolicy,
        DEFAULT_ACCESS_PROFILE,
        VALID_ACCESS_PROFILES,
        evaluate_session_access,
        get_access_profile,
        parse_access_policy,
    )
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.inspect_attic import inspect_workspace

_WORKSPACE_DIRS = (
    "policies",
    "knowledge/organization",
    "knowledge/infrastructure",
    "knowledge/environment",
    "knowledge/conventions",
    "tools/scripts",
    "tools/utilities",
    "tools/drafts",
    "experience",
    "workflows",
    "inbox",
    "workspace",
    "tasks",
    "tasks/archive",
    "personalization",
    "personalization/archive",
    "archive/experience",
    "archive/inbox",
    f"{ATTIC_DIR}/scripts",
    f"{ATTIC_DIR}/skills",
    f"{ATTIC_DIR}/hooks",
    f"{ATTIC_DIR}/adapters",
    f"{ATTIC_DIR}/reports",
    f"{ATTIC_DIR}/runtime",
)

_PROBE_TOOLS = (
    "git",
    "ssh",
    "jq",
    "curl",
    "docker",
    "kubectl",
    "ansible",
    "ldapsearch",
    "pwsh",
    "powershell",
    "rg",
    "python3",
    "python",
)

_HOST_MANAGED_BEGIN = "<!-- HOST-MANAGED:BEGIN -->"
_HOST_MANAGED_END = "<!-- HOST-MANAGED:END -->"
_INIT_STATE_RELPATH = f"{ATTIC_DIR}/runtime/init-state.json"
VALID_HOOKS_MODES = ("optional", "required", "disabled")


def probe_host_environment() -> dict[str, object]:
    """Read-only workstation probe returning non-sensitive platform & tool metadata."""
    from scripts._credential_io import capabilities

    raw_shell = os.environ.get("SHELL") or os.environ.get("COMSPEC") or ""
    shell_name = Path(raw_shell.replace("\\", "/")).name if raw_shell.strip() else "unknown"
    found_tools = sorted(tool for tool in _PROBE_TOOLS if shutil.which(tool) is not None)
    return {
        "os_system": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "shell": shell_name or "unknown",
        "available_tools": found_tools,
        "credential_io": capabilities(),
    }


def _render_host_profile(host_info: dict[str, object], existing_text: str | None) -> str:
    """Managed-block rendering preserving any user text outside the markers verbatim."""
    today = today_iso()
    io = host_info.get("credential_io") or {}
    tools = host_info.get("available_tools", [])
    tools_str = ", ".join(f"`{t}`" for t in tools) if isinstance(tools, list) and tools else "(none detected)"

    head = [
        "---",
        "title: Host Environment Profile",
        "kind: source-recipe",
        'source: "local workstation probe"',
        'refresh_tool: ".attic/scripts/init_attic.py --probe-host"',
        "read_only: true",
        "ttl_days: 30",
        f"last_verified: {today}",
        "---",
        "",
        _HOST_MANAGED_BEGIN,
        "# Host Environment Profile",
        "",
        "> Auto-generated read-only `source-recipe` by `.attic/scripts/init_attic.py --probe-host`.",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| OS | `{host_info.get('os_system', '')} {host_info.get('os_release', '')}` |",
        f"| Machine | `{host_info.get('machine', '')}` |",
        f"| Python | `{host_info.get('python_version', '')}` |",
        f"| Shell | `{host_info.get('shell', 'unknown')}` |",
        f"| Available tools | {tools_str} |",
        f"| Optional input helper (unprobed) | {io.get('dialog_candidate') or 'not detected'} |",
        f"| Optional OS store (unprobed) | {io.get('storage_candidate') or 'not detected'} |",
        _HOST_MANAGED_END,
    ]

    outside_tail = ""
    if existing_text:
        normalized = existing_text.replace("\r\n", "\n").replace("\r", "\n")
        end_key = _HOST_MANAGED_END + "\n"
        if end_key in normalized:
            outside_tail = normalized.split(end_key, 1)[1]
        elif _HOST_MANAGED_END in normalized:
            outside_tail = normalized.split(_HOST_MANAGED_END, 1)[1].lstrip("\n")
        else:
            _legacy_meta, legacy_body = parse_frontmatter(existing_text)
            outside_tail = legacy_body.lstrip("\n")
    if outside_tail:
        head.append(outside_tail.rstrip("\n"))
    return "\n".join(head) + "\n"


def _walk_sorted_files(directory: Path) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    if not directory.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git"))
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            full = Path(dirpath) / name
            rel = normalize_relpath(full, directory)
            found.append((full, rel))
    found.sort(key=lambda item: item[1])
    return found


def _render_work_policy_mode(template_text: str, mode: str) -> str:
    """A45-W2: set the live Maintenance Mode directive in a freshly deployed
    work.md (the init-time choice; existing books are NEVER rewritten — the
    deploy loop skips existing files by construction).

    Replaces the live directive line(s); inserts right after the Write Policy
    line when absent; appends as a last resort. Template invariant: only the
    LIVE directive line starts with the directive prefix (the documentation
    section uses inline code, comments and fenced examples never match).
    """
    directive = f"Maintenance Mode: {mode}"
    lines = template_text.replace("\r\n", "\n").split("\n")
    has_live = any(
        ln.strip().lower().startswith("maintenance mode:") for ln in lines
    )
    out: list[str] = []
    replaced = False
    inserted = False
    for line in lines:
        low = line.strip().lower()
        if has_live:
            if low.startswith("maintenance mode:"):
                if not replaced:
                    out.append(directive)
                    replaced = True
                # drop any additional (contradictory) live occurrences
            else:
                out.append(line)
        else:
            out.append(line)
            if not inserted and low.startswith("write policy:"):
                out.append(directive)
                inserted = True
    if not has_live and not inserted:
        out.append(directive)
    return "\n".join(out)


def _render_access_policy(
    template_text: str,
    profile_name: str,
    *,
    extra_models: list[str] | None = None,
    extra_endpoints: list[str] | None = None,
) -> str:
    """Render the policy template frontmatter for a selected access profile.

    Explicitly agreed models/endpoints are merged into the single initial write
    plan without ever inserting a bare wildcard ``*`` automatically (W2 #3/#5).
    """
    normalized = template_text.replace("\r\n", "\n")
    lines = normalized.split("\n")
    end_idx: int | None = None
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
    if end_idx is None:
        raise ValueError("access policy template has no YAML frontmatter block")

    profile = get_access_profile(profile_name)
    models = list(profile["allowed_models"]) if isinstance(profile.get("allowed_models"), list) else []
    for raw in extra_models or []:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        if cleaned == "*":
            raise ValueError("bare wildcard '*' in --allow-model is refused fail-closed")
        if cleaned not in models:
            models.append(cleaned)

    endpoints = list(profile["allowed_endpoints"]) if isinstance(profile.get("allowed_endpoints"), list) else []
    for raw in extra_endpoints or []:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        if cleaned == "*":
            raise ValueError("bare wildcard '*' in --allow-endpoint is refused fail-closed")
        if cleaned not in endpoints:
            endpoints.append(cleaned)

    body = "\n".join(lines[end_idx + 1 :])

    def _inline_list(value: object) -> str:
        items = [str(item) for item in value] if isinstance(value, list) else []
        return "[" + ", ".join(items) + "]"

    header = [
        "---",
        f"# access_profile: {profile_name} (selected via init-attic --access-profile; default: {DEFAULT_ACCESS_PROFILE})",
        f"allowed_harnesses: {_inline_list(profile['allowed_harnesses'])}",
        f"allowed_models: {_inline_list(models)}",
        f"unknown_model_policy: {profile['unknown_model_policy']}",
        f"allowed_endpoints: {_inline_list(endpoints)}",
        f"git_remote_policy: {profile['git_remote_policy']}",
        f"allowed_git_remotes: {_inline_list(profile['allowed_git_remotes'])}",
        f"push_policy: {profile['push_policy']}",
        "---",
    ]
    return "\n".join(header) + "\n" + body


def preflight_session_compatibility(
    *,
    access_profile: str,
    harness_name: str | None,
    extra_models: list[str] | None = None,
    extra_endpoints: list[str] | None = None,
    current_model: str | None = None,
    current_endpoint: str | None = None,
    existing_access_path: Path | None = None,
) -> dict[str, Any]:
    """Check whether the active session (harness, model, endpoint) is compatible
    with the planned or existing access policy BEFORE any write or guard activation
    (W2 P0 self-lockout prevention).
    """
    clean_model = current_model.strip() if isinstance(current_model, str) and current_model.strip() else None
    clean_endpoint = (
        current_endpoint.strip() if isinstance(current_endpoint, str) and current_endpoint.strip() else None
    )

    if existing_access_path is not None and existing_access_path.is_file():
        policy = parse_access_policy(existing_access_path)
        policy_source = "existing_access_policy"
    else:
        prof = get_access_profile(access_profile)
        models = list(prof["allowed_models"]) if isinstance(prof.get("allowed_models"), list) else []
        for raw in extra_models or []:
            c = str(raw).strip()
            if c and c != "*" and c not in models:
                models.append(c)
        endpoints = list(prof["allowed_endpoints"]) if isinstance(prof.get("allowed_endpoints"), list) else []
        for raw in extra_endpoints or []:
            c = str(raw).strip()
            if c and c != "*" and c not in endpoints:
                endpoints.append(c)
        policy = AccessPolicy(
            allowed_harnesses=list(prof["allowed_harnesses"]),  # type: ignore[arg-type]
            allowed_models=models,
            unknown_model_policy=str(prof["unknown_model_policy"]),
            git_remote_policy=str(prof["git_remote_policy"]),
            allowed_git_remotes=list(prof["allowed_git_remotes"]),  # type: ignore[arg-type]
            allowed_endpoints=endpoints,
            push_policy=str(prof["push_policy"]),
            parse_error=None,
        )
        policy_source = f"planned_profile:{access_profile}"

    if policy.parse_error:
        return {
            "checked": True,
            "compatible": False,
            "policy_source": policy_source,
            "harness": harness_name,
            "current_model": clean_model,
            "current_endpoint": clean_endpoint,
            "decision": "deny",
            "reason": f"access policy parse error: {policy.parse_error}",
            "suggested_flags": [],
        }

    # If neither model nor endpoint was provided, still verify explicit harness compatibility
    if clean_model is None and clean_endpoint is None:
        if harness_name:
            allowed_h = {h.strip().lower() for h in policy.allowed_harnesses}
            if "*" not in allowed_h and harness_name.strip().lower() not in allowed_h:
                return {
                    "checked": True,
                    "compatible": False,
                    "policy_source": policy_source,
                    "harness": harness_name,
                    "current_model": None,
                    "current_endpoint": None,
                    "decision": "deny",
                    "reason": (
                        f"harness {harness_name!r} is not permitted by {policy_source} "
                        f"(allowed_harnesses={policy.allowed_harnesses})"
                    ),
                    "suggested_flags": [],
                }
        return {
            "checked": False,
            "compatible": True,
            "policy_source": policy_source,
            "harness": harness_name,
            "current_model": None,
            "current_endpoint": None,
            "decision": "not_checked",
            "reason": "no --current-model supplied; pass --current-model to preflight active session compatibility",
            "suggested_flags": [],
        }

    eval_res = evaluate_session_access(
        policy,
        harness=harness_name,
        model=clean_model,
        endpoint=clean_endpoint,
    )
    decision = str(eval_res.get("decision", "deny"))
    compatible = decision == "allow"
    suggested: list[str] = []
    reason_text = str(eval_res.get("reason", ""))
    if not compatible:
        if clean_model and ("model" in reason_text.lower() or "allowlist" in reason_text.lower()):
            suggested.extend(["--allow-model", clean_model])
        if clean_endpoint and "endpoint" in reason_text.lower():
            from urllib.parse import urlsplit

            ep_suggest = clean_endpoint
            parsed_ep = urlsplit(clean_endpoint if "://" in clean_endpoint else f"http://{clean_endpoint}")
            if parsed_ep.scheme and parsed_ep.hostname:
                host_part = f"[{parsed_ep.hostname}]" if ":" in parsed_ep.hostname else parsed_ep.hostname
                port_part = f":{parsed_ep.port}" if parsed_ep.port else ""
                ep_suggest = f"{parsed_ep.scheme}://{host_part}{port_part}"
            suggested.extend(["--allow-endpoint", ep_suggest])
    return {
        "checked": True,
        "compatible": compatible,
        "policy_source": policy_source,
        "harness": harness_name,
        "current_model": clean_model,
        "current_endpoint": clean_endpoint,
        "decision": decision,
        "reason": reason_text,
        "suggested_flags": suggested,
    }


def _find_ancestor_attic(target_path: Path) -> Path | None:
    """Return strict ancestor attic root if ``target_path`` sits inside an existing attic."""
    cur = target_path.resolve()
    for parent in cur.parents:
        if (parent / ATTIC_DIR / "attic.json").is_file():
            return parent
    return None


def _sync_text_or_bytes(
    src: Path,
    dest: Path,
    dest_rel: str,
    *,
    overwrite_if_changed: bool,
    dry_run: bool,
    planned_actions: list[str],
    created_files: list[str],
    updated_files: list[str],
    skipped_existing: list[str],
    created_hashes: dict[str, str] | None = None,
    content_override: str | None = None,
) -> None:
    try:
        src_text = src.read_text(encoding="utf-8").replace("\r\n", "\n")
        is_text = True
    except UnicodeDecodeError:
        src_text = ""
        is_text = False

    if content_override is not None and is_text:
        src_text = content_override.replace("\r\n", "\n")

    if dest.exists():
        if not overwrite_if_changed:
            skipped_existing.append(dest_rel)
            return
        if is_text:
            try:
                cur_text = dest.read_text(encoding="utf-8").replace("\r\n", "\n")
                same = cur_text == src_text
            except (OSError, UnicodeDecodeError):
                same = False
        else:
            try:
                same = dest.read_bytes() == src.read_bytes()
            except OSError:
                same = False
        if same:
            skipped_existing.append(dest_rel)
            return
        if dry_run:
            planned_actions.append(f"update {dest_rel}")
        else:
            if is_text:
                atomic_write_text(dest, src_text)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
            updated_files.append(dest_rel)
        return

    if dry_run:
        planned_actions.append(f"create {dest_rel}")
    else:
        if is_text:
            atomic_write_text(dest, src_text)
            written_bytes = src_text.encode("utf-8")
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            written_bytes = src.read_bytes()
            dest.write_bytes(written_bytes)
        created_files.append(dest_rel)
        if created_hashes is not None:
            created_hashes[dest_rel] = sha256_bytes(written_bytes)


def _write_init_state(
    target_path: Path,
    *,
    op_id: str,
    stage: str,
    state_before: str,
    created_files: list[str],
    created_hashes: dict[str, str],
    created_dirs: list[str],
) -> None:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "operation_id": op_id,
        "stage": stage,
        "state_before": state_before,
        "updated_at": utc_now_iso(),
        "created_files": created_files,
        "created_hashes": created_hashes,
        "created_dirs": created_dirs,
    }
    atomic_write_text(
        target_path / _INIT_STATE_RELPATH,
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
    )


def _rollback_fresh_init(
    target_path: Path,
    created_files: list[str],
    created_hashes: dict[str, str],
    created_dirs: list[str],
) -> dict[str, Any]:
    """Roll back ONLY files created by this interrupted init whose content was not edited externally."""
    removed: list[str] = []
    preserved_external: list[str] = []
    for rel in reversed(created_files):
        dest = target_path / rel
        if not dest.is_file():
            continue
        expected = created_hashes.get(rel)
        if expected is not None:
            try:
                _, _, cur_bytes = read_normalized_payload(dest)
                if sha256_bytes(cur_bytes) != expected:
                    preserved_external.append(rel)
                    continue
            except OSError:
                preserved_external.append(rel)
                continue
        try:
            dest.unlink()
            removed.append(rel)
        except OSError:
            preserved_external.append(rel)

    # Remove init-state tracker if present
    state_file = target_path / _INIT_STATE_RELPATH
    try:
        state_file.unlink(missing_ok=True)
    except OSError:
        pass

    # Clean empty created directories deepest-first
    for rel_dir in sorted(created_dirs, key=lambda d: len(Path(d).parts), reverse=True):
        d = target_path / rel_dir
        try:
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass
    # Also remove .attic/ if completely empty
    attic_dir = target_path / ATTIC_DIR
    try:
        if attic_dir.is_dir() and not any(attic_dir.iterdir()):
            attic_dir.rmdir()
    except OSError:
        pass

    return {"removed": removed, "preserved_external": preserved_external}


def _install_and_verify_hooks(
    target_path: Path,
    repo_root: Path,
    harness_name: str,
    *,
    red_policy: str,
) -> dict[str, Any]:
    """Install and verify hooks for ONE chosen harness using the attic's local runtime when deployed."""
    local_hooks_installer = target_path / ATTIC_DIR / "hooks" / "install.py"
    pkg_hooks_installer = repo_root / "hooks" / "install.py"
    installer_path = local_hooks_installer if local_hooks_installer.is_file() else pkg_hooks_installer
    if not installer_path.is_file():
        return {
            "installed": False,
            "verified": False,
            "harness": harness_name,
            "error": f"hooks installer not found at {installer_path.as_posix()}",
        }

    # Import installer from the selected tree via importlib to guarantee local runtime binding
    import importlib.util

    spec = importlib.util.spec_from_file_location("_mpc_hooks_install", str(installer_path))
    if spec is None or spec.loader is None:
        return {
            "installed": False,
            "verified": False,
            "harness": harness_name,
            "error": "unable to load hooks installer module",
        }
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]

    supported = set(getattr(mod, "ALL_HARNESSES", ()))
    h_norm = harness_name.strip().lower()
    if h_norm not in supported:
        return {
            "installed": False,
            "verified": False,
            "harness": harness_name,
            "unsupported": True,
            "error": f"harness {harness_name!r} does not have a native hook installer",
        }

    cfg_path = mod.install_harness(target_path, h_norm, red_policy=red_policy)
    verify = mod.verify_harness(target_path, h_norm)
    return {
        "installed": True,
        "verified": bool(verify.get("ok")),
        "harness": h_norm,
        "config": cfg_path.as_posix(),
        "verify": verify,
        "errors": list(verify.get("errors", [])),
    }


def _validate_target_preconditions(
    target_path: Path,
    *,
    harness_name: str | None,
    force_foreign: bool,
    nonempty_consent: bool,
    allow_nested: bool,
) -> tuple[str, dict[str, object], bool, dict[str, object] | None]:
    """Inspect target preconditions without writing. Returns (state_before, before, nonempty_confirmed, refusal)."""
    before = inspect_workspace(target_path, harness=harness_name)
    state_before = str(before["state"])

    if state_before == "INCOMPATIBLE_SCHEMA":
        return (
            state_before,
            before,
            False,
            {
                "status": "REFUSED_INCOMPATIBLE_SCHEMA",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "issues": before["issues"],
                "reason": "workspace has incompatible attic schema_version",
                "rc": 2,
            },
        )

    if state_before == "FOREIGN_WORKSPACE" and not force_foreign:
        return (
            state_before,
            before,
            False,
            {
                "status": "REFUSED_FOREIGN_WORKSPACE",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "issues": before["issues"],
                "reason": "foreign workspace markers detected; pass force_foreign=True / --force-foreign to proceed",
                "rc": 1,
            },
        )

    if state_before == "NONE" and not allow_nested:
        ancestor = _find_ancestor_attic(target_path)
        if ancestor is not None:
            return (
                state_before,
                before,
                False,
                {
                    "status": "REFUSED_NESTED_ATTIC",
                    "target": target_path.as_posix(),
                    "parent_attic": ancestor.as_posix(),
                    "harness": harness_name,
                    "state_before": state_before,
                    "reason": (
                        f"target lies inside an existing attic at {ancestor.as_posix()}; "
                        "work from that root or pass --allow-nested explicitly"
                    ),
                    "rc": 1,
                },
            )

    nonempty_confirmed = False
    if state_before == "NONE" and target_path.is_dir():
        try:
            target_nonempty = any(target_path.iterdir())
        except OSError:
            target_nonempty = False
        if target_nonempty and not nonempty_consent:
            return (
                state_before,
                before,
                False,
                {
                    "status": "REFUSED_NONEMPTY_TARGET",
                    "target": target_path.as_posix(),
                    "harness": harness_name,
                    "state_before": state_before,
                    "issues": before["issues"],
                    "reason": (
                        "target directory is non-empty without attic markers; "
                        "deliberate deployment requires explicit consent "
                        "(pass nonempty_consent=True / --confirm-nonempty)"
                    ),
                    "rc": 1,
                },
            )
        nonempty_confirmed = target_nonempty

    return state_before, before, nonempty_confirmed, None


def _init_write_phase_inner(
    target_path: Path,
    *,
    harness_name: str | None,
    repo_root: Path,
    templates_dir: Path,
    access_content_override: str | None,
    work_content_override: str | None = None,
    state_before: str,
    dry_run: bool,
    probe_host: bool,
    nonempty_confirmed: bool,
    write_log: dict[str, object] | None,
    write_confirm: bool | None,
    install_hooks: bool,
    hooks_mode: str,
    red_policy: str,
    register_trust: bool,
    current_model: str | None = None,
    current_endpoint: str | None = None,
    allow_incompatible_model: bool = False,
    client_config_dir: Path | None = None,
    session_compatibility: dict[str, Any] | None = None,
    detected_adapters: dict[str, Any] | None = None,
    migrate_adapters: bool = False,
    _fail_stage: str | None = None,
) -> dict[str, object]:
    """Locked write phase for fresh init and non-updating re-init."""
    is_reinit = state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS")
    if write_confirm is not None and not dry_run and is_reinit:
        auth = authorize_write(target_path, confirm=bool(write_confirm))
        if not auth["allowed"]:
            refusal = auth["refusal"] or {}
            return {
                "status": "REFUSED_WRITE_POLICY",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "reason": refusal.get("reason", "write policy denial"),
                "write_policy": refusal.get("write_policy"),
                "rc": 1,
            }

    planned_actions: list[str] = []
    created_files: list[str] = []
    updated_files: list[str] = []
    skipped_existing: list[str] = []
    created_hashes: dict[str, str] = {}
    created_dirs: list[str] = []
    op_id = uuid.uuid4().hex[:12]
    track_fresh = state_before == "NONE" and not dry_run

    # Check source vs installed build_id BEFORE writes (W2 #8: re-init never silently updates)
    source_manifest: dict[str, Any] | None = None
    if is_product_package(repo_root) or (repo_root / "scripts").is_dir():
        source_manifest = build_delivery_manifest(repo_root)
    installed_manifest, installed_manifest_err = read_installed_manifest(target_path)
    update_available = False
    update_hint: str | None = None
    if is_reinit and source_manifest is not None:
        if installed_manifest is not None:
            if installed_manifest.get("build_id") != source_manifest.get("build_id"):
                update_available = True
                update_hint = (
                    "installed runtime build differs from source package — "
                    "re-init preserves the installed version; run update-attic to upgrade"
                )
        elif installed_manifest_err is None:
            # Legacy pre-1.4.2 attic without manifest.json
            update_hint = (
                "legacy workspace without .attic/manifest.json — "
                "run update-attic to upgrade managed runtime and generate a manifest"
            )

    try:
        # 1. Create workspace directories
        target_existed = target_path.exists()
        if not target_existed:
            if dry_run:
                planned_actions.append(f"mkdir {target_path.as_posix()}")
            else:
                target_path.mkdir(parents=True, exist_ok=True)
        for rel_dir in _WORKSPACE_DIRS:
            d = target_path / rel_dir
            if not d.exists():
                if dry_run:
                    planned_actions.append(f"mkdir {rel_dir}/")
                else:
                    d.mkdir(parents=True, exist_ok=True)
                    created_dirs.append(rel_dir)

        if track_fresh:
            _write_init_state(
                target_path,
                op_id=op_id,
                stage="structure",
                state_before=state_before,
                created_files=created_files,
                created_hashes=created_hashes,
                created_dirs=created_dirs,
            )

        # 2. Copy missing template files (never overwrite existing files)
        if templates_dir.is_dir():
            for src, rel in _walk_sorted_files(templates_dir):
                if rel.startswith("reports/"):
                    continue
                dest_rel = ".gitignore" if rel == "gitignore.tmpl" else rel
                dest = target_path / dest_rel
                _sync_text_or_bytes(
                    src,
                    dest,
                    dest_rel,
                    overwrite_if_changed=False,
                    dry_run=dry_run,
                    planned_actions=planned_actions,
                    created_files=created_files,
                    updated_files=updated_files,
                    skipped_existing=skipped_existing,
                    created_hashes=created_hashes,
                    content_override=(
                        access_content_override if dest_rel == "policies/access.md"
                        else work_content_override if dest_rel == "policies/work.md"
                        else None
                    ),
                )

        if _fail_stage == "after_policies":
            raise RuntimeError("injected failure after policy creation")

        if track_fresh:
            _write_init_state(
                target_path,
                op_id=op_id,
                stage="runtime",
                state_before=state_before,
                created_files=created_files,
                created_hashes=created_hashes,
                created_dirs=created_dirs,
            )

        # 3. Deploy unified delivery composition (.attic/scripts/, skills/, hooks/, adapters/)
        # W2 #8: NEVER overwrite existing managed runtime files on re-init of an
        # already-initialized workspace (adding a second harness must not become
        # an unannounced update). Fresh init deploys the complete runtime set.
        attic_resolved = (target_path / ATTIC_DIR).resolve()
        if repo_root.resolve() != attic_resolved:
            delivery_items = collect_delivery_items(repo_root)
            for src, dest_rel, _comp in delivery_items:
                dest = target_path / dest_rel
                if is_reinit and dest.exists():
                    skipped_existing.append(dest_rel)
                    continue
                # On PARTIAL_CORRUPTED or NONE, create missing files without clobbering local edits
                _sync_text_or_bytes(
                    src,
                    dest,
                    dest_rel,
                    overwrite_if_changed=False,
                    dry_run=dry_run,
                    planned_actions=planned_actions,
                    created_files=created_files,
                    updated_files=updated_files,
                    skipped_existing=skipped_existing,
                    created_hashes=created_hashes,
                )

            # Write .attic/manifest.json on fresh init (or when absent on non-reinit)
            manifest_path = target_path / MANIFEST_RELPATH
            if source_manifest is not None and not manifest_path.exists() and not is_reinit:
                manifest_text = render_manifest_json(source_manifest)
                if dry_run:
                    planned_actions.append(f"create {MANIFEST_RELPATH}")
                else:
                    atomic_write_text(manifest_path, manifest_text)
                    created_files.append(MANIFEST_RELPATH)
                    created_hashes[MANIFEST_RELPATH] = sha256_bytes(manifest_text.encode("utf-8"))
            elif manifest_path.exists():
                skipped_existing.append(MANIFEST_RELPATH)

        # 4. Create or update .attic/attic.json
        attic_json_rel = f"{ATTIC_DIR}/attic.json"
        attic_json_path = target_path / attic_json_rel
        existing_attic: dict[str, Any] = {}
        attic_existed = attic_json_path.is_file()
        if attic_existed:
            try:
                loaded = json.loads(attic_json_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing_attic = loaded
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                existing_attic = {}

        now_iso = utc_now_iso()
        raw_created = existing_attic.get("created_at")
        created_at = raw_created if isinstance(raw_created, str) and raw_created.strip() else now_iso
        raw_harnesses = existing_attic.get("harnesses")
        existing_harnesses = (
            [h.strip() for h in raw_harnesses if isinstance(h, str) and h.strip()]
            if isinstance(raw_harnesses, list)
            else []
        )
        merged_harnesses = (
            sorted({*existing_harnesses, harness_name})
            if harness_name
            else sorted(existing_harnesses)
        )

        attic_payload: dict[str, Any] = {
            **existing_attic,
            "schema_version": SCHEMA_VERSION,
            "profile": "corp-attic",
            "created_at": created_at,
            "updated_at": now_iso,
            "harnesses": merged_harnesses,
        }
        if not attic_existed and source_manifest is not None:
            attic_payload["package_version"] = source_manifest.get("package_version")
            attic_payload["build_id"] = source_manifest.get("build_id")
        if hooks_mode != "optional":
            attic_payload["hooks_mode"] = hooks_mode

        attic_json_text = json.dumps(attic_payload, indent=2, ensure_ascii=False) + "\n"
        if dry_run:
            planned_actions.append(f"{'update' if attic_existed else 'create'} {attic_json_rel}")
        else:
            atomic_write_text(attic_json_path, attic_json_text)
            if attic_existed:
                updated_files.append(attic_json_rel)
            else:
                created_files.append(attic_json_rel)
                created_hashes[attic_json_rel] = sha256_bytes(attic_json_text.encode("utf-8"))

        # 5. Optional host environment probe
        if probe_host:
            hp_rel = "knowledge/environment/host-profile.md"
            hp_path = target_path / hp_rel
            hp_existed = hp_path.is_file()
            existing_hp_text: str | None = None
            if hp_existed:
                try:
                    existing_hp_text = hp_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    existing_hp_text = None
            if dry_run:
                planned_actions.append(f"{'update' if hp_existed else 'create'} {hp_rel}")
            else:
                host_info = probe_host_environment()
                hp_text = _render_host_profile(host_info, existing_hp_text)
                atomic_write_text(hp_path, hp_text)
                if hp_existed:
                    updated_files.append(hp_rel)
                else:
                    created_files.append(hp_rel)
                    created_hashes[hp_rel] = sha256_bytes(hp_text.encode("utf-8"))

        # 6. Build .attic/index.md
        index_rel = f"{ATTIC_DIR}/index.md"
        index_existed = (target_path / index_rel).is_file()
        if dry_run:
            planned_actions.append(f"build {index_rel}")
            if install_hooks and hooks_mode != "disabled" and harness_name:
                planned_actions.append(f"install+verify hooks for {harness_name} (red_policy={red_policy})")
            planned_actions.append(f"write {ATTIC_DIR}/reports/init-<timestamp>.json")
            return {
                "status": "DRY_RUN",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "planned_actions": planned_actions,
                "session_compatibility": session_compatibility,
                "detected_adapters": detected_adapters,
                "update_available": update_available,
                "update_hint": update_hint,
                "rc": 0,
            }

        if track_fresh:
            _write_init_state(
                target_path,
                op_id=op_id,
                stage="index",
                state_before=state_before,
                created_files=created_files,
                created_hashes=created_hashes,
                created_dirs=created_dirs,
            )

        build_index(target_path, write=True)
        if index_existed:
            updated_files.append(index_rel)
        else:
            created_files.append(index_rel)
            if (target_path / index_rel).is_file():
                created_hashes[index_rel] = sha256_bytes((target_path / index_rel).read_bytes())

        # 7. Optional hook installation & verification (ONLY after structure + runtime exist; ONE harness)
        hooks_result: dict[str, Any] = {
            "mode": hooks_mode,
            "requested": bool(install_hooks),
            "status": "disabled_by_user" if hooks_mode == "disabled" else "not_requested",
        }
        if install_hooks and hooks_mode != "disabled":
            if track_fresh:
                _write_init_state(
                    target_path,
                    op_id=op_id,
                    stage="hooks",
                    state_before=state_before,
                    created_files=created_files,
                    created_hashes=created_hashes,
                    created_dirs=created_dirs,
                )
            if _fail_stage == "during_hooks":
                raise RuntimeError("injected failure during hook installation")
            if not harness_name:
                hooks_result = {
                    "mode": hooks_mode,
                    "requested": True,
                    "status": "failed",
                    "error": "--install-hooks requires an explicit --harness (never installs all harnesses implicitly)",
                }
            else:
                hr = _install_and_verify_hooks(
                    target_path, repo_root, harness_name, red_policy=red_policy
                )
                if hr.get("installed") and hr.get("config"):
                    try:
                        cfg_rel = normalize_relpath(hr["config"], target_path)
                        if cfg_rel not in created_files and (target_path / cfg_rel).is_file():
                            created_files.append(cfg_rel)
                            created_hashes[cfg_rel] = sha256_bytes((target_path / cfg_rel).read_bytes())
                    except ValueError:
                        pass
                hooks_result = {
                    "mode": hooks_mode,
                    "requested": True,
                    "status": (
                        "verified"
                        if hr.get("verified")
                        else ("unsupported" if hr.get("unsupported") else "failed")
                    ),
                    **hr,
                }

        if _fail_stage == "before_verify":
            raise RuntimeError("injected failure before final verification")

        if track_fresh:
            _write_init_state(
                target_path,
                op_id=op_id,
                stage="verify",
                state_before=state_before,
                created_files=created_files,
                created_hashes=created_hashes,
                created_dirs=created_dirs,
            )

        # 8. Post-init verification (W5 #3: NO unconditional OK; guard stays deferred until OK!)
        after = inspect_workspace(
            target_path,
            harness=harness_name,
            model=current_model,
            endpoint=current_endpoint,
            client_config_dir=client_config_dir,
        )
        state_after = str(after["state"])
        manifest_check = verify_manifest_integrity(target_path)

        failure_reasons: list[str] = []
        next_steps: list[str] = []
        if state_after not in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS"):
            failure_reasons.append(f"post-init workspace state is {state_after}")
            next_steps.append("inspect warnings in the init report and repair invalid policy or missing files")
        if harness_name and state_after == "HEALTHY_NEW_HARNESS":
            failure_reasons.append(f"harness {harness_name!r} was not registered in .attic/attic.json")
            next_steps.append("re-run init_attic with --harness and verify .attic/attic.json")
        if manifest_check["present"] and not manifest_check["valid"] and not is_reinit:
            failure_reasons.append(
                "local manifest integrity check failed after deployment "
                f"(missing={len(manifest_check['missing'])}, modified={len(manifest_check['modified'])})"
            )
            next_steps.append("run repair_attic.py --target <attic> to restore missing runtime files")
        post_model_diag = (after.get("diagnostics") or {}).get("model_access", {})  # type: ignore[union-attr]
        model_verified = bool(current_model) and post_model_diag.get("status") == "verified"

        if current_model and not allow_incompatible_model:
            if post_model_diag.get("status") != "verified":
                failure_reasons.append(
                    "deployed policies/access.md denies the active session model: "
                    + str(post_model_diag.get("reason", current_model))
                )
                next_steps.append(
                    "update policies/access.md via .attic/scripts/manage_policy.py (never raw sed) "
                    "or re-run init with --allow-model after operator approval"
                )

        # Check whether an active compatible adapter for this harness already exists (local or global)
        existing_adapters_list = list((detected_adapters or {}).get("detected_adapters") or [])
        h_norm_check = (harness_name or "").strip().lower()
        preexisting_adapter_ok = False
        if h_norm_check:
            for item in existing_adapters_list:
                if not isinstance(item, dict):
                    continue
                if str(item.get("harness") or "").lower() != h_norm_check:
                    continue
                if not item.get("managed_by_meta_pc_corp"):
                    continue
                if h_norm_check == "opencode" and not item.get("v2_compatible", False):
                    continue
                preexisting_adapter_ok = True
                break

        if install_hooks and hooks_mode != "disabled":
            if hooks_result.get("status") == "failed":
                failure_reasons.append(
                    "hook installation/verification failed: "
                    + ("; ".join(hooks_result.get("errors", [])) or str(hooks_result.get("error", "verify failed")))
                )
                next_steps.append(
                    "check policies/access.md and re-run .attic/hooks/install.py install/verify for the selected harness"
                )
            elif hooks_result.get("status") == "unsupported" and hooks_mode == "required":
                failure_reasons.append(str(hooks_result.get("error", "harness hooks unsupported in required mode")))
                next_steps.append("switch to --hooks-mode optional or choose a harness with native hooks")
        elif hooks_mode == "required" and not install_hooks and not preexisting_adapter_ok:
            failure_reasons.append(
                "hooks_mode=required was requested without --install-hooks and no active managed adapter "
                f"for harness {harness_name or '(unspecified)'!r} was detected"
            )
            next_steps.append(
                "re-run init_attic.py with both --install-hooks and --hooks-mode required "
                "(plus --current-model <active-model>), or install the adapter explicitly"
            )

        final_status = "OK" if not failure_reasons else "INCOMPLETE_INIT"
        final_rc = 0 if final_status == "OK" else 1

        # Deferred guard activation (W2/W4 P0): remove init-state marker and
        # register trust ONLY AFTER full post-init verification succeeds!
        trust_registered = False
        trust_note: str | None = None
        if final_status == "OK":
            if track_fresh:
                try:
                    (target_path / _INIT_STATE_RELPATH).unlink(missing_ok=True)
                except OSError:
                    pass
            if register_trust:
                try:
                    bid = (
                        (installed_manifest or {}).get("build_id")
                        or (source_manifest or {}).get("build_id")
                    )
                    register_trusted_attic(target_path, harness=harness_name, build_id=str(bid) if bid else None)
                    trust_registered = True
                except OSError as exc:
                    trust_note = f"trust registry not writable ({exc}); local CLI remains usable"
        elif track_fresh:
            _write_init_state(
                target_path,
                op_id=op_id,
                stage="incomplete",
                state_before=state_before,
                created_files=created_files,
                created_hashes=created_hashes,
                created_dirs=created_dirs,
            )

        # Honest guard readiness breakdown (v1.4.2 P1 fix): never conflate
        # trust registration with installed hooks, verified model, or live client load!
        client_hooks_installed = bool(hooks_result.get("installed"))
        hooks_verified = bool(hooks_result.get("verified"))
        verify_dict = hooks_result.get("verify") if isinstance(hooks_result.get("verify"), dict) else {}
        client_loader_verified = str(verify_dict.get("client_loader_verified") or "not_checked")

        if final_status != "OK":
            effective_guard = "incomplete"
            guard_note = "Initialization did not pass verification; guard remains inactive."
        elif hooks_mode == "disabled":
            effective_guard = "disabled_by_user"
            guard_note = "Hooks disabled by --hooks-mode disabled; no client hook file installed."
        elif not client_hooks_installed and not preexisting_adapter_ok:
            effective_guard = "hooks_not_installed"
            guard_note = "No client hook adapter installed; pass --install-hooks to bind the active harness."
        elif client_hooks_installed and not hooks_verified:
            effective_guard = "hooks_unverified"
            guard_note = "Client hook files exist but verification did not pass."
        elif not model_verified:
            effective_guard = "model_not_checked"
            guard_note = (
                "Active session model was not verified (--current-model omitted); "
                "pass --current-model <active-model> to confirm access before relying on guard enforcement."
            )
        elif not trust_registered:
            effective_guard = "trust_not_registered"
            guard_note = "Attic trust entry was not written to the user trust registry."
        else:
            effective_guard = "ready_pending_client_load"
            guard_note = (
                "Trust registered, client adapter verified on disk, and active model allowed; "
                "live client loading is reported separately (client_loader_verified)."
            )

        guard_activated = bool(
            final_status == "OK"
            and trust_registered
            and hooks_mode != "disabled"
            and (client_hooks_installed or preexisting_adapter_ok)
            and (hooks_verified if client_hooks_installed else True)
            and model_verified
        )
        guard_status: dict[str, Any] = {
            "trust_registered": trust_registered,
            "client_hooks_installed": client_hooks_installed,
            "preexisting_adapter_detected": preexisting_adapter_ok,
            "hooks_verified": hooks_verified,
            "model_verified": model_verified,
            "client_loader_verified": client_loader_verified,
            "effective": effective_guard,
            "note": guard_note,
        }

        # A37 W1: global-first adapter topology (ADDITIVE keys). Detection is
        # read-only and always surfaces; the migration step is consent-gated
        # (--migrate-adapters) and never runs on a dry run or an unverified
        # init (fail closed). Nothing is auto-deleted — quarantine only.
        post_topology = detect_installed_adapters(
            target_path if target_path.is_dir() else None,
            client_config_dir=client_config_dir,
        )
        adapter_topology = adapter_topology_view(post_topology)
        adapter_notices: list[dict[str, str]] = []
        if adapter_topology["duplicate_verdict"] == "DUPLICATE":
            adapter_notices.append(
                {
                    "code": "DUPLICATE_ADAPTERS",
                    "message": (
                        f"{adapter_topology['duplicate_reason']} "
                        "Consent-gated migration: re-run init with --migrate-adapters "
                        "(or update_attic.py apply --migrate-adapters) to quarantine "
                        "per-attic client copies; nothing is auto-deleted and ambiguous "
                        "topologies fail closed."
                    ),
                }
            )
        adapter_migration: dict[str, Any] | None = None
        if migrate_adapters:
            if final_status == "OK" and not dry_run:
                adapter_migration = migrate_duplicate_adapters(
                    target_path,
                    client_config_dir=client_config_dir,
                    consent=True,
                )
            else:
                adapter_migration = {
                    "status": (
                        "REFUSED_INIT_UNVERIFIED" if final_status != "OK" else "REFUSED_DRY_RUN"
                    ),
                    "reason": (
                        "consented adapter migration requires a verified OK init "
                        "and a non-dry run"
                    ),
                    "consent": True,
                    "moved": [],
                }

        # A37 W3: unified installation view (ADDITIVE key). Init's own probes
        # supply hooks / model_access / runtime_compatibility evidence;
        # endpoint_access is not evaluated by init -> honestly NOT_CHECKED.
        _init_probed: dict[str, Any] = {}
        if hooks_result.get("verified"):
            _init_probed["hooks"] = {
                "status": "OK",
                "evidence": "hooks installed and verified this run",
            }
        elif install_hooks and hooks_mode != "disabled":
            _init_probed["hooks"] = {
                "status": "ACTION_REQUIRED",
                "evidence": "hook installation did not verify",
            }
        else:
            _init_probed["hooks"] = {
                "status": "NOT_CHECKED",
                "evidence": "no hook installation requested this run",
            }
        if model_verified:
            _init_probed["model_access"] = {
                "status": "OK",
                "evidence": f"active session model {current_model!r} verified against the deployed access policy",
            }
        elif current_model:
            _init_probed["model_access"] = {
                "status": "ACTION_REQUIRED",
                "evidence": "active session model not verified under the deployed access policy",
            }
        else:
            _init_probed["model_access"] = {
                "status": "NOT_CHECKED",
                "evidence": "no active model declared (--current-model omitted)",
            }
        if not update_available:
            _init_probed["runtime_compatibility"] = {
                "status": "OK",
                "evidence": "deployed runtime matches the source package (no update available)",
            }
        else:
            _init_probed["runtime_compatibility"] = {
                "status": "ACTION_REQUIRED",
                "evidence": "update available for the deployed runtime",
            }
        installation = installation_view(
            target_path, package_source=repo_root, probed=_init_probed
        )

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        report_rel = f"{ATTIC_DIR}/reports/init-{stamp}.json"
        report_payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "report_type": "init",
            "generated_at": now_iso,
            "status": final_status,
            "mode": "init" if state_before == "NONE" else "reinit",
            "harness": harness_name,
            "state_before": state_before,
            "state_after": state_after,
            "created": created_files,
            "updated": updated_files,
            "skipped": skipped_existing,
            "warnings": list(after.get("issues", [])),  # type: ignore[arg-type]
            "hooks": hooks_result,
            "trust_registered": trust_registered,
            "guard_activated": guard_activated,
            "guard_status": guard_status,
            "update_available": update_available,
            "nonempty_target_confirmed": bool(nonempty_confirmed),
            "adapter_topology": adapter_topology,
            "adapter_notices": adapter_notices,
            "installation_view": installation,
            **(write_log or {}),
        }
        if failure_reasons:
            report_payload["reason"] = "; ".join(failure_reasons)
            report_payload["next_step"] = "; ".join(next_steps)
        if update_hint:
            report_payload["update_hint"] = update_hint
        if trust_note:
            report_payload["trust_note"] = trust_note
        if adapter_migration is not None:
            report_payload["adapter_migration"] = adapter_migration

        atomic_write_text(
            target_path / report_rel,
            json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n",
        )

        result: dict[str, object] = {
            "status": final_status,
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "state_after": state_after,
            "created_files": created_files,
            "updated_files": updated_files,
            "skipped_existing": skipped_existing,
            "hooks": hooks_result,
            "trust_registered": trust_registered,
            "guard_activated": guard_activated,
            "guard_status": guard_status,
            "session_compatibility": session_compatibility,
            "detected_adapters": detected_adapters,
            "update_available": update_available,
            "report_path": report_rel,
            "adapter_topology": adapter_topology,
            "adapter_notices": adapter_notices,
            "installation_view": installation,
            "rc": final_rc,
        }
        if update_hint:
            result["update_hint"] = update_hint
        if trust_note:
            result["trust_note"] = trust_note
        if adapter_migration is not None:
            result["adapter_migration"] = adapter_migration
        # A45-W2: the init-time mode choice is disclosed honestly — applied
        # only when the book's work.md was freshly deployed this run.
        result["maintenance_mode_applied"] = bool(
            work_content_override is not None and "policies/work.md" in created_files
        )
        if work_content_override is not None and not result["maintenance_mode_applied"]:
            result["maintenance_mode_note"] = (
                "explicit maintenance mode not applied: policies/work.md already "
                "exists — existing books are never rewritten at re-init; switch "
                "modes exclusively via tune-attic (preview + rollback)"
            )
        if failure_reasons:
            result["reason"] = "; ".join(failure_reasons)
            result["next_step"] = "; ".join(next_steps)
            result["warnings"] = list(after.get("issues", []))  # type: ignore[arg-type]
        return result
    except Exception as exc:  # noqa: BLE001 — transactional rollback on interrupted fresh init
        if track_fresh:
            rb = _rollback_fresh_init(target_path, created_files, created_hashes, created_dirs)
            return {
                "status": "INIT_ROLLED_BACK",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "error": str(exc),
                "reason": f"initialization interrupted ({exc}); newly created files were rolled back safely",
                "rollback": rb,
                "next_step": "resolve the reported error and re-run init_attic on this folder",
                "rc": 1,
            }
        raise


def init_workspace(
    target: Path,
    *,
    harness: str | None = None,
    probe_host: bool = False,
    dry_run: bool = False,
    force_foreign: bool = False,
    nonempty_consent: bool = False,
    allow_nested: bool = False,
    source_repo: Path | None = None,
    access_profile: str = DEFAULT_ACCESS_PROFILE,
    allowed_models: list[str] | None = None,
    allowed_endpoints: list[str] | None = None,
    install_hooks: bool = False,
    hooks_mode: str = "optional",
    red_policy: str = "ask",
    maintenance_mode: str | None = None,
    register_trust: bool = True,
    current_model: str | None = None,
    current_endpoint: str | None = None,
    allow_incompatible_model: bool = False,
    client_config_dir: Path | None = None,
    migrate_adapters: bool = False,
    write_log: dict[str, object] | None = None,
    write_confirm: bool | None = None,
    _fail_stage: str | None = None,
) -> dict[str, object]:
    """Initialize or idempotently register a harness on a meta-pc-corp attic workspace.

    - Fresh init serializes under ``init_target_lock`` (external OS-temp lock:
      zero traces in ``target`` on refusal or dry-run) and re-checks target
      preconditions inside the lock (W2 #7).
    - Re-init of an initialized workspace serializes under ``attic_lock`` too,
      preserves existing runtime files and policies without silent updates
      (W2 #8), and enforces the Write-Policy gate inside the lock when
      ``write_confirm`` is supplied.
    - Deploys the full autonomous runtime (``.attic/scripts/``, ``skills/``,
      ``hooks/``, ``adapters/``, ``manifest.json``) before binding hooks (W3).
    - A45-W2: ``maintenance_mode`` carries the init-time Maintenance Mode
      question — FLAG form by design (the --red-policy non-interactive
      JSON-contract precedent; the verbatim operator question lives in the
      init-attic skill, the flag carries the answer). Applied ONLY on a fresh
      deploy (the template-copy loop never overwrites an existing file, so a
      re-init can NEVER rewrite a book's policy); the choice is disclosed
      honestly via ``maintenance_mode_applied`` / ``maintenance_mode_note``.
      Absent -> the template default (manual); invalid values fail closed
      with an ERROR dict before any write.
    - Verifies post-init state and never emits an unconditional ``OK`` (W5 #3).
    """
    target_path = Path(target).resolve()
    harness_name = harness.strip() if isinstance(harness, str) and harness.strip() else None

    if hooks_mode not in VALID_HOOKS_MODES:
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "error": f"unknown hooks_mode: {hooks_mode!r} (valid: {', '.join(VALID_HOOKS_MODES)})",
            "rc": 2,
        }

    # A45-W2: fail closed on an unknown maintenance mode BEFORE any workspace
    # write (house style: ERROR dict — same convention as hooks_mode / access
    # profile; the CLI argparse choices guard the flag surface separately).
    if maintenance_mode is not None:
        from scripts._workpolicy import VALID_MAINTENANCE_MODES

        if maintenance_mode not in VALID_MAINTENANCE_MODES:
            return {
                "status": "ERROR",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "error": (
                    f"unknown maintenance_mode: {maintenance_mode!r} "
                    "(valid: manual, automatic)"
                ),
                "rc": 2,
            }

    # Fail closed on unknown access profiles BEFORE any workspace write.
    try:
        get_access_profile(access_profile)
    except ValueError as exc:
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "error": str(exc),
            "rc": 2,
        }

    if target_path.exists() and not target_path.is_dir():
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "error": f"target exists and is not a directory: {target_path.as_posix()}",
            "rc": 2,
        }

    # Pre-lock read-only validation (fast fail without creating lock state on dry-run/refusal)
    state_before, _before, nonempty_confirmed, refusal = _validate_target_preconditions(
        target_path,
        harness_name=harness_name,
        force_foreign=force_foreign,
        nonempty_consent=nonempty_consent,
        allow_nested=allow_nested,
    )
    if refusal is not None:
        return refusal

    repo_root = (
        Path(source_repo).resolve()
        if source_repo is not None
        else Path(__file__).resolve().parents[1]
    )
    templates_dir = repo_root / "templates"

    allow_self_refresh = (
        source_repo is None
        and state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS")
        and repo_root == (target_path / ATTIC_DIR).resolve()
    )
    if not templates_dir.is_dir() and not allow_self_refresh:
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "error": f"templates directory not found in source_repo: {templates_dir.as_posix()}",
            "rc": 2,
        }

    access_content_override: str | None = None
    access_src = templates_dir / "policies" / "access.md"
    if templates_dir.is_dir() and access_src.is_file():
        try:
            access_content_override = _render_access_policy(
                access_src.read_text(encoding="utf-8").replace("\r\n", "\n"),
                access_profile,
                extra_models=allowed_models,
                extra_endpoints=allowed_endpoints,
            )
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return {
                "status": "ERROR",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "error": f"cannot render access profile {access_profile!r}: {exc}",
                "rc": 2,
            }

    # A45-W2: the explicit Maintenance Mode choice rides the SAME deploy-time
    # content-override mechanism as the access profile — applied only when the
    # book's work.md is freshly created this run (existing books are never
    # rewritten; the skip is disclosed in the result).
    work_content_override: str | None = None
    if maintenance_mode is not None:
        work_src = templates_dir / "policies" / "work.md"
        if templates_dir.is_dir() and work_src.is_file():
            try:
                work_content_override = _render_work_policy_mode(
                    work_src.read_text(encoding="utf-8"), maintenance_mode
                )
            except (OSError, UnicodeDecodeError):
                work_content_override = None  # honest fallback: template default (manual)

    detected_adapters = detect_installed_adapters(
        target_path if target_path.is_dir() else None,
        client_config_dir=client_config_dir,
    )
    existing_access = (
        target_path / "policies" / "access.md"
        if state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS")
        and (target_path / "policies" / "access.md").is_file()
        else None
    )
    session_compat = preflight_session_compatibility(
        access_profile=access_profile,
        harness_name=harness_name,
        extra_models=allowed_models,
        extra_endpoints=allowed_endpoints,
        current_model=current_model,
        current_endpoint=current_endpoint,
        existing_access_path=existing_access,
    )
    if not dry_run and not session_compat["compatible"] and not allow_incompatible_model:
        flags_hint = " ".join(session_compat.get("suggested_flags", []))
        step = (
            f"ask the operator to confirm adding the active model/endpoint ({flags_hint}) "
            "or select a compatible model before initializing; do NOT hand-edit policies/access.md with sed"
            if flags_hint
            else "ask the operator to align the active harness/model with policies/access.md "
            "(for an existing attic, use .attic/scripts/manage_policy.py) before retrying"
        )
        return {
            "status": "REFUSED_MODEL_INCOMPATIBLE",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "trust_registered": False,
            "guard_activated": False,
            "session_compatibility": session_compat,
            "detected_adapters": detected_adapters,
            "reason": (
                "active session is incompatible with the planned/existing access policy "
                f"(refusing BEFORE writing files to prevent self-lockout): {session_compat['reason']}"
            ),
            "next_step": step,
            "rc": 1,
        }

    if dry_run:
        return _init_write_phase_inner(
            target_path,
            harness_name=harness_name,
            repo_root=repo_root,
            templates_dir=templates_dir,
            access_content_override=access_content_override,
            work_content_override=work_content_override,
            state_before=state_before,
            dry_run=True,
            probe_host=probe_host,
            nonempty_confirmed=nonempty_confirmed,
            write_log=write_log,
            write_confirm=write_confirm,
            install_hooks=install_hooks,
            hooks_mode=hooks_mode,
            red_policy=red_policy,
            register_trust=register_trust,
            current_model=current_model,
            current_endpoint=current_endpoint,
            allow_incompatible_model=allow_incompatible_model,
            client_config_dir=client_config_dir,
            session_compatibility=session_compat,
            detected_adapters=detected_adapters,
            migrate_adapters=migrate_adapters,
        )

    # Serialize ALL mutating init/re-init runs under the external target lock
    # (zero trace inside target before writes), then also engage attic_lock if
    # .attic/ already exists (serializes against concurrent attic mutators).
    with init_target_lock(target_path):
        # W2 #7: re-check preconditions INSIDE the lock before any write!
        state_locked, _before_locked, nonempty_locked, refusal_locked = _validate_target_preconditions(
            target_path,
            harness_name=harness_name,
            force_foreign=force_foreign,
            nonempty_consent=nonempty_consent,
            allow_nested=allow_nested,
        )
        if refusal_locked is not None:
            return refusal_locked

        if (target_path / ATTIC_DIR).is_dir():
            with attic_lock(target_path):
                return _init_write_phase_inner(
                    target_path,
                    harness_name=harness_name,
                    repo_root=repo_root,
                    templates_dir=templates_dir,
                    access_content_override=access_content_override,
            work_content_override=work_content_override,
                    state_before=state_locked,
                    dry_run=False,
                    probe_host=probe_host,
                    nonempty_confirmed=nonempty_locked,
                    write_log=write_log,
                    write_confirm=write_confirm,
                    install_hooks=install_hooks,
                    hooks_mode=hooks_mode,
                    red_policy=red_policy,
                    register_trust=register_trust,
                    current_model=current_model,
                    current_endpoint=current_endpoint,
                    allow_incompatible_model=allow_incompatible_model,
                    client_config_dir=client_config_dir,
                    session_compatibility=session_compat,
                    detected_adapters=detected_adapters,
                    migrate_adapters=migrate_adapters,
                    _fail_stage=_fail_stage,
                )

        return _init_write_phase_inner(
            target_path,
            harness_name=harness_name,
            repo_root=repo_root,
            templates_dir=templates_dir,
            access_content_override=access_content_override,
            work_content_override=work_content_override,
            state_before=state_locked,
            dry_run=False,
            probe_host=probe_host,
            nonempty_confirmed=nonempty_locked,
            write_log=write_log,
            write_confirm=write_confirm,
            install_hooks=install_hooks,
            hooks_mode=hooks_mode,
            red_policy=red_policy,
            register_trust=register_trust,
            current_model=current_model,
            current_endpoint=current_endpoint,
            allow_incompatible_model=allow_incompatible_model,
            client_config_dir=client_config_dir,
            session_compatibility=session_compat,
            detected_adapters=detected_adapters,
            migrate_adapters=migrate_adapters,
            _fail_stage=_fail_stage,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="init_attic",
        description="Non-destructive transactional initializer for meta-pc-corp attic workspaces.",
    )
    parser.add_argument("--target", default=".", help="Target workspace directory (default: .)")
    parser.add_argument(
        "--harness",
        default=None,
        help="Harness identifier — registered ONLY when explicitly passed "
        "(absent -> nothing is registered; generic never sticks on re-runs)",
    )
    parser.add_argument(
        "--confirm-nonempty",
        action="store_true",
        help="Explicit consent to deploy into a NON-EMPTY target without attic markers",
    )
    parser.add_argument(
        "--migrate-adapters",
        action="store_true",
        help="A37 W1: consent to the managed duplicate-adapter migration — "
        "quarantines per-attic client copies under .attic/runtime/deprecated-adapters "
        "when a managed v2 global adapter is canonical (never deletes; foreign copies "
        "and ambiguous topologies fail closed)",
    )
    parser.add_argument(
        "--allow-nested",
        action="store_true",
        help="Explicit consent to initialize an attic inside a subdirectory of an existing attic",
    )
    parser.add_argument(
        "--probe-host",
        action="store_true",
        help="Generate/refresh knowledge/environment/host-profile.md from local workstation probe",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show planned actions without performing any filesystem writes",
    )
    parser.add_argument(
        "--force-foreign",
        action="store_true",
        help="Allow initialization alongside foreign workspace markers without overwriting them",
    )
    parser.add_argument(
        "--access-profile",
        default=DEFAULT_ACCESS_PROFILE,
        choices=list(VALID_ACCESS_PROFILES),
        help=f"Access policy profile deployed to policies/access.md (default: {DEFAULT_ACCESS_PROFILE})",
    )
    parser.add_argument(
        "--allow-model",
        action="append",
        default=None,
        help="Explicitly agreed model pattern to include in initial policies/access.md (repeatable; bare '*' refused)",
    )
    parser.add_argument(
        "--allow-endpoint",
        action="append",
        default=None,
        help="Explicitly agreed endpoint URL/pattern to include in initial policies/access.md (repeatable; bare '*' refused)",
    )
    parser.add_argument(
        "--current-model",
        default=None,
        help="Active session model identifier — preflighted against planned policy BEFORE writing files to prevent self-lockout",
    )
    parser.add_argument(
        "--current-endpoint",
        default=None,
        help="Active session endpoint URL — preflighted against planned policy BEFORE writing files",
    )
    parser.add_argument(
        "--client-config-dir",
        default=None,
        help="Optional client config directory (e.g. OpenCode) for read-only installed-adapter detection",
    )
    parser.add_argument(
        "--allow-incompatible-model",
        action="store_true",
        help="Explicitly override preflight REFUSED_MODEL_INCOMPATIBLE when initializing for a different future model",
    )
    parser.add_argument(
        "--install-hooks",
        action="store_true",
        help="Install and verify hooks for the selected --harness AFTER creating the attic structure",
    )
    parser.add_argument(
        "--hooks-mode",
        default="optional",
        choices=list(VALID_HOOKS_MODES),
        help="Hook enforcement posture: optional (default), required, or disabled",
    )
    parser.add_argument(
        "--red-policy",
        default="ask",
        choices=("ask", "force_ask", "deny"),
        help="Red-Zone hook policy when --install-hooks is passed (default: ask)",
    )
    parser.add_argument(
        "--maintenance-mode",
        default=None,
        choices=("manual", "automatic"),
        help="Maintenance Mode written on a FRESH init (absent -> template "
             "default manual; existing books are never rewritten — switch "
             "modes exclusively via tune-attic)",
    )
    parser.add_argument(
        "--no-trust-register",
        action="store_true",
        help="Skip registering the initialized attic in the user-profile trust registry",
    )
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization for re-initializing an initialized workspace under `Write Policy: deny`",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    write_log: dict[str, object] = {}
    if not args.dry_run:
        target_res = Path(args.target).resolve()
        if target_res.is_dir():
            state_before = str(inspect_workspace(target_res, harness=args.harness)["state"])
            if state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS"):
                auth = authorize_write(target_res, confirm=bool(args.confirm_write))
                if not auth["allowed"]:
                    refusal = auth["refusal"]
                    if args.json:
                        print(json.dumps({**refusal, "rc": 1}, indent=2, ensure_ascii=False))
                    else:
                        sys.stderr.write(f"[REFUSED_WRITE_POLICY] {refusal['reason']}\n")
                    return 1
                write_log = write_log_fragment(auth)

    try:
        result = init_workspace(
            Path(args.target),
            harness=args.harness,
            probe_host=bool(args.probe_host),
            dry_run=bool(args.dry_run),
            force_foreign=bool(args.force_foreign),
            nonempty_consent=bool(args.confirm_nonempty),
            allow_nested=bool(args.allow_nested),
            access_profile=args.access_profile,
            allowed_models=args.allow_model,
            allowed_endpoints=args.allow_endpoint,
            install_hooks=bool(args.install_hooks),
            hooks_mode=args.hooks_mode,
            red_policy=args.red_policy,
            maintenance_mode=args.maintenance_mode,
            register_trust=not bool(args.no_trust_register),
            current_model=args.current_model,
            current_endpoint=args.current_endpoint,
            allow_incompatible_model=bool(args.allow_incompatible_model),
            client_config_dir=Path(args.client_config_dir) if args.client_config_dir else None,
            migrate_adapters=bool(args.migrate_adapters),
            write_log=write_log or None,
            write_confirm=bool(args.confirm_write),
        )
        if str(result.get("status")) == "OK":
            result.update(write_log)
    except OSError as exc:
        result = {
            "status": "ERROR",
            "target": Path(args.target).resolve().as_posix(),
            "error": str(exc),
            "rc": 2,
        }

    status = str(result.get("status", "ERROR"))
    if status in ("OK", "DRY_RUN"):
        rc = 0
    elif status in (
        "REFUSED_FOREIGN_WORKSPACE",
        "REFUSED_NONEMPTY_TARGET",
        "REFUSED_NESTED_ATTIC",
        "REFUSED_MODEL_INCOMPATIBLE",
        "REFUSED_WRITE_POLICY",
        "INCOMPLETE_INIT",
        "INIT_ROLLED_BACK",
    ):
        rc = 1
    else:
        rc = 2

    if args.json:
        if (status.startswith("REFUSED") or status in ("INCOMPLETE_INIT", "INIT_ROLLED_BACK")) and isinstance(
            result.get("rc"), int
        ):
            payload = dict(result)
        else:
            payload = {**result, "rc": rc}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        if status == "DRY_RUN":
            print(f"[INIT-DRY-RUN] target={result['target']} state_before={result['state_before']}")
            for action in result.get("planned_actions", []):  # type: ignore[attr-defined]
                print(f"  plan: {action}")
        elif status == "OK":
            print(
                f"[INIT] status=OK target={result['target']} "
                f"{result['state_before']}->{result['state_after']} "
                f"created={len(result['created_files'])} "  # type: ignore[arg-type]
                f"updated={len(result['updated_files'])} "  # type: ignore[arg-type]
                f"skipped={len(result['skipped_existing'])} "  # type: ignore[arg-type]
                f"report={result['report_path']}"
            )
            if result.get("update_hint"):
                print(f"  note: {result['update_hint']}")
        else:
            msg = result.get("reason") or result.get("error") or status
            sys.stderr.write(f"[INIT-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
