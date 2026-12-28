"""A37-W3: unified installation view shared by verify / inspect / init / update.

One schema so all four tools "understand" the install state identically:
Package / Global adapter / Workspace runtime / Trust / Model access /
Endpoint access / Hooks / Duplicate adapters / Runtime compatibility + Overall
(auditor W3, packet h-0a8df5ee2ba2).

Honesty rules:
  * Overall READY only with evidence that the WHOLE chain works;
  * any component not probed in the current invocation = NOT_CHECKED (honest),
    never a silent OK;
  * an OK-claimed component WITHOUT evidence is demoted to NOT_CHECKED
    (fail-closed);
  * refusals stay fail-closed (any REFUSED_* component -> overall REFUSED).

The helper performs its own READ-ONLY probes (deployed manifest, attic markers,
trust registry, adapter topology via ``detect_installed_adapters``); the calling
tool supplies the components only IT can probe (hooks, model_access,
endpoint_access, runtime_compatibility — and any component its own gates
refused) via ``probed``. Components neither side probed stay NOT_CHECKED.

Zero dependencies (stdlib only); never writes; never executes inspected code.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

try:
    from scripts._common import ATTIC_DIR
    from scripts._delivery import (
        adapter_topology_view,
        detect_installed_adapters,
        trust_status,
    )
except ImportError:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR
    from scripts._delivery import (
        adapter_topology_view,
        detect_installed_adapters,
        trust_status,
    )

COMPONENT_KEYS = (
    "package",
    "global_adapter",
    "workspace_runtime",
    "trust",
    "model_access",
    "endpoint_access",
    "hooks",
    "duplicate_adapters",
    "runtime_compatibility",
)
TOOL_SUPPLIED_KEYS = (
    "hooks",
    "model_access",
    "endpoint_access",
    "runtime_compatibility",
)
NOT_CHECKED_EVIDENCE = "not probed in this invocation"
OVERALL_READY = "READY"
OVERALL_ACTION_REQUIRED = "ACTION_REQUIRED"
OVERALL_NOT_CHECKED = "NOT_CHECKED"
OVERALL_REFUSED = "REFUSED"
INSTALLATION_VIEW_SCHEMA = "installation-view/1"


def is_valid_status(status: Any) -> bool:
    """Strict status vocabulary: OK / ACTION_REQUIRED / NOT_CHECKED / REFUSED_*."""
    if not isinstance(status, str):
        return False
    if status in ("OK", "ACTION_REQUIRED", "NOT_CHECKED"):
        return True
    return status.startswith("REFUSED_") and len(status) > len("REFUSED_")


def component(status: str, evidence: str | None = None, **detail: Any) -> dict[str, Any]:
    """One installation-view component: honest status + what was ACTUALLY probed."""
    if not is_valid_status(status):
        raise ValueError(f"invalid installation-view component status {status!r}")
    comp: dict[str, Any] = {"status": status, "evidence": evidence}
    comp.update(detail)
    return comp


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _package_component(target_res: Path | None, package_source: Path | None) -> dict[str, Any]:
    """Package: deployed manifest first, then the source package metadata."""
    if target_res is not None:
        manifest = _read_json(target_res / ATTIC_DIR / "manifest.json")
        if manifest is not None:
            version = manifest.get("package_version")
            build = manifest.get("build_id")
            if version or build:
                return component(
                    "OK",
                    f"deployed manifest probed: version={version} build_id={build}",
                )
    if package_source is not None:
        meta = _read_json(Path(package_source) / "plugin.json")
        if meta is not None and meta.get("version"):
            return component("OK", f"source package probed: version={meta.get('version')}")
    return component("NOT_CHECKED", "probed: no deployed manifest and no source package metadata")


def _workspace_runtime_component(target_res: Path | None) -> dict[str, Any]:
    """Workspace runtime: attic markers present at the target."""
    if (
        target_res is not None
        and (target_res / ATTIC_DIR / "attic.json").is_file()
        and (target_res / "policies" / "boundaries.md").is_file()
    ):
        return component("OK", "attic markers present (.attic/attic.json + policies/boundaries.md)")
    return component("NOT_CHECKED", "probed: no attic markers at target (not an attic workspace)")


def _trust_component(target_res: Path | None) -> dict[str, Any]:
    """Trust: the user-profile trust registry entry for this target."""
    if target_res is None:
        return component("NOT_CHECKED", NOT_CHECKED_EVIDENCE)
    try:
        status = trust_status(target_res)
    except Exception:  # defensive: a diagnostic helper must never crash a tool
        return component("NOT_CHECKED", "probed: trust registry unreadable")
    registry = status.get("registry")
    if status.get("registered"):
        return component("OK", f"trust registry {registry}: registered for this target")
    return component("ACTION_REQUIRED", f"trust registry {registry}: not registered for this target")


def _adapter_components(
    target_res: Path | None,
    client_config_dir: Path | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Global adapter + duplicate adapters from the read-only detect scan."""
    try:
        detected = detect_installed_adapters(target_res, client_config_dir=client_config_dir)
        view = adapter_topology_view(detected)
    except Exception:  # defensive: scan failure is honest NOT_CHECKED, never a guess
        failed = component("NOT_CHECKED", "probed: read-only adapter scan failed")
        return dict(failed), dict(failed)
    copies = list(view["adapter_copies"])
    managed_v2_globals = [
        c for c in copies
        if c["scope"] == "global"
        and c["managed_by_meta_pc_corp"]
        and c["v2_compatible"]
        and not c["legacy_bridge"]
    ]
    other_globals = [c for c in copies if c["scope"] == "global" and c not in managed_v2_globals]
    if managed_v2_globals:
        global_adapter = component(
            "OK",
            "managed v2 global client copy: "
            + ", ".join(str(c["path"]) for c in managed_v2_globals),
        )
    elif other_globals:
        global_adapter = component(
            "ACTION_REQUIRED",
            "global client copy present but unmanaged/legacy: "
            + ", ".join(str(c["path"]) for c in other_globals),
        )
    else:
        global_adapter = component(
            "OK", "no global client copy installed (local-only install is valid)"
        )
    verdict = view["duplicate_verdict"]
    if verdict == "DUPLICATE":
        duplicate = component("ACTION_REQUIRED", str(view["duplicate_reason"]))
    elif verdict in ("NONE", "SINGLE"):
        duplicate = component(
            "OK",
            f"duplicate_verdict={verdict}; canonical_scope={view['canonical_scope']}",
        )
    else:
        duplicate = component("NOT_CHECKED", "probed: adapter scan produced no verdict")
    return global_adapter, duplicate


def installation_view(
    target_root: Path | str | None,
    *,
    package_source: Path | str | None = None,
    client_config_dir: Path | str | None = None,
    probed: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the unified installation view for ONE invocation.

    ``probed`` carries the components the calling tool actually probed this
    invocation (``{"hooks": {"status": "OK", "evidence": "..."}, ...}``).
    Unknown component keys or invalid statuses raise ValueError (schema
    strictness); an OK claim without evidence is demoted to NOT_CHECKED
    (fail-closed honesty). Every component absent from both the helper probes
    and ``probed`` stays NOT_CHECKED — never a silent OK.
    """
    target_res = Path(target_root).resolve() if target_root is not None else None
    pkg_src = Path(package_source).resolve() if package_source is not None else None
    cfg_dir = Path(client_config_dir).resolve() if client_config_dir is not None else None

    components: dict[str, dict[str, Any]] = {
        "package": _package_component(target_res, pkg_src),
        "workspace_runtime": _workspace_runtime_component(target_res),
        "trust": _trust_component(target_res),
    }
    global_adapter, duplicate_adapters = _adapter_components(target_res, cfg_dir)
    components["global_adapter"] = global_adapter
    components["duplicate_adapters"] = duplicate_adapters

    for key, spec in dict(probed or {}).items():
        if key not in COMPONENT_KEYS:
            raise ValueError(f"unknown installation-view component {key!r}")
        if not isinstance(spec, Mapping):
            raise ValueError(f"component {key!r} spec must be a mapping")
        status = spec.get("status")
        if not is_valid_status(status):
            raise ValueError(f"invalid status for component {key!r}: {status!r}")
        evidence = spec.get("evidence")
        if status == "OK" and not (isinstance(evidence, str) and evidence.strip()):
            components[key] = component(
                "NOT_CHECKED",
                "claimed OK without evidence — demoted (fail-closed honesty)",
            )
            continue
        comp = component(status, evidence if isinstance(evidence, str) else None)
        for detail_key, detail_value in spec.items():
            if detail_key not in ("status", "evidence"):
                comp[detail_key] = detail_value
        components[key] = comp

    for key in COMPONENT_KEYS:
        components.setdefault(key, component("NOT_CHECKED", NOT_CHECKED_EVIDENCE))

    statuses = {key: components[key]["status"] for key in COMPONENT_KEYS}
    refused = [key for key in COMPONENT_KEYS if statuses[key].startswith("REFUSED")]
    action_required = [key for key in COMPONENT_KEYS if statuses[key] == "ACTION_REQUIRED"]
    not_checked = [key for key in COMPONENT_KEYS if statuses[key] == "NOT_CHECKED"]

    if refused:
        overall = OVERALL_REFUSED
    elif all(statuses[key] == "OK" for key in COMPONENT_KEYS):
        overall = OVERALL_READY
    elif len(not_checked) == len(COMPONENT_KEYS):
        overall = OVERALL_NOT_CHECKED
    else:
        overall = OVERALL_ACTION_REQUIRED

    return {
        "schema": INSTALLATION_VIEW_SCHEMA,
        "components": {key: components[key] for key in COMPONENT_KEYS},
        "overall": overall,
        "not_checked_components": not_checked,
        "action_required_components": action_required,
        "refused_components": refused,
    }


__all__ = [
    "COMPONENT_KEYS",
    "INSTALLATION_VIEW_SCHEMA",
    "NOT_CHECKED_EVIDENCE",
    "TOOL_SUPPLIED_KEYS",
    "component",
    "installation_view",
    "is_valid_status",
]