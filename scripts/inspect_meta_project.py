#!/usr/bin/env python3
"""
scripts/inspect_meta_project.py

Deterministic repository inspection utility for Meta-Project (Zero External Dependencies, Python 3.10+ stdlib).
Decouples repository survey from modification:
- Classifies repository state into 8 canonical states (NONE, FOREIGN_RULES, HEALTHY_REGISTERED,
  HEALTHY_NEW_HARNESS, CONTEXT_UNRESOLVED, LEGACY_UNREGISTERED, PARTIAL_CORRUPTED, INCOMPATIBLE_SCHEMA).
- Evaluates 5-dimension Capability Matrix (read_instructions, local_checks, skills, roles, hooks).
- Detects git worktrees, subproject roots, and foreign agent instructions.
- Enforces strict Survey-First Zero-Write Invariant: produces zero disk modifications,
  zero lock files, zero telemetry rows, and executes zero untrusted hooks.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from scripts.verify_identity import (
        VALID_DISPATCHER_BINDINGS,
        resolve_interaction_mode,
        resolve_subagent_policy,
        validate_identity_registry,
    )
except ImportError:  # direct script execution: python scripts/inspect_meta_project.py
    try:
        from verify_identity import (
            VALID_DISPATCHER_BINDINGS,
            resolve_interaction_mode,
            resolve_subagent_policy,
            validate_identity_registry,
        )
    except ImportError:
        validate_identity_registry = None
        resolve_subagent_policy = None
        resolve_interaction_mode = None
        VALID_DISPATCHER_BINDINGS = ("standalone", "orchestrator-hosted")

try:  # shared helpers (ADR #22): package-style import (tests: from
    # scripts.inspect_meta_project import ...)
    from scripts._common import (
        _error_envelope, HOST_HARNESS_SIGNATURES as _host_harness_signatures,
        detect_host_harness as _detect_host_harness,
    )
except ImportError:  # direct script execution: python scripts/inspect_meta_project.py
    from _common import (
        _error_envelope, HOST_HARNESS_SIGNATURES as _host_harness_signatures,
        detect_host_harness as _detect_host_harness,
    )

# Public names preserved: existing tests and skills import detect_host_harness
# and the signature table from this module, while the implementation lives in
# scripts/_common.py (single source of truth, ADR #22 — the stale per-script
# copies are gone since the Wave J fix). Aliased import + tuple assignment
# keeps pyflakes clean without a local redefinition.
detect_host_harness, HOST_HARNESS_SIGNATURES = (
    _detect_host_harness, _host_harness_signatures,
)


try:
    from scripts._inspect_classifier import (
        CapabilityStatus,
        InspectionState,
        CANONICAL_ACTIONS,
        FOREIGN_RULE_FILES,
        STATE_DESCRIPTIONS,
        SUPPORTED_SCHEMA_VERSIONS,
        classify_repository_state,
        evaluate_capability_matrix,
        find_latest_init_report,
        resolve_installation_matching,
    )
except ImportError:
    from _inspect_classifier import (
        CapabilityStatus,
        InspectionState,
        CANONICAL_ACTIONS,
        FOREIGN_RULE_FILES,
        STATE_DESCRIPTIONS,
        SUPPORTED_SCHEMA_VERSIONS,
        classify_repository_state,
        evaluate_capability_matrix,
        find_latest_init_report,
        resolve_installation_matching,
    )


__all__ = [
    'CapabilityStatus',
    'InspectionState',
    'CANONICAL_ACTIONS',
    'FOREIGN_RULE_FILES',
    'STATE_DESCRIPTIONS',
    'SUPPORTED_SCHEMA_VERSIONS',
    'classify_repository_state',
    'evaluate_capability_matrix',
    'find_latest_init_report',
    'resolve_installation_matching',
    'inspect_repository',
    'main',
    'detect_host_harness',
    'HOST_HARNESS_SIGNATURES',
]

def _registry_validation_errors(repo_root: Path) -> List[str]:
    """Returns registry validity errors, or [] when the validator is
    unavailable/external failure. HEALTHY states require an empty list."""
    if validate_identity_registry is None:
        return []
    try:
        is_valid, errors = validate_identity_registry(repo_root)
        return [] if is_valid else list(errors)
    except Exception as exc:  # noqa: BLE001 - defensive: no tracebacks
        return [f"registry validation failed unexpectedly: {exc}"]


def resolve_orchestration(
    installations: Any, installation_id: Optional[str]
) -> Optional[Dict[str, Any]]:
    """Resolve the DECLARED orchestration of a registry installation
    (Wave J: agent-intake-dispatcher standalone vs orchestrator-hosted
    binding). The declaration lives in .agents/meta-project.json because
    native-orchestrator availability CANNOT be detected from the
    environment (an orchestrator session and a subagent session expose
    identical environments).

    Returns None when there is no installation context (no installation id,
    or the id does not resolve to a dict entry). Otherwise a dict:
    - installation: the resolved installation id;
    - native_orchestrator: declared boolean, or None when absent/invalid;
    - dispatcher_binding: declared value when it is a supported binding,
      "standalone" when undeclared or malformed, None when the block itself
      is invalid;
    - dispatcher_binding_source: "registry" (valid declared binding),
      "default" (absent block / null / malformed binding -> standalone),
      "invalid" (the block is not an object).
    """
    if not installation_id:
        return None
    if not isinstance(installations, dict):
        return None
    entry = installations.get(installation_id)
    if not isinstance(entry, dict):
        return None
    block = entry.get("orchestration")
    if block is None:
        # Absent block or explicit null: "not declared" -> standalone default.
        return {
            "installation": installation_id,
            "native_orchestrator": None,
            "dispatcher_binding": "standalone",
            "dispatcher_binding_source": "default",
        }
    if not isinstance(block, dict):
        return {
            "installation": installation_id,
            "native_orchestrator": None,
            "dispatcher_binding": None,
            "dispatcher_binding_source": "invalid",
        }
    declared_binding = block.get("dispatcher_binding")
    binding_is_declared = declared_binding in VALID_DISPATCHER_BINDINGS
    native = block.get("native_orchestrator")
    return {
        "installation": installation_id,
        "native_orchestrator": native if type(native) is bool else None,
        "dispatcher_binding": (
            declared_binding if binding_is_declared else "standalone"
        ),
        "dispatcher_binding_source": (
            "registry" if binding_is_declared else "default"
        ),
    }


def detect_cross_harness_divergence(
    installations: Dict[str, Any], roles: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Wave L (ADR #25): Detect asymmetric role distribution across active installations.
    When multiple active installations are present, identifies roles that are bound
    to a subset of installations rather than symmetrically across all.
    """
    if not isinstance(installations, dict) or not isinstance(roles, dict):
        return {"divergence_detected": False, "asymmetric_roles": []}

    active_insts = sorted([
        iid
        for iid, info in installations.items()
        if isinstance(info, dict) and info.get("status", "active") == "active"
    ])
    if len(active_insts) < 2:
        return {"divergence_detected": False, "asymmetric_roles": []}

    asymmetric_roles: List[Dict[str, Any]] = []
    for role_id, rdata in sorted(roles.items()):
        if not isinstance(rdata, dict):
            continue
        bindings = rdata.get("bindings", {})
        if not isinstance(bindings, dict):
            continue
        present_in = sorted([
            iid
            for iid in active_insts
            if iid in bindings
            and isinstance(bindings[iid], dict)
            and bindings[iid].get("status", "active") == "active"
        ])
        if 0 < len(present_in) < len(active_insts):
            missing_in = sorted([iid for iid in active_insts if iid not in present_in])
            asymmetric_roles.append({
                "role_id": role_id,
                "present_in": present_in,
                "missing_in": missing_in,
            })

    return {
        "divergence_detected": bool(asymmetric_roles),
        "asymmetric_roles": asymmetric_roles,
    }


# Wave G Lane I (facts digest): version of the digest payload contract.
FACTS_DIGEST_VERSION = "1"

# Knowledge slices fingerprinted by --facts-digest (registry included);
# a slice that is absent hashes as null, never as an empty-file hash.
FACTS_DIGEST_SLICES = (
    ".agents/project_knowledge/architecture.md",
    ".agents/project_knowledge/boundaries.md",
    ".agents/project_knowledge/weak_spots.md",
    ".agents/project_knowledge/observations.md",
    ".agents/project_knowledge/tasks.md",
    ".agents/meta-project.json",
)


def _sha256_file(path: Path) -> Optional[str]:
    """sha256 hex digest of a file's raw bytes, or None when the file is
    absent or unreadable (the digest must never raise)."""
    if not path.is_file():
        return None
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception:
        return None


def compute_facts_digest(repo_root: Path, report: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build the Wave G Lane I facts digest from a finished inspection report
    (Wave G plan §6.1). A compact, deterministic fingerprint of the
    REPOSITORY — not the runtime: an agent stashes the serialized payload
    and later diffs it cheaply instead of re-reading every slice; a digest
    mismatch names exactly which file to re-read (ground-meta-project).

    Contract:
    - facts_digest_version: FACTS_DIGEST_VERSION (payload schema version);
    - state: the classified canonical repository state;
    - slices: per-file sha256 for the 5 knowledge slices + the registry
      (absent slice -> null);
    - capabilities: capability matrix as per-dimension status strings;
    - harness/installation: echo of the runtime context flags (null when
      not provided — the digest is still emitted, with state
      CONTEXT_UNRESOLVED for an otherwise healthy repository).

    Byte-stability: callers must serialize with json.dumps(..., sort_keys=True,
    separators=(",", ":")) — fixed separators and key order make the output
    byte-identical for identical inputs. Read-only: hashing reads bytes and
    writes nothing (no disk cache — the stash lives with the agent).
    """
    repo_root = Path(repo_root).resolve()
    slices: Dict[str, Optional[str]] = {}
    for rel in FACTS_DIGEST_SLICES:
        slices[rel] = _sha256_file(repo_root / rel)
    capabilities = {
        cap: info.get("status")
        for cap, info in sorted(report["capabilities"].items())
    }
    runtime_context = report.get("runtime_context", {})
    return {
        "facts_digest_version": FACTS_DIGEST_VERSION,
        "state": report["state"],
        "slices": slices,
        "capabilities": capabilities,
        "harness": runtime_context.get("target_harness"),
        "installation": runtime_context.get("target_installation"),
    }


def detect_git_worktree(repo_root: Path) -> Tuple[bool, Optional[Path]]:
    """
    Check if repo_root is a git worktree or git repository without invoking git CLI.
    """
    dot_git = repo_root / ".git"
    if dot_git.is_file():
        # A git worktree contains a .git file with 'gitdir: <path>'
        try:
            content = dot_git.read_text(encoding="utf-8").strip()
            if content.startswith("gitdir:"):
                gitdir_str = content[7:].strip()
                gitdir_path = Path(gitdir_str)
                if not gitdir_path.is_absolute():
                    gitdir_path = (repo_root / gitdir_path).resolve()
                return True, gitdir_path
        except Exception:
            return True, None
    elif dot_git.is_dir():
        return False, dot_git.resolve()
    return False, None


def is_metaproject_passport(path: Path) -> bool:
    """Check if an AGENTS.md file belongs to Meta-Project."""
    if not path.is_file():
        return False
    try:
        content = path.read_text(encoding="utf-8")
        has_title = "# Project Passport" in content or "Project Passport:" in content
        has_sections = (
            "## 1. Concept" in content
            or "North Stars" in content
            or "Meta-Project" in content
            or "Directive Meta-Knowledge Protocol" in content
        )
        return has_title and has_sections
    except Exception:
        return False


class ReadOnlyViolation(RuntimeError):
    """Raised when a write/move/delete operation targets a path inside the
    audited repository while the ``--read-only`` inspection assertion is
    active (Wave I §6.1)."""


# Wave I §6.1: audit events that must never target the audited repository
# during a --read-only inspection (writes, moves, deletions).
_READ_ONLY_MUTATION_EVENTS = ("os.remove", "os.rename", "os.replace")

# Characters in an ``open`` mode string that mean "not a pure read".
_WRITE_OPEN_MODE_CHARS = ("w", "a", "x", "+")


def _open_mode_writes(mode: object, flags: object) -> bool:
    """True when an ``open`` audit event's mode/flags indicate a write.

    Text-level opens carry a mode string ("w", "a", "rb+", ...); fd-level
    opens (os.open) carry mode=None and an int flags bitmask instead.
    """
    if isinstance(mode, str):
        return any(ch in mode for ch in _WRITE_OPEN_MODE_CHARS)
    if isinstance(flags, int):
        return bool(
            flags
            & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC)
        )
    return False


def _norm_case(path: object) -> str:
    """Lexical absolute normalization (no filesystem syscalls, so the audit
    hook never re-enters itself through stat/open audit events)."""
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _path_inside_repo(path: object, root_norm: str) -> bool:
    """Lexical containment check (symlink-aliased repo roots are matched
    lexically — deterministic and syscall-free inside the audit hook)."""
    try:
        norm = _norm_case(path)
    except (TypeError, ValueError):
        return False
    return norm == root_norm or norm.startswith(root_norm + os.sep)


class enforce_read_only:
    """Context manager: for the duration of the guarded block, a stdlib
    audit hook (``sys.addaudithook``) refuses any ``open`` for write/append,
    ``os.remove``, ``os.rename``, or ``os.replace`` that targets a path
    inside ``repo_root`` by raising :class:`ReadOnlyViolation` (Wave I §6.1:
    ``--read-only`` is a verifiable assertion, not a promise).

    Scope contract:
    - The assertion covers the guarded inspection call ONLY. Audit hooks
      cannot be uninstalled in CPython, so after the block the hook stays
      installed but flag-dormant and raises nothing.
    - Operations targeting paths OUTSIDE ``repo_root`` (e.g. the harness's
      own temp files) are never refused — inspection is a pure read, so
      normal runs stay byte-identical with and without the flag.
    - Pure reads inside the repository never fire the hook.
    """

    def __init__(self, repo_root: Path):
        self.repo_root = Path(repo_root)
        self._active = False

    def __enter__(self) -> "enforce_read_only":
        root_norm = _norm_case(self.repo_root)

        def _hook(event: str, args: tuple) -> None:
            if not self._active:
                return  # dormant outside the guarded inspection window
            if event == "open":
                path = args[0] if args else None
                mode = args[1] if len(args) > 1 else None
                flags = args[2] if len(args) > 2 else None
                if (
                    path is not None
                    and _open_mode_writes(mode, flags)
                    and _path_inside_repo(path, root_norm)
                ):
                    raise ReadOnlyViolation(
                        f"open for write refused during --read-only "
                        f"inspection: {path!r} (mode={mode!r}, flags={flags!r})"
                    )
            elif event in _READ_ONLY_MUTATION_EVENTS:
                # args: (path,) for remove; (src, dst) for rename/replace —
                # either endpoint landing inside the repository is a violation.
                for candidate in args[:2]:
                    if candidate is not None and _path_inside_repo(candidate, root_norm):
                        raise ReadOnlyViolation(
                            f"{event} refused during --read-only inspection: "
                            f"{candidate!r}"
                        )

        sys.addaudithook(_hook)
        self._active = True
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._active = False
        return False  # never swallow: propagate ReadOnlyViolation and friends


def inspect_repository(
    repo_root: Path,
    target_harness: Optional[str] = None,
    target_installation: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect repository and return structured diagnostic state."""
    repo_root = repo_root.resolve()
    is_worktree, gitdir = detect_git_worktree(repo_root)

    detected_harness = detect_host_harness()
    host_mismatch_warning: Optional[str] = None

    if target_harness and target_harness.lower() == "auto":
        target_harness = detected_harness
    elif (
        target_harness
        and detected_harness
        and target_harness.lower() != detected_harness.lower()
    ):
        host_mismatch_warning = (
            f"CLI flag --harness '{target_harness}' contradicts detected host environment '{detected_harness}'"
        )

    # Worktree directory resolution (audit §4): for a linked worktree,
    # `gitdir` points into <main>/.git/worktrees/<name>; resolve the main
    # working tree root and the shared hooks directory correctly.
    main_root = repo_root
    common_hooks_dir = gitdir / "hooks" if gitdir and not is_worktree else None
    if is_worktree and gitdir is not None:
        dot_git_dir = gitdir.parent.parent  # <main>/.git
        if dot_git_dir.name == ".git":
            main_root = dot_git_dir.parent
            common_hooks_dir = dot_git_dir / "hooks"

    # 1. Foreign rules detection
    foreign_instructions = []
    for f in FOREIGN_RULE_FILES:
        target = repo_root / f
        if target.exists():
            foreign_instructions.append(f)

    agents_md = repo_root / "AGENTS.md"
    has_agents_md = agents_md.is_file()
    is_meta_agents = is_metaproject_passport(agents_md) if has_agents_md else False

    if has_agents_md and not is_meta_agents:
        foreign_instructions.append("AGENTS.md")

    # 2. Check Meta-Project components
    agents_dir = repo_root / ".agents"
    pk_dir = agents_dir / "project_knowledge"
    registry_file = agents_dir / "meta-project.json"

    boundaries_file = pk_dir / "boundaries.md"

    scripts_dir = repo_root / "scripts"
    check_boundaries_script = scripts_dir / "check_boundaries.py"
    verify_identity_script = scripts_dir / "verify_identity.py"

    missing_components = []
    conflicts = []

    # 3. Read registry if present
    registry_data: Optional[Dict[str, Any]] = None
    schema_version: Optional[str] = None
    project_id: Optional[str] = None
    installations: Dict[str, Any] = {}
    roles: Dict[str, Any] = {}
    scenario: Optional[Dict[str, Any]] = None
    registry_corrupted = False

    if registry_file.is_file():
        try:
            raw_text = registry_file.read_text(encoding="utf-8")
            registry_data = json.loads(raw_text)
            if not isinstance(registry_data, dict):
                registry_corrupted = True
            else:
                schema_version = str(registry_data.get("schema_version", ""))
                project_id = registry_data.get("project_id")
                installations = registry_data.get("installations", {})
                roles = registry_data.get("roles", {})
                scenario = registry_data.get("scenario")
        except Exception:
            registry_corrupted = True

    # Registry validity per the canonical identity validator (audit §4):
    # HEALTHY states require a valid registry, not merely a parsable one.
    registry_errors: List[str] = []
    if registry_file.is_file() and not registry_corrupted and registry_data is not None:
        registry_errors = _registry_validation_errors(repo_root)

    # Lane D (defect 08): the canonical knowledge slices. boundaries.md keeps
    # its dedicated ladder step; the four remaining absent slices go to the
    # classifier, which downgrades a healthy-shaped verdict to PARTIAL_CORRUPTED
    # instead of calling a loss healthy.
    canonical_slice_rels = (
        ".agents/project_knowledge/architecture.md",
        ".agents/project_knowledge/weak_spots.md",
        ".agents/project_knowledge/observations.md",
        ".agents/project_knowledge/tasks.md",
        ".agents/project_knowledge/boundaries.md",
    )
    absent_canonical_slices = [
        rel for rel in canonical_slice_rels if not (repo_root / rel).is_file()
    ]
    missing_slices = [
        rel
        for rel in absent_canonical_slices
        if rel != ".agents/project_knowledge/boundaries.md"
    ]

    # 4. State classification via _inspect_classifier
    state_enum, target_installation, missing_components, conflicts = classify_repository_state(
        has_agents_md=has_agents_md,
        is_meta_agents=is_meta_agents,
        agents_dir_exists=agents_dir.exists(),
        pk_dir_exists=pk_dir.exists(),
        registry_file_exists=registry_file.exists(),
        registry_file_is_file=registry_file.is_file(),
        boundaries_file_is_file=boundaries_file.is_file(),
        foreign_instructions=foreign_instructions,
        registry_corrupted=registry_corrupted,
        schema_version=schema_version,
        registry_errors=registry_errors,
        installations=installations,
        target_harness=target_harness,
        target_installation=target_installation,
        missing_slices=missing_slices,
    )
    state = state_enum.value

    # Lane D (defect 08): the recommendation offers restoring a missing
    # canonical slice from Git before anything else.
    recommendation = None
    if state == InspectionState.PARTIAL_CORRUPTED.value and absent_canonical_slices:
        recommendation = (
            "A canonical knowledge slice is missing - restore it from Git "
            "first: "
            + "; ".join(f"git restore -- {rel}" for rel in absent_canonical_slices)
            + ". If a slice is absent from the history, re-run init or update."
        )

    # 5. Evaluate Capability Matrix via _inspect_classifier
    capabilities = evaluate_capability_matrix(
        repo_root=repo_root,
        is_meta_agents=is_meta_agents,
        pk_dir=pk_dir,
        check_boundaries_script=check_boundaries_script,
        verify_identity_script=verify_identity_script,
        agents_dir=agents_dir,
        roles=roles,
        target_installation=target_installation,
        common_hooks_dir=common_hooks_dir,
    )

    # 6. Check for latest init report via _inspect_classifier
    latest_init_report = find_latest_init_report(
        reports_base=agents_dir / "reports",
        target_installation=target_installation,
    )

    runtime_context: Dict[str, Any] = {
        "target_harness": target_harness,
        "target_installation": target_installation,
        "resolved": state in ("HEALTHY_REGISTERED",),
    }
    if host_mismatch_warning:
        runtime_context["host_mismatch_warning"] = host_mismatch_warning

    divergence_info = detect_cross_harness_divergence(installations, roles)

    return {
        "inspection_version": "1.0.0",
        "repo_root": str(repo_root).replace("\\", "/"),
        "is_git_worktree": is_worktree,
        "git_toplevel": str(main_root if is_worktree else repo_root).replace("\\", "/"),
        "state": state,
        "state_description": STATE_DESCRIPTIONS.get(state, "Unknown state"),
        "recommended_action": CANONICAL_ACTIONS.get(state, "diagnose_and_repair"),
        # Lane D (defect 08): the slice-restore recommendation (None unless a
        # canonical slice is missing under PARTIAL_CORRUPTED).
        "recommendation": recommendation,
        # Lane D (defect 12): the first run inside the distribution — the
        # framework's own checkout carries plugin.json and no registry;
        # nothing is installed there, and the notice says so.
        "distribution_notice": (
            "The Meta-Project distribution checkout: nothing is installed "
            "here; run the inspector in a target repository."
            if (repo_root / "plugin.json").is_file() and not registry_file.is_file()
            else None
        ),
        "runtime_context": runtime_context,
        "schema_version": schema_version,
        "project_id": project_id,
        "scenario": scenario,
        # Wave J: declared orchestration of the target installation
        # (None when no installation context is given). `installations` is
        # {} when the registry is missing or corrupted. The --facts-digest
        # payload is deliberately NOT extended (its key set is locked).
        "orchestration": resolve_orchestration(installations, target_installation),
        # Owner decision 2026-11-30 (issue #3): resolved transient-subagent
        # policy. Resolved from the parsed registry only; None when the
        # registry is missing/corrupted or the validator is unavailable.
        "subagents": (
            resolve_subagent_policy(registry_data)
            if (
                resolve_subagent_policy is not None
                and registry_data is not None
                and not registry_corrupted
            )
            else None
        ),
        # Wave U lane U3: the EFFECTIVE interaction mode of the target
        # installation (rule T3 lives in the resolver). A launch reads this,
        # never the raw registry key.
        "interaction_mode": (
            resolve_interaction_mode(registry_data, target_installation)
            if (
                resolve_interaction_mode is not None
                and registry_data is not None
                and not registry_corrupted
                and target_installation
            )
            else None
        ),
        "latest_init_report": latest_init_report,
        "installations": installations,
        "cross_harness_divergence": divergence_info["divergence_detected"],
        "asymmetric_roles": divergence_info["asymmetric_roles"],
        "capabilities": capabilities,
        "missing_components": missing_components,
        "conflicts": conflicts,
        "foreign_instructions": foreign_instructions,
    }


def format_human_report(report: Dict[str, Any]) -> str:
    """Format inspection result as a clean terminal output."""
    lines = [
        "===========================================================",
        "[Meta-Project Inspection Report]",
        "===========================================================",
        f"Repository Root:    {report['repo_root']}",
        f"Git Worktree:       {report['is_git_worktree']}",
        f"State:              {report['state']} ({report['state_description']})",
        f"Recommended Action: {report['recommended_action']}",
        f"Registry Schema:    {report.get('schema_version') or 'None'}",
        f"Project ID:         {report.get('project_id') or 'Unset'}",
    ]
    if report.get("recommendation"):
        lines.append(f"Recommendation:      {report['recommendation']}")
    if report.get("distribution_notice"):
        lines.append(f"Distribution Notice: {report['distribution_notice']}")
    if report.get("scenario"):
        sc = report["scenario"]
        lines.append(f"Agreed Scenario:    {sc.get('profile', 'Unset')} (model: {sc.get('collaboration_model', 'unspecified')})")

    # Wave J: declared dispatcher binding of the target installation
    # (agent-intake-dispatcher standalone vs orchestrator-hosted).
    orch = report.get("orchestration")
    if orch is None:
        binding_text = "unresolved (no installation context)"
    elif orch.get("dispatcher_binding_source") == "invalid":
        binding_text = "invalid in registry"
    elif orch.get("dispatcher_binding_source") == "registry":
        binding_text = (
            f"{orch.get('dispatcher_binding')} (declared in the registry)"
        )
        if orch.get("native_orchestrator") is True:
            binding_text += "; native orchestrator: declared"
        elif orch.get("native_orchestrator") is False:
            binding_text += "; native orchestrator: declared absent"
    else:
        binding_text = "standalone (default: not declared in the registry)"
    lines.append(f"Dispatcher Binding:  {binding_text}")

    # Owner decision 2026-11-30 (issue #3): resolved transient-subagent
    # policy of the project scenario (fail-closed: not declared -> disabled).
    sub_policy = report.get("subagents")
    if sub_policy is None:
        sub_text = "unresolved (no registry context)"
    elif sub_policy.get("policy") == "enabled":
        sub_text = "enabled (declared in the scenario)"
    elif sub_policy.get("source") == "registry":
        sub_text = "disabled (declared in the scenario)"
    else:
        sub_text = "disabled (not declared in the scenario; default)"
    lines.append(f"Transient Subagents:  {sub_text}")

    # Wave U lane U3: the effective interaction mode of the target
    # installation (fail-closed: anything that cannot run is route).
    resolved_mode = report.get("interaction_mode")
    if resolved_mode is None:
        mode_text = "unresolved (no registry context)"
    elif resolved_mode.get("source") == "default":
        mode_text = "route (default: not declared in the registry)"
    elif resolved_mode.get("source") == "fallback":
        mode_text = f"route (fallback: {resolved_mode.get('note', '')})"
    else:
        mode_text = f"{resolved_mode.get('mode')} (declared in the registry)"
    lines.append(f"Interaction Mode:   {mode_text}")

    if len(report.get("installations", {})) >= 2:
        if report.get("cross_harness_divergence"):
            asym_str = ", ".join(
                f"{r['role_id']}: {r['present_in']}"
                for r in report.get("asymmetric_roles", [])
            )
            lines.append(f"Cross-Harness Roles: asymmetric ({asym_str})")
        else:
            lines.append("Cross-Harness Roles: symmetric")

    if report.get("latest_init_report"):
        ir = report["latest_init_report"]
        lines.append(f"Latest Init Report: {ir.get('run_id')} (status: {ir.get('status')})")

    runtime_ctx = report.get("runtime_context", {})
    if runtime_ctx.get("host_mismatch_warning"):
        lines.append(f"Host Mismatch:      [WARNING] {runtime_ctx['host_mismatch_warning']}")

    lines.extend([
        "",
        "Capability Matrix:",
    ])
    for cap, info in report["capabilities"].items():
        status_marker = "[OK]" if info["status"] == "available" else "[--]"
        lines.append(f"  {status_marker} {cap:<18}: {info['status']} ({info['detail']})")

    if report["foreign_instructions"]:
        lines.append("")
        lines.append(f"Foreign Instructions Detected: {', '.join(report['foreign_instructions'])}")

    if report["missing_components"]:
        lines.append("")
        lines.append("Missing Components:")
        for mc in report["missing_components"]:
            lines.append(f"  - {mc}")

    if report["conflicts"]:
        lines.append("")
        lines.append("Conflicts / Issues:")
        for conf in report["conflicts"]:
            lines.append(f"  - {conf}")

    lines.append("===========================================================")
    return "\n".join(lines)


def main() -> int:
    # Deterministic output encoding: section-symbol diagnostics (audit refs)
    # must reach consumers as UTF-8 regardless of the Windows console/pipe
    # code page (cp1251 would otherwise emit bare 0xA7 bytes).
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="Meta-Project Deterministic Repository Inspection Utility (Zero External Dependencies, Python 3.10+ stdlib)"
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Path to repository or subproject root (defaults to current working directory).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output inspection result in machine-readable JSON format.",
    )
    parser.add_argument(
        "--harness",
        default=None,
        help="Target execution harness identifier (e.g., antigravity, zcode, or auto).",
    )
    parser.add_argument(
        "--installation",
        default=None,
        help="Target concrete installation identifier (e.g., ag-main, zc-main).",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help=(
            "Strict audit assertion (Wave I §6.1): for the duration of the "
            "inspection call, a stdlib audit hook refuses any "
            "write/append/move/delete targeting a path inside the audited "
            "repository (READ_ONLY_VIOLATION envelope, rc != 0, no "
            "traceback). Covers the inspection call ONLY — report "
            "formatting and emission afterwards are not guarded. Pure-read "
            "runs are byte-identical with and without the flag."
        ),
    )
    parser.add_argument(
        "--facts-digest",
        action="store_true",
        help=(
            "Print a deterministic compact JSON facts digest of the "
            "repository instead of the full report: facts_digest_version, "
            "classified state, per-slice sha256 for the 5 knowledge slices "
            "and the registry (absent slice -> null), capability matrix "
            "(per-dimension status), and the harness/installation echo. "
            "Byte-stable for identical inputs. Composable with "
            "--harness/--installation; the digest describes the REPOSITORY, "
            "not the runtime — without --harness/--installation it is still "
            "emitted, with state CONTEXT_UNRESOLVED for an otherwise healthy "
            "repository. Read-only: no disk cache is written — stash the "
            "output and diff it later."
        ),
    )

    args = parser.parse_args()
    repo_path = Path(args.repo_root)

    target_harness = args.harness
    if target_harness and target_harness.lower() == "auto":
        target_harness = detect_host_harness()
        args.harness = target_harness

    # Wave I §6.1: --read-only is an enforced assertion, not a label. The
    # audit hook guards exactly the inspection call; without the flag the
    # run flow is untouched (nullcontext), so output stays byte-identical.
    guard = (
        enforce_read_only(repo_path) if args.read_only else contextlib.nullcontext()
    )
    try:
        with guard:
            report = inspect_repository(
                repo_root=repo_path,
                target_harness=target_harness,
                target_installation=args.installation,
            )
    except ReadOnlyViolation as exc:
        sys.stderr.write(_error_envelope(
            "READ_ONLY_VIOLATION",
            str(repo_path),
            "--read-only assertion fired: a write/move/delete targeted the "
            "audited repository during the inspection call",
            "zero write operations targeting the repository during inspection",
            str(exc),
            "remove or relocate the offending write; --read-only inspection "
            "must be a pure read",
        ) + "\n")
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    # Wave E diagnostic notice (presentation only): a CONTEXT_UNRESOLVED
    # state is a canonical unresolved-context condition; the stdout report
    # and rc=0 are unchanged.
    if report["state"] == "CONTEXT_UNRESOLVED":
        sys.stderr.write(_error_envelope(
            "CONTEXT_UNRESOLVED",
            ".agents/meta-project.json",
            "runtime context not resolved from a healthy installation",
            "an explicit --harness/--installation pair registered active "
            "in the registry",
            "no runtime context supplied or resolvable; refusing to "
            "silently adopt an arbitrary active installation",
            "specify --harness <id> matching your ACTUAL agent host runtime "
            "(e.g. antigravity, zcode, cursor, claude-code). DO NOT copy an active "
            "harness from .agents/meta-project.json! If your harness is not yet "
            "registered, this will correctly trigger HEALTHY_NEW_HARNESS.",
        ) + "\n")

    mismatch_warning = report.get("runtime_context", {}).get("host_mismatch_warning")
    if mismatch_warning:
        sys.stderr.write(f"[WARNING] {mismatch_warning}\n")

    if args.facts_digest:
        # Wave G Lane I: the digest is the whole payload (compact, sorted,
        # fixed separators — byte-stable for identical inputs).
        print(json.dumps(
            compute_facts_digest(repo_path, report),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ))
        return 0

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_human_report(report))

    return 0


if __name__ == "__main__":
    sys.exit(main())
