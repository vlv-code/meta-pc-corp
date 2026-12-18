#!/usr/bin/env python3
"""
Multi-Harness Identity Engine & Registry Validator.
Zero-dependency utility (pure Python 3.10+ standard library).
Validates .agents/meta-project.json registry, actor_id bindings, and profile synchronization.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

try:  # shared helpers (ADR #22): package-style import (tests: from
    # scripts.verify_identity import ...)
    from scripts._common import (
        VALID_COLLABORATION_MODELS,
        VALID_DELEGATION_LEVELS,
        VALID_DEPLOYMENT_MODES,
        VALID_DISPATCHER_BINDINGS,
        VALID_INTERACTION_MODES,
        VALID_SCENARIO_PROFILES,
        VALID_SUBAGENT_POLICIES,
        VALID_HANDOFF_RELAY_POLICIES,
        VALID_VERIFICATION_POLICIES,
        _error_envelope,
        detect_host_harness,
    )
except ImportError:  # direct script execution: python scripts/verify_identity.py
    from _common import (
        VALID_COLLABORATION_MODELS,
        VALID_DELEGATION_LEVELS,
        VALID_DEPLOYMENT_MODES,
        VALID_DISPATCHER_BINDINGS,
        VALID_INTERACTION_MODES,
        VALID_SCENARIO_PROFILES,
        VALID_SUBAGENT_POLICIES,
        VALID_HANDOFF_RELAY_POLICIES,
        VALID_VERIFICATION_POLICIES,
        _error_envelope,
        detect_host_harness,
    )

DEFAULT_REGISTRY_REL = Path(".agents/meta-project.json")

# Supported registry schema major.minor pairs (patch component is ignored:
# patch releases are backwards compatible).
SUPPORTED_REGISTRY_SCHEMA_VERSIONS = ("1.0", "1.1")

# Lifecycle states for installations and role bindings. Admission to perform
# runtime actions additionally requires 'active' on BOTH the binding and its
# installation (see evaluate_actor_admission).
VALID_INSTALLATION_STATUSES = {"planned", "active", "disabled", "archived"}
VALID_BINDING_STATUSES = {"planned", "active", "disabled", "archived"}

# Wave J: optional per-installation `orchestration` block (agent-intake-
# dispatcher runtime binding). The declaration is ADDITIVE under registry
# schema 1.1.0 — the schema version is NOT bumped. An absent block or an
# explicit null means "not declared" (equivalent to standalone).
# VALID_DISPATCHER_BINDINGS is imported from scripts._common (single source
# of truth, shared with the Wave S init-report recommendation). Wave U adds
# the optional interaction_mode of the same block; VALID_INTERACTION_MODES
# is single-sourced there too.
ORCHESTRATION_FIELDS = ("native_orchestrator", "dispatcher_binding", "interaction_mode")


def validate_orchestration_block(inst_id: str, block: Any) -> List[str]:
    """
    Validates the optional installation `orchestration` block (Wave J):

        "orchestration": {
            "native_orchestrator": true,            # JSON boolean, optional
            "dispatcher_binding": "orchestrator-hosted",  # optional
            "interaction_mode": "route"             # optional (Wave U)
        }

    - native_orchestrator: the operator's declaration that this
      installation's harness provides a native orchestrator agent
      (availability CANNOT be detected from the environment — 2026-11-23
      live evidence: an orchestrator session and a subagent session expose
      identical environments, yet only the orchestrator can launch
      subagents).
    - dispatcher_binding: how the agent-intake-dispatcher role is bound at
      runtime; absent means "standalone".
    - interaction_mode: route or chain; absent means "route". Whether a
      declared chain can actually run on this installation is resolved by
      `resolve_interaction_mode`, not refused here.
    - "orchestrator-hosted" requires native_orchestrator = true in the same
      block (the dispatcher cannot be hosted by a harness without one).

    Returns a list of error messages (empty when the block is valid).
    """
    errors: List[str] = []
    if not isinstance(block, dict):
        return [f"Installation '{inst_id}' orchestration must be an object"]
    unknown = sorted(set(block) - set(ORCHESTRATION_FIELDS))
    if unknown:
        errors.append(
            f"Installation '{inst_id}' orchestration carries unsupported "
            f"fields: {', '.join(sorted(unknown))} "
            f"(allowed: {', '.join(ORCHESTRATION_FIELDS)})"
        )
    native = block.get("native_orchestrator")
    if "native_orchestrator" in block and type(native) is not bool:
        errors.append(
            f"Installation '{inst_id}' orchestration.native_orchestrator "
            f"must be a boolean (true/false), got {native!r}"
        )
    binding = block.get("dispatcher_binding")
    if "dispatcher_binding" in block and binding not in VALID_DISPATCHER_BINDINGS:
        errors.append(
            f"Installation '{inst_id}' orchestration.dispatcher_binding "
            f"{binding!r} is unsupported (allowed: standalone, "
            "orchestrator-hosted)"
        )
    if binding == "orchestrator-hosted" and block.get("native_orchestrator") is not True:
        errors.append(
            f"Installation '{inst_id}' orchestration.dispatcher_binding "
            "'orchestrator-hosted' requires native_orchestrator = true"
        )
    mode = block.get("interaction_mode")
    if "interaction_mode" in block and mode not in VALID_INTERACTION_MODES:
        errors.append(
            f"Installation '{inst_id}' orchestration.interaction_mode "
            f"{mode!r} is unsupported (allowed: {', '.join(VALID_INTERACTION_MODES)})"
        )
    return errors


def validate_schema_version(value: Any) -> List[str]:
    """Validates the registry schema_version value (audit §3: the actually
    supported version must be enforced, not mere field presence)."""
    raw = str(value or "").strip()
    if not raw:
        return ["Missing required field 'schema_version' in registry"]
    parts = raw.split(".")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return [
            f"Invalid schema_version '{raw}': expected '<major>.<minor>[.<patch>]'"
            " with numeric components"
        ]
    major_minor = f"{parts[0]}.{parts[1]}"
    if major_minor not in SUPPORTED_REGISTRY_SCHEMA_VERSIONS:
        return [
            f"Unsupported schema_version '{raw}'. Supported major.minor pairs: "
            f"{list(SUPPORTED_REGISTRY_SCHEMA_VERSIONS)}"
        ]
    return []


def evaluate_actor_admission(
    registry: Dict[str, Any], binding: Dict[str, Any]
) -> Optional[str]:
    """
    Separate admission control (audit §3): a located binding authorizes
    runtime actions only when the binding AND its installation are 'active'.
    Looking up a planned entry remains legitimate for inspection purposes;
    this function decides whether the actor may ACT under that identity.
    Returns None when admitted, otherwise a human-readable denial reason.
    """
    inst_id = binding.get("installation_id")
    inst_info = (registry.get("installations") or {}).get(inst_id) or {}
    binding_status = binding.get("status")
    inst_status = inst_info.get("status")
    if binding_status != "active" or inst_status != "active":
        return (
            f"Identity not admitted: binding status is '{binding_status}' "
            f"and installation '{inst_id}' status is '{inst_status}'. Runtime "
            f"authorization requires an 'active' binding on an 'active' "
            f"installation (lookup succeeded; admission denied)."
        )
    return None


def validate_scenario_section(scenario: Any) -> List[str]:
    """Validates structure and enums of the optional scenario section."""
    errors: List[str] = []
    if scenario is None:
        return errors

    if not isinstance(scenario, dict):
        return ["Field 'scenario' must be a dictionary in registry"]

    profile = scenario.get("profile")
    if not profile:
        errors.append("Field 'scenario' missing required key 'profile'")
    elif profile not in VALID_SCENARIO_PROFILES:
        errors.append(
            f"Invalid scenario profile '{profile}'. Allowed: {sorted(list(VALID_SCENARIO_PROFILES))}"
        )

    dep_mode = scenario.get("deployment_mode")
    if dep_mode and dep_mode not in VALID_DEPLOYMENT_MODES:
        errors.append(
            f"Invalid scenario deployment_mode '{dep_mode}'. Allowed: {sorted(list(VALID_DEPLOYMENT_MODES))}"
        )

    collab = scenario.get("collaboration_model")
    if collab and collab not in VALID_COLLABORATION_MODELS:
        errors.append(
            f"Invalid scenario collaboration_model '{collab}'. Allowed: {sorted(list(VALID_COLLABORATION_MODELS))}"
        )

    verif = scenario.get("verification_policy")
    if verif and verif not in VALID_VERIFICATION_POLICIES:
        errors.append(
            f"Invalid scenario verification_policy '{verif}'. Allowed: {sorted(list(VALID_VERIFICATION_POLICIES))}"
        )

    deleg = scenario.get("delegation_level")
    if deleg and deleg not in VALID_DELEGATION_LEVELS:
        errors.append(
            f"Invalid scenario delegation_level '{deleg}'. Allowed: {sorted(list(VALID_DELEGATION_LEVELS))}"
        )

    subagents = scenario.get("subagents")
    if subagents is not None and subagents not in VALID_SUBAGENT_POLICIES:
        errors.append(
            f"Invalid scenario subagents '{subagents}'. Allowed: {sorted(list(VALID_SUBAGENT_POLICIES))}"
        )

    handoff_relay = scenario.get("handoff_relay")
    if handoff_relay is not None and handoff_relay not in VALID_HANDOFF_RELAY_POLICIES:
        errors.append(
            f"Invalid scenario handoff_relay '{handoff_relay}'. Allowed: {sorted(list(VALID_HANDOFF_RELAY_POLICIES))}"
        )

    constraints = scenario.get("constraints")
    if constraints is not None and not isinstance(constraints, list):
        errors.append("Scenario 'constraints' must be a list")

    unresolved = scenario.get("unresolved_questions")
    if unresolved is not None and not isinstance(unresolved, list):
        errors.append("Scenario 'unresolved_questions' must be a list")

    return errors


def resolve_subagent_policy(registry: Any) -> Dict[str, str]:
    """Resolved transient-subagent policy: enabled only when the scenario
    declares subagents = 'enabled'; anything else is disabled (fail-closed).

    Returns:
        {"policy": "enabled", "source": "registry"} when the scenario
        declares "enabled";
        {"policy": "disabled", "source": "registry"} when the scenario
        declares "disabled";
        {"policy": "disabled", "source": "default"} otherwise (absent key,
        explicit null, missing scenario, non-dict scenario, None registry).
    """
    scenario: Any = None
    if isinstance(registry, dict):
        scenario = registry.get("scenario")
    if isinstance(scenario, dict) and scenario.get("subagents") in VALID_SUBAGENT_POLICIES:
        return {"policy": str(scenario["subagents"]), "source": "registry"}
    return {"policy": "disabled", "source": "default"}


def resolve_handoff_relay_policy(registry: Any) -> Dict[str, str]:
    """Resolved handoff-relay policy of the `relay-handoff` skill (owner
    decision 2026-12-01): enabled only when the scenario declares
    handoff_relay = 'enabled'; anything else is disabled (fail-closed).
    Same outcome shape as ``resolve_subagent_policy``.
    """
    scenario: Any = None
    if isinstance(registry, dict):
        scenario = registry.get("scenario")
    if isinstance(scenario, dict) and scenario.get("handoff_relay") in VALID_HANDOFF_RELAY_POLICIES:
        return {"policy": str(scenario["handoff_relay"]), "source": "registry"}
    return {"policy": "disabled", "source": "default"}


def resolve_interaction_mode(registry: Any, installation_id: str) -> Dict[str, str]:
    """Resolved interaction mode of one installation (Wave U, rule T3).

    ``chain`` only when the installation's orchestration block declares
    ``interaction_mode: chain``, its ``dispatcher_binding`` is
    ``orchestrator-hosted`` and the scenario declares ``handoff_relay:
    enabled``. Anything else is ``route`` (fail-closed): an absent key, a
    value that is not a mode, or a declaration that cannot run.

    Returns:
        {"mode": "chain", "source": "registry", "note": ""} for a chain
        that can run;
        {"mode": "route", "source": "registry", "note": ""} when route is
        the declared mode;
        {"mode": "route", "source": "default", "note": ""} when nothing is
        declared (absent key, missing installation, non-dict registry);
        {"mode": "route", "source": "fallback", "note": "<reason>"} when
        chain is declared but cannot run on this installation.
    """
    block: Any = None
    if isinstance(registry, dict):
        installations = registry.get("installations")
        installation = (
            installations.get(installation_id)
            if isinstance(installations, dict)
            else None
        )
        if isinstance(installation, dict):
            block = installation.get("orchestration")
    if (
        not isinstance(block, dict)
        or block.get("interaction_mode") not in VALID_INTERACTION_MODES
    ):
        return {"mode": "route", "source": "default", "note": ""}
    mode = str(block["interaction_mode"])
    if mode != "chain":
        return {"mode": mode, "source": "registry", "note": ""}
    binding = block.get("dispatcher_binding")
    if binding != "orchestrator-hosted":
        return {
            "mode": "route",
            "source": "fallback",
            "note": (
                "interaction_mode 'chain' is ignored: installation "
                f"'{installation_id}' dispatcher_binding is {binding!r}, "
                "not 'orchestrator-hosted'"
            ),
        }
    if resolve_handoff_relay_policy(registry)["policy"] != "enabled":
        return {
            "mode": "route",
            "source": "fallback",
            "note": (
                "interaction_mode 'chain' is ignored: scenario handoff_relay "
                "is not 'enabled'"
            ),
        }
    return {"mode": "chain", "source": "registry", "note": ""}


def parse_yaml_frontmatter(content: str) -> Dict[str, str]:
    """Extracts key-value string pairs from YAML frontmatter between --- markers."""
    match = re.match(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
    if not match:
        return {}
    frontmatter_text = match.group(1)
    result: Dict[str, str] = {}
    for line in frontmatter_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            key = key.strip()
            val = val.strip().strip("'\"")
            result[key] = val
    return result


def load_registry(repo_root: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Loads and parses .agents/meta-project.json."""
    registry_path = repo_root / DEFAULT_REGISTRY_REL
    if not registry_path.is_file():
        return None, f"Registry file missing: {DEFAULT_REGISTRY_REL} at {repo_root}"
    try:
        content = registry_path.read_text(encoding="utf-8")
        data = json.loads(content)
        return data, None
    except Exception as exc:
        return None, f"Failed to parse {DEFAULT_REGISTRY_REL}: {exc}"


def validate_identity_registry(repo_root: Path) -> Tuple[bool, List[str]]:
    """
    Validates complete identity registry and all role profile bindings.
    Returns (is_valid, list_of_errors).
    """
    errors: List[str] = []
    registry, err = load_registry(repo_root)
    if err:
        return False, [err]

    assert registry is not None

    # Structured diagnostics instead of tracebacks for malformed roots
    # (audit §3: a non-object root must produce errors, never AttributeError).
    if not isinstance(registry, dict):
        return False, [
            f"Registry root JSON must be an object (dict), "
            f"got {type(registry).__name__}"
        ]

    errors.extend(validate_schema_version(registry.get("schema_version")))

    project_id = registry.get("project_id")
    if not project_id:
        errors.append("Missing required field 'project_id' in registry")

    installations: Dict[str, Any] = registry.get("installations", {})
    if not isinstance(installations, dict):
        return False, ["Field 'installations' must be a dictionary in registry"]
    if not installations:
        errors.append("Missing 'installations' dictionary in registry")

    # A correct initial registry without a deployed team is VALID (audit §3:
    # validators must not force the creation of a fictitious role).
    roles: Dict[str, Any] = registry.get("roles", {})
    if not isinstance(roles, dict):
        return False, ["Field 'roles' must be a dictionary in registry"]

    errors.extend(validate_scenario_section(registry.get("scenario")))

    seen_actor_ids: Dict[str, str] = {}

    for inst_id, inst_data in installations.items():
        if not isinstance(inst_data, dict):
            errors.append(f"Installation '{inst_id}' must be an object")
            continue
        harness_id = inst_data.get("harness_id")
        status = inst_data.get("status")
        if not harness_id:
            errors.append(f"Installation '{inst_id}' missing 'harness_id'")
        if not status:
            errors.append(f"Installation '{inst_id}' missing 'status'")
        elif status not in VALID_INSTALLATION_STATUSES:
            errors.append(
                f"Installation '{inst_id}' has unsupported status '{status}'. "
                f"Allowed: {sorted(VALID_INSTALLATION_STATUSES)}"
            )
        # Wave J: optional orchestration declaration (agent-intake-dispatcher
        # runtime binding). An absent block or explicit null = not declared.
        if inst_data.get("orchestration") is not None:
            errors.extend(
                validate_orchestration_block(inst_id, inst_data.get("orchestration"))
            )
        # Wave L: optional per-installation collaboration_model override.
        collab_model = inst_data.get("collaboration_model")
        if collab_model is not None and collab_model not in VALID_COLLABORATION_MODELS:
            errors.append(
                f"Installation '{inst_id}' has unsupported collaboration_model '{collab_model}'. "
                f"Allowed: {sorted(VALID_COLLABORATION_MODELS)}"
            )

    for role_id, role_data in roles.items():
        if not isinstance(role_data, dict):
            errors.append(f"Role '{role_id}' must be an object")
            continue

        bindings: Dict[str, Any] = role_data.get("bindings", {})
        if not isinstance(bindings, dict):
            errors.append(f"Role '{role_id}' missing 'bindings' dictionary")
            continue

        for inst_id, binding in bindings.items():
            if not isinstance(binding, dict):
                errors.append(f"Binding '{role_id}.{inst_id}' must be an object")
                continue

            actor_id = binding.get("actor_id")
            b_status = binding.get("status")
            profile_path_rel = binding.get("profile_path")

            if not actor_id:
                errors.append(f"Binding '{role_id}.{inst_id}' missing 'actor_id'")
                continue

            if b_status is not None and b_status not in VALID_BINDING_STATUSES:
                errors.append(
                    f"Binding '{role_id}.{inst_id}' has unsupported status "
                    f"'{b_status}'. Allowed: {sorted(VALID_BINDING_STATUSES)}"
                )

            # Duplicate check
            existing_loc = seen_actor_ids.get(actor_id)
            if existing_loc:
                errors.append(
                    f"Duplicate actor_id '{actor_id}' found in '{role_id}.{inst_id}' and '{existing_loc}'"
                )
            else:
                seen_actor_ids[actor_id] = f"{role_id}.{inst_id}"

            # Format check: project_id::harness_id::installation_id::role_id
            parts = actor_id.split("::")
            h_id: Optional[str] = None
            if len(parts) != 4:
                errors.append(
                    f"Invalid actor_id format '{actor_id}'. Expected '<project_id>::<harness_id>::<installation_id>::<role_id>'"
                )
            else:
                p_id, h_id, i_id, r_id = parts
                if project_id and p_id != project_id:
                    errors.append(
                        f"actor_id '{actor_id}' project_id mismatch: '{p_id}' != '{project_id}'"
                    )
                if i_id != inst_id:
                    errors.append(
                        f"actor_id '{actor_id}' installation_id mismatch: '{i_id}' != '{inst_id}'"
                    )
                if r_id != role_id:
                    errors.append(
                        f"actor_id '{actor_id}' role_id mismatch: '{r_id}' != '{role_id}'"
                    )

            # Check installation existence & planned status rules
            inst_info = installations.get(inst_id)
            if not inst_info:
                errors.append(
                    f"Binding '{role_id}.{inst_id}' references unknown installation '{inst_id}'"
                )
            else:
                inst_status = inst_info.get("status")
                if inst_status == "planned" and b_status == "active":
                    errors.append(
                        f"Binding '{role_id}.{inst_id}' cannot be 'active' while installation '{inst_id}' status is 'planned'"
                    )
                # Harness substitution check (audit §3): the actor_id harness
                # component must match the installation's harness_id.
                inst_harness = inst_info.get("harness_id")
                if h_id and inst_harness and h_id != inst_harness:
                    errors.append(
                        f"actor_id '{actor_id}' harness mismatch: harness component "
                        f"'{h_id}' != installation '{inst_id}' harness_id '{inst_harness}'"
                    )

            # Profile verification if path specified
            if profile_path_rel:
                prof_path = repo_root / profile_path_rel
                if not prof_path.is_file():
                    if b_status == "active":
                        errors.append(
                            f"Active role '{role_id}' missing profile file at {profile_path_rel}"
                        )
                else:
                    prof_content = prof_path.read_text(encoding="utf-8")
                    frontmatter = parse_yaml_frontmatter(prof_content)

                    p_actor_id = frontmatter.get("actor_id")
                    p_role_id = frontmatter.get("role_id")
                    p_harness_id = frontmatter.get("harness_id")
                    p_inst_id = frontmatter.get("installation_id")

                    if p_actor_id and p_actor_id != actor_id:
                        errors.append(
                            f"Mismatch in {profile_path_rel}: profile actor_id '{p_actor_id}' != registry '{actor_id}'"
                        )
                    if p_role_id and p_role_id != role_id:
                        errors.append(
                            f"Mismatch in {profile_path_rel}: profile role_id '{p_role_id}' != registry '{role_id}'"
                        )
                    if p_harness_id and h_id and p_harness_id != h_id:
                        errors.append(
                            f"Mismatch in {profile_path_rel}: profile harness_id "
                            f"'{p_harness_id}' != binding harness '{h_id}'"
                        )

                    # Check for premature active assertion of planned installation
                    referenced_inst = p_inst_id
                    if not referenced_inst and p_actor_id and len(p_actor_id.split("::")) == 4:
                        referenced_inst = p_actor_id.split("::")[2]

                    if referenced_inst and installations.get(referenced_inst, {}).get("status") == "planned":
                        errors.append(
                            f"Profile {profile_path_rel} prematurely references planned installation '{referenced_inst}' (installation status is 'planned')"
                        )

    is_valid = len(errors) == 0
    return is_valid, errors


def resolve_actor_binding(
    repo_root: Path, actor_id: str
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """
    Looks up exact actor_id in registry and returns binding info if valid.
    Fails closed if actor_id is unknown or invalid.
    """
    registry, _ = load_registry(repo_root)
    if not registry:
        return False, None

    roles: Dict[str, Any] = registry.get("roles", {})
    for role_id, role_data in roles.items():
        bindings: Dict[str, Any] = role_data.get("bindings", {})
        for inst_id, binding in bindings.items():
            if binding.get("actor_id") == actor_id:
                result = dict(binding)
                result["role_id"] = role_id
                result["installation_id"] = inst_id
                return True, result

    return False, None


def resolve_conversation_identity(
    repo_root: Path, conversation_id: str
) -> Tuple[str, str, str]:
    """
    Lane N2 (D4, plan 10.10): resolve an Antigravity conversation id to the
    role, installation and actor that record it in the latest manage report.

    The conversation id is the Antigravity analogue of the ZCode session id:
    the launch section records it per role (the handle ``push`` printed), and a
    role conversation proves its actor by it. This reads the latest manage
    report of every installation in the registry and returns
    ``(role_id, installation_id, actor_id)``.

    Raises ``ValueError`` when the id is recorded nowhere (stale after a newer
    launch, or a forged ACTIVATED-style line with no recorded id), on more than
    one role or installation (ambiguous), or on a non-antigravity installation.
    ``sourceMetadata`` is provenance the dispatcher may check on demand; this
    resolver reads no live harness and makes no network call.
    """
    # The companion is declared in the manifest as lazy_requires (packet
    # h-f33867db1673, WS3): the engine refuses an incomplete selection, and
    # main() fails closed with a JSON refusal if one reaches the resolver.
    try:  # local import: _report_intake imports this module, so a module-level
        from scripts._report_intake import find_latest_report  # import would cycle
    except ImportError:
        from _report_intake import find_latest_report

    registry, _ = load_registry(repo_root)
    if not registry:
        raise ValueError("no readable registry; cannot resolve a conversation identity")
    installations = registry.get("installations") or {}
    matches: List[Tuple[str, str]] = []
    for inst_id in installations:
        _path, data = find_latest_report(repo_root, inst_id, "manage")
        launch = data.get("launch") if isinstance(data, dict) else None
        roles = launch.get("roles") if isinstance(launch, dict) else None
        if not isinstance(roles, dict):
            continue
        for role_id, record in roles.items():
            if isinstance(record, dict) and record.get("session_id") == conversation_id:
                matches.append((role_id, inst_id))
    if not matches:
        raise ValueError(
            f"conversation id {conversation_id!r} is not recorded in any "
            "latest manage report"
        )
    if len(matches) > 1:
        raise ValueError(
            f"conversation id {conversation_id!r} is recorded on more than one "
            f"role or installation (ambiguous): {matches}"
        )
    role_id, inst_id = matches[0]
    inst = installations.get(inst_id) or {}
    if inst.get("harness_id") != "antigravity":
        raise ValueError(
            f"conversation id {conversation_id!r} is bound on a "
            f"non-antigravity installation ({inst_id!r}, harness "
            f"{inst.get('harness_id')!r})"
        )
    binding = (
        ((registry.get("roles") or {}).get(role_id, {}) or {}).get("bindings", {}) or {}
    ).get(inst_id, {})
    actor_id = binding.get("actor_id") if isinstance(binding, dict) else None
    if not actor_id:
        raise ValueError(
            f"role {role_id!r} carries no actor binding on installation "
            f"{inst_id!r}"
        )
    return role_id, inst_id, actor_id


def _build_verify_payload(
    *,
    ok: bool,
    errors: List[str],
    actor_id: Optional[str] = None,
    role_id: Optional[str] = None,
    installation_id: Optional[str] = None,
    status: Optional[str] = None,
    conversation_resolved: bool = False,
) -> Dict[str, Any]:
    """Build the single JSON output object for `verify_identity.py --json`."""
    return {
        "ok": ok,
        "errors": list(errors),
        "actor_id": actor_id,
        "role_id": role_id,
        "installation_id": installation_id,
        "status": status,
        "conversation_resolved": conversation_resolved,
    }


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for verify_identity."""
    parser = argparse.ArgumentParser(
        description="Multi-Harness Identity Engine: Verify registry (.agents/meta-project.json) and role profile bindings."
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Path to repository root (defaults to current directory)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Perform comprehensive validation of registry and role profiles",
    )
    parser.add_argument(
        "--actor",
        help="Validate and resolve a specific qualified actor_id",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a single JSON status object on stdout",
    )

    args = parser.parse_args(argv)
    if not args.actor and not args.check:
        parser.print_help()
        return 0

    root = Path(args.repo_root).resolve()
    actor_id: Optional[str] = args.actor
    role_id: Optional[str] = None
    installation_id: Optional[str] = None
    status: Optional[str] = None
    conversation_resolved: bool = False

    if args.check:
        valid, errors = validate_identity_registry(root)
        if not valid:
            sys.stderr.write(_error_envelope(
                "IDENTITY_UNRESOLVED",
                str(DEFAULT_REGISTRY_REL).replace("\\", "/"),
                "identity registry validation failed",
                "a schema-valid registry in sync with role profiles",
                f"{len(errors)} validation issue(s) detected",
                "repair the registry/profiles per the issues listed below "
                "(manage-meta-project), then re-run --check",
            ) + "\n")
            sys.stderr.write(f"[ERROR] Identity verification failed ({len(errors)} issues):\n")
            for err in errors:
                sys.stderr.write(f"  * {err}\n")
            if args.json:
                sys.stdout.write(json.dumps(_build_verify_payload(
                    ok=False,
                    errors=errors,
                    actor_id=actor_id,
                )) + "\n")
            return 1

    if args.actor:
        parts = args.actor.split("::")
        harness_id = parts[1] if len(parts) == 4 else None
        detected = detect_host_harness()
        mismatch_warning: Optional[str] = None
        if detected is not None and harness_id and detected != harness_id:
            mismatch_warning = (
                f"[WARNING] Host harness mismatch: Current process environment appears to be '{detected}', "
                f"but checked actor_id specifies harness '{harness_id}'. "
                f"Verify that you are not running in a foreign harness session.\n"
            )

        found, binding = resolve_actor_binding(root, args.actor)
        if not found:
            err_msg = f"Unresolved identity: actor_id '{args.actor}' not found in registry."
            sys.stderr.write(_error_envelope(
                "IDENTITY_UNRESOLVED",
                str(DEFAULT_REGISTRY_REL).replace("\\", "/"),
                "actor_id is not resolvable against the registry",
                f"'{args.actor}' present as an active binding in "
                f"{DEFAULT_REGISTRY_REL}",
                "no registry entry matches the qualified actor_id",
                "fix the actor_id or register the binding via "
                "manage-meta-project, then re-run scripts/verify_identity.py "
                "--check",
            ) + "\n")
            sys.stderr.write(f"[ERROR] {err_msg}\n")
            if mismatch_warning:
                sys.stderr.write(mismatch_warning)
            if args.json:
                sys.stdout.write(json.dumps(_build_verify_payload(
                    ok=False,
                    errors=[err_msg],
                    actor_id=actor_id,
                )) + "\n")
            return 1
        # Admission control (audit §3): lookup success does not authorize
        # runtime actions; the binding and its installation must be 'active'.
        registry, _ = load_registry(root)
        denial = evaluate_actor_admission(registry or {}, binding)
        role_id = binding.get("role_id")
        installation_id = binding.get("installation_id")
        status = binding.get("status")
        if denial:
            sys.stderr.write(_error_envelope(
                "IDENTITY_UNRESOLVED",
                str(DEFAULT_REGISTRY_REL).replace("\\", "/"),
                "identity resolved but not admitted to act",
                "both the actor binding and its installation 'active'",
                f"admission denied: {denial}",
                "activate the binding/installation via manage-meta-project "
                "before performing runtime actions",
            ) + "\n")
            sys.stderr.write(f"[ERROR] {denial}\n")
            if mismatch_warning:
                sys.stderr.write(mismatch_warning)
            if args.json:
                sys.stdout.write(json.dumps(_build_verify_payload(
                    ok=False,
                    errors=[denial],
                    actor_id=actor_id,
                    role_id=role_id,
                    installation_id=installation_id,
                    status=status,
                )) + "\n")
            return 1
        if mismatch_warning:
            sys.stderr.write(mismatch_warning)
        if not args.json:
            sys.stdout.write(
                f"[OK] Identity resolved and admitted: {args.actor} -> "
                f"role={role_id}, installation={installation_id}, status={status}\n"
            )

    if args.check:
        # Lane N3 item 1: inside an Antigravity conversation of an antigravity
        # installation, resolve the conversation id to its actor and report it;
        # fail closed on an unrecorded, ambiguous or non-antigravity id.
        conversation_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
        if conversation_id:
            conversation_registry, _ = load_registry(root)
            installations = (conversation_registry or {}).get("installations") or {}
            on_antigravity = any(
                isinstance(inst, dict) and inst.get("harness_id") == "antigravity"
                for inst in installations.values()
            )
            if on_antigravity:
                try:
                    conv_role_id, conv_inst_id, conv_actor_id = resolve_conversation_identity(
                        root, conversation_id
                    )
                except ValueError as exc:
                    sys.stderr.write(_error_envelope(
                        "IDENTITY_UNRESOLVED",
                        str(DEFAULT_REGISTRY_REL).replace("\\", "/"),
                        "the conversation identity could not be resolved",
                        "a conversation id recorded on exactly one antigravity "
                        "installation",
                        str(exc),
                        "record the conversation in the manage report launch "
                        "section (the field session_id carries the conversation "
                        "id on antigravity), or run --check outside the "
                        "conversation",
                    ) + "\n")
                    sys.stderr.write(f"[ERROR] {exc}\n")
                    if args.json:
                        sys.stdout.write(json.dumps(_build_verify_payload(
                            ok=False,
                            errors=[str(exc)],
                            actor_id=actor_id,
                            role_id=role_id,
                            installation_id=installation_id,
                            status=status,
                            conversation_resolved=False,
                        )) + "\n")
                    return 1
                except ImportError as exc:
                    # WS3 (packet h-f33867db1673): the resolver's lazy
                    # companion (scripts/_report_intake.py) is absent — an
                    # incomplete installation. Fail closed with the JSON
                    # refusal on stdout; a bare ModuleNotFoundError crash
                    # with empty stdout is the defect this branch retires.
                    missing = (
                        "the conversation identity could not be resolved: "
                        "scripts/_report_intake.py (the resolver's lazy "
                        "companion) is not installed - " + str(exc)
                    )
                    sys.stderr.write(_error_envelope(
                        "CONVERSATION_RESOLVER_UNAVAILABLE",
                        str(DEFAULT_REGISTRY_REL).replace("\\", "/"),
                        "the conversation identity could not be resolved - "
                        "the report-intake engine is not installed",
                        "scripts/_report_intake.py present beside "
                        "verify_identity.py (the lazy_requires companion)",
                        str(exc),
                        "install the complete component set via "
                        "update-meta-project, or run --check outside the "
                        "conversation",
                    ) + "\n")
                    sys.stderr.write(f"[ERROR] {missing}\n")
                    if args.json:
                        sys.stdout.write(json.dumps(_build_verify_payload(
                            ok=False,
                            errors=[missing],
                            actor_id=actor_id,
                            role_id=role_id,
                            installation_id=installation_id,
                            status=status,
                            conversation_resolved=False,
                        )) + "\n")
                    return 1
                if args.actor and conv_actor_id != args.actor:
                    mismatch_msg = (
                        f"conversation id {conversation_id!r} resolved to '{conv_actor_id}' "
                        f"(role={conv_role_id}, installation={conv_inst_id}), expected '{args.actor}'"
                    )
                    sys.stderr.write(_error_envelope(
                        "IDENTITY_UNRESOLVED",
                        str(DEFAULT_REGISTRY_REL).replace("\\", "/"),
                        "conversation identity does not match --actor",
                        f"conversation id resolved to '{args.actor}'",
                        mismatch_msg,
                        "run from the conversation recorded for that actor, or "
                        "verify the manage report launch section",
                    ) + "\n")
                    sys.stderr.write(f"[ERROR] {mismatch_msg}\n")
                    if args.json:
                        sys.stdout.write(json.dumps(_build_verify_payload(
                            ok=False,
                            errors=[mismatch_msg],
                            actor_id=actor_id,
                            role_id=role_id,
                            installation_id=installation_id,
                            status=status,
                            conversation_resolved=False,
                        )) + "\n")
                    return 1
                conversation_resolved = True
                if not args.actor:
                    actor_id = conv_actor_id
                    role_id = conv_role_id
                    installation_id = conv_inst_id
                    conv_binding = (
                        ((conversation_registry or {}).get("roles") or {})
                        .get(conv_role_id, {}) or {}
                    ).get("bindings", {}).get(conv_inst_id, {})
                    status = conv_binding.get("status") if isinstance(conv_binding, dict) else None
                if not args.json:
                    sys.stdout.write(
                        f"[OK] Conversation identity resolved: {conv_actor_id} -> "
                        f"role={conv_role_id}, installation={conv_inst_id}\n"
                    )
        if not args.json:
            sys.stdout.write("[OK] Identity verification passed: 0 errors detected. Registry and profiles in sync.\n")

    if args.json:
        sys.stdout.write(json.dumps(_build_verify_payload(
            ok=True,
            errors=[],
            actor_id=actor_id,
            role_id=role_id,
            installation_id=installation_id,
            status=status,
            conversation_resolved=conversation_resolved,
        )) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
