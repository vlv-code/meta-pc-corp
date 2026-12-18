#!/usr/bin/env python3
"""
scripts/_report_models.py

Schemas, constants, fingerprinting helpers, and validation engines
for report generation and intake (ADR #22 submodule).
Pure Python 3.10+ standard library, zero external dependencies.
"""

from __future__ import annotations

import datetime
import hashlib
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # shared helpers (ADR #22): package-style import (tests: from
    # scripts._report_models import ...)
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
    )
except ImportError:  # direct script execution: python scripts/_report_models.py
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
    )

# Re-export marker (ADR #22 single source of truth): the six scenario
# validation tables live ONLY in scripts/_common.py; manage_reports.py and
# _report_intake.py import them through this module, so they are re-exported
# (not redefined) here. Wave S also re-exports VALID_DISPATCHER_BINDINGS,
# Wave U VALID_INTERACTION_MODES.
__all__ = [
    "VALID_COLLABORATION_MODELS",
    "VALID_DELEGATION_LEVELS",
    "VALID_DEPLOYMENT_MODES",
    "VALID_DISPATCHER_BINDINGS",
    "VALID_HANDOFF_RELAY_POLICIES",
    "VALID_INTERACTION_MODES",
    "VALID_LAUNCH_ACTIVATIONS",
    "VALID_NATIVE_SESSION_STATUSES",
    "VALID_SCENARIO_PROFILES",
    "VALID_SUBAGENT_POLICIES",
    "VALID_VERIFICATION_POLICIES",
    "validate_dispatcher_binding_recommendation",
    "validate_interaction_mode_recommendation",
    "validate_launch_section",
    "validate_native_sessions_capability",
]

# Wave F M10: the exact supported schema enumeration. The previous
# major-prefix acceptance ("1.*") let unsupported versions such as
# "1.9.9" through validation.
SUPPORTED_SCHEMA_VERSIONS = {"1.0", "1.1", "1.0.0", "1.1.0"}
VALID_REPORT_TYPES = {"init", "manage", "update", "tune"}
VALID_REPORT_STATUSES = {"completed", "awaiting_decision", "blocked"}
VALID_TUNE_DECISIONS = {"proposed", "accepted", "rejected"}

# Wave F M3: canonical staleness reason for an unverifiable git state.
GIT_STATE_UNAVAILABLE_REASON = "git state unavailable"

# Wave S: native-session orchestration contracts. environment.capabilities
# is otherwise free-form; only the optional native_sessions capability is
# policed here. The launch section of a manage report uses the closed key
# sets below and reuses VALID_DISPATCHER_BINDINGS for launch.binding. Wave U
# adds the optional launch.interaction_mode echo (absent = route; whether
# the echo matches the registry is checked at save time, not here).
VALID_NATIVE_SESSION_STATUSES = {"available", "unavailable", "untested"}
VALID_LAUNCH_ACTIVATIONS = {"verified", "needs_attention", "failed", "skipped"}
LAUNCH_FIELDS = ("binding", "models", "roles", "interaction_mode")
LAUNCH_ROLE_FIELDS = ("session_id", "model", "activation", "attempts", "detail")
MAX_MODEL_ID_LENGTH = 4096

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
# Wave F M2: a commit SHA handed to a git subprocess must be exactly a
# 40-character hex digest; anything else (notably values starting with
# "--") would be parsed as a git OPTION (argv injection).
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
# Wave S: launch role session ids ("sess_..." / "session_..." followed by
# at least one safe character).
_SESSION_ID_RE = re.compile(r"^(?:sess|session)_[A-Za-z0-9._-]+$")
# Lane N2 (D4, plan 10.10): an Antigravity conversation id is a UUID. The
# launch section records the harness's session/conversation handle under the
# same session_id key; the harness knowledge is this table, not a branch.
_CONVERSATION_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
LAUNCH_ID_PATTERNS = {"antigravity": _CONVERSATION_ID_RE}


def _launch_session_id_re(harness: Optional[str]):
    """The session-id pattern a harness's launch records must match. An
    antigravity installation records a conversation id (UUID); any other known
    harness the Wave S session id; None (absent or unknown) accepts either."""
    if harness == "antigravity":
        return _CONVERSATION_ID_RE
    if harness is None:
        return None
    return _SESSION_ID_RE

# Essential decision inputs fingerprinted into every report (audit §5
# freshness). Reports and runtime logs are intentionally excluded.
ESSENTIAL_INPUT_PATHS = (
    ".agents/meta-project.json",
    ".agents/project_knowledge/boundaries.md",
    "AGENTS.md",
)

# The registry is the one essential input a manage operation may legitimately
# change (it deploys roles + bindings). Wave D T2.1 admits a registry delta
# ONLY when it is exactly covered by the operation's declared changes[].
REGISTRY_PATH = ".agents/meta-project.json"

# Declared-delta vocabulary (Wave D T2.1): the only registry mutations a
# manage operation may declare and have admitted at intake. Wave J adds the
# installation-level `set_orchestration` kind (an installation `orchestration`
# block change; declared as {"kind": "set_orchestration", "installation":
# <id>} with NO role_id and NO path).
VALID_MANAGE_CHANGE_KINDS = {"add_role", "disable", "archive", "set_orchestration"}
INSTALLATION_CHANGE_KINDS = {"set_orchestration"}
MANAGE_CHANGE_FIELDS = {"kind", "role_id", "installation", "path"}


def collect_input_fingerprints(repo_root: Path) -> Dict[str, Optional[str]]:
    """SHA-256 fingerprints of essential inputs; None marks a missing file."""
    fingerprints: Dict[str, Optional[str]] = {}
    for rel in ESSENTIAL_INPUT_PATHS:
        path = Path(repo_root) / rel
        if path.is_file():
            try:
                digest = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            except OSError:
                digest = None
            fingerprints[rel] = digest
        else:
            fingerprints[rel] = None
    return fingerprints


def normalize_input_fingerprints(
    fingerprints: Any,
) -> Optional[Dict[str, Optional[str]]]:
    """
    Normalize input_fingerprints into a canonical mapping of path -> sha256_digest.

    Accepts:
      - dict[str, str | None]: returns dict after validating keys and values.
      - list[dict]: transforms [{'path': p, 'sha256': s}, ...] into {p: s}.
        If an element lacks 'path' or 'sha256' or either is not a str -> fail-closed (returns None).
    Returns None if input is invalid/malformed/unsupported.
    """
    if isinstance(fingerprints, dict):
        normalized: Dict[str, Optional[str]] = {}
        for k, v in fingerprints.items():
            if not isinstance(k, str):
                return None
            if not (v is None or isinstance(v, str)):
                return None
            normalized[k] = v
        return normalized

    if isinstance(fingerprints, list):
        normalized = {}
        for item in fingerprints:
            if not isinstance(item, dict):
                return None
            if "path" not in item or "sha256" not in item:
                return None
            p = item["path"]
            s = item["sha256"]
            if not isinstance(p, str) or not isinstance(s, str):
                return None
            normalized[p] = s
        return normalized

    return None


normalize_fingerprints = normalize_input_fingerprints


def generate_run_id(prefix: str = "") -> str:
    """Generate deterministic UTC timestamp + short UUID run identifier."""
    now = datetime.datetime.now(datetime.timezone.utc)
    ts = now.strftime("%Y%m%dT%H%M%SZ")
    uid = uuid.uuid4().hex[:8]
    return f"{prefix}{ts}-{uid}" if not prefix else f"{prefix}-{ts}-{uid}"


def _require_safe_identifier(value: str, label: str) -> str:
    """
    Path safety for identifiers that build report paths (audit §5, Wave F
    SEC-3): non-empty, a bare filename (no directory components), no '..'
    traversal, no path separators. The exact contract of the run_id check
    in save_report, applied to installation_id / init_run_id /
    report_type. Raises ValueError on refusal.
    """
    value = str(value)
    if (
        not value
        or value != Path(value).name
        or ".." in value
        or "/" in value
        or "\\" in value
    ):
        raise ValueError(f"Unsafe {label} refused: {value!r}")
    return value


def _require_commit_sha(commit_sha: str, context: str) -> Optional[str]:
    """
    Wave F M2: validate a commit SHA BEFORE it is handed to a git
    subprocess. Returns an error message on refusal, None when safe.
    Values starting with '-' would be parsed as git options (argv
    injection class).
    """
    sha = str(commit_sha or "").strip()
    if not _COMMIT_SHA_RE.fullmatch(sha):
        return (
            f"unsafe commit_sha refused in {context}: {commit_sha!r} "
            "(must be a 40-character hex SHA; values starting with '-' "
            "would be parsed as git options)"
        )
    return None


def get_git_state(repo_root: Path) -> Dict[str, Any]:
    """
    Extract current git state without external dependencies.

    Wave F M3 (fail-closed): any git subprocess failure (exception or
    nonzero exit at any of the three call sites) is recorded in
    'git_state_error' instead of being silently swallowed into a fake
    'clean / unknown-commit' state. 'is_clean' is False whenever the
    state could not be fully determined — an unqueryable repository is
    never reported as clean.
    """
    commit_sha = "unknown"
    branch = "unknown"
    is_clean = True
    modified_files: List[str] = []
    errors: List[str] = []

    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            commit_sha = proc.stdout.strip()
        else:
            errors.append(f"git rev-parse HEAD failed (rc={proc.returncode})")
    except Exception as exc:
        errors.append(f"git rev-parse HEAD failed: {exc}")

    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            branch = proc.stdout.strip()
        else:
            errors.append(
                f"git rev-parse --abbrev-ref HEAD failed (rc={proc.returncode})"
            )
    except Exception as exc:
        errors.append(f"git rev-parse --abbrev-ref HEAD failed: {exc}")

    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "-z"],
            cwd=str(repo_root),
            capture_output=True,
            timeout=5,
        )
        if proc.returncode == 0:
            raw_entries = proc.stdout.split(b"\x00")
            # Wave F M9: porcelain -z rename/copy entries carry TWO path
            # fields — "XY NEW\0OLD\0" (non-z form: "R old -> new"). The # PRIVACY-WAIVE: DOMAIN_ACCOUNT
            # field following a rename/copy entry is the ORIGIN path with
            # no XY prefix; it must be consumed as the rename source and
            # never parsed as an independent entry (which previously left
            # sliced garbage in modified_files). The recorded path is the
            # NEW working-tree path so staleness sees renamed inputs.
            pending_origin = False
            for entry in raw_entries:
                if not entry:
                    continue
                if pending_origin:
                    pending_origin = False
                    continue
                status_letters = entry[:2]
                path_str = entry[3:].decode("utf-8", errors="replace")
                if path_str:
                    modified_files.append(path_str.replace("\\", "/"))
                if len(entry) >= 2 and any(
                    letter in (ord("R"), ord("C"))
                    for letter in status_letters
                ):
                    pending_origin = True
            is_clean = len(modified_files) == 0
        else:
            errors.append(
                f"git status --porcelain failed (rc={proc.returncode})"
            )
    except Exception as exc:
        errors.append(f"git status --porcelain failed: {exc}")

    if errors:
        is_clean = False

    return {
        "commit_sha": commit_sha,
        "branch": branch,
        "is_clean": is_clean,
        "modified_files": modified_files,
        "git_state_error": "; ".join(errors) if errors else None,
    }


def _validate_input_fingerprints(fingerprints: Any) -> List[str]:
    """
    Shape validation for the input_fingerprints mapping (Wave F M6): must
    be non-empty and cover every essential input; values are sha256 hex
    digests or null (null = file absent at fingerprinting time).
    """
    problems: List[str] = []
    norm = normalize_input_fingerprints(fingerprints)
    if norm is None or not norm:
        problems.append(
            "Completed init/manage report must carry a non-empty "
            "'input_fingerprints' mapping of essential decision inputs "
            "(audit §5 freshness; Wave F M6)"
        )
        return problems
    missing = [
        rel for rel in ESSENTIAL_INPUT_PATHS if rel not in norm
    ]
    if missing:
        problems.append(
            "input_fingerprints must cover the essential decision inputs; "
            "missing: " + ", ".join(missing)
        )
    malformed = [
        str(rel)
        for rel, value in norm.items()
        if not (
            value is None
            or (
                isinstance(value, str)
                and _SHA256_HEX_RE.fullmatch(value)
            )
        )
    ]
    if malformed:
        problems.append(
            "input_fingerprints values must be null or a 64-character "
            "lowercase sha256 hex digest; malformed: "
            + ", ".join(sorted(malformed))
        )
    return problems


def _is_valid_model_id(model: Any) -> bool:
    """
    Wave S: a model id is a non-empty str of at most MAX_MODEL_ID_LENGTH
    characters with no surrounding whitespace.
    """
    return (
        isinstance(model, str)
        and 1 <= len(model) <= MAX_MODEL_ID_LENGTH
        and model == model.strip()
    )


def validate_native_sessions_capability(capabilities: Any) -> List[str]:
    """
    Wave S: shape validation for environment.capabilities of an init
    report. Only the optional native_sessions capability is policed — all
    other capabilities are free-form and must pass unchecked. Returns a
    list of human-readable error strings (empty when valid).
    """
    if not isinstance(capabilities, dict) or "native_sessions" not in capabilities:
        return []
    errors: List[str] = []
    value = capabilities["native_sessions"]
    if not isinstance(value, dict):
        return [
            "environment.capabilities.native_sessions must be an object "
            f"with a 'status', got {value!r}"
        ]
    status = value.get("status")
    if status not in VALID_NATIVE_SESSION_STATUSES:
        errors.append(
            f"environment.capabilities.native_sessions.status {status!r} "
            f"is unsupported (allowed: {sorted(VALID_NATIVE_SESSION_STATUSES)})"
        )
    if status == "available":
        detail = value.get("detail")
        if not (isinstance(detail, str) and detail.strip()):
            errors.append(
                "environment.capabilities.native_sessions requires a "
                "non-empty 'detail' when status is 'available'"
            )
    return errors


def validate_dispatcher_binding_recommendation(
    recommendations: Any,
    capabilities: Any,
) -> List[str]:
    """
    Wave S: recommendations_for_manage.dispatcher_binding of an init
    report must be one of VALID_DISPATCHER_BINDINGS, and the value
    'orchestrator-hosted' is legal only when the same report observed the
    native_sessions capability (status 'available'). Returns a list of
    human-readable error strings (empty when valid).
    """
    if not isinstance(recommendations, dict) or "dispatcher_binding" not in recommendations:
        return []
    binding = recommendations["dispatcher_binding"]
    if binding not in VALID_DISPATCHER_BINDINGS:
        return [
            f"recommendations_for_manage.dispatcher_binding {binding!r} is "
            f"unsupported (allowed: {list(VALID_DISPATCHER_BINDINGS)})"
        ]
    if binding == "orchestrator-hosted":
        # The capability counts as observed only under its own key. A status
        # sitting directly on environment.capabilities is not an observation.
        native = (
            capabilities.get("native_sessions")
            if isinstance(capabilities, dict)
            else None
        )
        if not (isinstance(native, dict) and native.get("status") == "available"):
            return [
                "recommendations_for_manage.dispatcher_binding "
                "'orchestrator-hosted' requires the observed native_sessions "
                "capability (status 'available') in the same init report"
            ]
    return []


def validate_interaction_mode_recommendation(
    recommendations: Any,
    scenario: Any,
) -> List[str]:
    """
    Wave U: recommendations_for_manage.interaction_mode of an init report
    must be one of VALID_INTERACTION_MODES. 'chain' is legal only next to
    the 'orchestrator-hosted' binding recommendation of the same report and
    an enabled handoff relay in the agreed scenario (rule T3 of the Wave U
    plan). An absent key passes: reports from before the wave stay valid.
    Returns a list of human-readable error strings (empty when valid).
    """
    if not isinstance(recommendations, dict) or "interaction_mode" not in recommendations:
        return []
    mode = recommendations["interaction_mode"]
    if mode not in VALID_INTERACTION_MODES:
        return [
            f"recommendations_for_manage.interaction_mode {mode!r} is "
            f"unsupported (allowed: {list(VALID_INTERACTION_MODES)})"
        ]
    if mode != "chain":
        return []
    if recommendations.get("dispatcher_binding") != "orchestrator-hosted":
        return [
            "recommendations_for_manage.interaction_mode 'chain' requires "
            "recommendations_for_manage.dispatcher_binding "
            "'orchestrator-hosted' in the same init report"
        ]
    relay = scenario.get("handoff_relay") if isinstance(scenario, dict) else None
    if relay != "enabled":
        return [
            "recommendations_for_manage.interaction_mode 'chain' requires "
            "scenario handoff_relay 'enabled' in the same init report"
        ]
    return []


def validate_launch_section(
    launch: Any,
    bindings: Any,
    installation_id: str,
    harness: Optional[str] = None,
) -> List[str]:
    """
    Wave S: closed-shape validation of the optional manage-report `launch`
    section (native session orchestration). Closed key sets at both levels,
    binding fixed to 'orchestrator-hosted', models/roles covering the same
    role ids, per-role launch records with the activation enum and the
    session-id pattern, and every launched role bound on the report's
    installation. Returns a list of human-readable error strings (empty
    when valid).
    """
    if not isinstance(launch, dict):
        return [f"launch must be an object, got {launch!r}"]

    errors: List[str] = []
    models: Any = launch.get("models")
    roles: Any = launch.get("roles")
    models_map: Dict[Any, Any] = models if isinstance(models, dict) else {}

    unknown = sorted(set(launch) - set(LAUNCH_FIELDS))
    for key in unknown:
        errors.append(
            f"launch carries unsupported field {key!r} "
            f"(allowed: {', '.join(LAUNCH_FIELDS)})"
        )

    binding = launch.get("binding")
    if binding != "orchestrator-hosted":
        errors.append(
            f"launch.binding must be exactly 'orchestrator-hosted', "
            f"got {binding!r}"
        )

    # Wave U: the echo of the mode the roles were launched under. Absent
    # means route; an explicit null is refused like any other non-mode.
    if "interaction_mode" in launch and launch["interaction_mode"] not in VALID_INTERACTION_MODES:
        errors.append(
            f"launch.interaction_mode {launch['interaction_mode']!r} is "
            f"unsupported (allowed: {list(VALID_INTERACTION_MODES)})"
        )

    if not (isinstance(models, dict) and models):
        errors.append(
            "launch.models must be a non-empty object mapping role id to "
            f"model id, got {models!r}"
        )
    else:
        for role_id, model in models.items():
            if not (isinstance(role_id, str) and role_id):
                errors.append(
                    "launch.models keys must be non-empty role id strings, "
                    f"got {role_id!r} (launch.models)"
                )
            if not _is_valid_model_id(model):
                errors.append(
                    f"launch.models[{role_id!r}] must be a model id of 1.."
                    f"{MAX_MODEL_ID_LENGTH} characters without surrounding "
                    f"whitespace, got {model!r}"
                )

    if not isinstance(roles, dict):
        errors.append(
            "launch.roles must be an object mapping role id to launch "
            f"record, got {roles!r}"
        )
    elif isinstance(models, dict) and set(models) != set(roles):
        errors.append(
            "launch.models and launch.roles must cover the same role ids "
            f"(launch.models: {sorted(map(str, models))}; "
            f"launch.roles: {sorted(map(str, roles))})"
        )

    if isinstance(roles, dict):
        for role_id, record in roles.items():
            name = role_id if isinstance(role_id, str) else repr(role_id)
            if not isinstance(record, dict):
                errors.append(
                    f"launch.roles[{name!r}] must be an object, got {record!r}"
                )
                continue
            unknown_role = sorted(set(record) - set(LAUNCH_ROLE_FIELDS))
            for key in unknown_role:
                errors.append(
                    f"launch.roles[{name!r}] carries unsupported field "
                    f"{key!r} (allowed: {', '.join(LAUNCH_ROLE_FIELDS)})"
                )
            activation = record.get("activation")
            if activation not in VALID_LAUNCH_ACTIVATIONS:
                errors.append(
                    f"launch.roles[{name!r}].activation {activation!r} is "
                    f"unsupported (allowed: {sorted(VALID_LAUNCH_ACTIVATIONS)})"
                )
            session_id = record.get("session_id")
            id_re = _launch_session_id_re(harness)
            if activation == "skipped":
                # No launch was attempted, so no chat exists.
                session_ok = "session_id" not in record or session_id is None
            elif id_re is None:
                session_ok = isinstance(session_id, str) and bool(
                    _SESSION_ID_RE.fullmatch(session_id)
                    or _CONVERSATION_ID_RE.fullmatch(session_id)
                )
            else:
                session_ok = isinstance(session_id, str) and bool(
                    id_re.fullmatch(session_id)
                )
            if not session_ok:
                handle = (
                    "conversation id" if harness == "antigravity" else "session id"
                )
                shown = (id_re or _SESSION_ID_RE).pattern
                errors.append(
                    f"launch.roles[{name!r}].session_id must be a {handle} "
                    f"matching {shown} for every activation "
                    f"but 'skipped', and must be absent or null when the "
                    f"activation is 'skipped', got {session_id!r}"
                )
            model = record.get("model")
            if not _is_valid_model_id(model) or model != models_map.get(role_id):
                errors.append(
                    f"launch.roles[{name!r}].model must be a valid model id "
                    f"equal to launch.models[{name!r}] "
                    f"({models_map.get(role_id)!r}), got {model!r}"
                )
            if "attempts" in record:
                attempts = record["attempts"]
                if (
                    not isinstance(attempts, int)
                    or isinstance(attempts, bool)
                    or attempts < 0
                ):
                    errors.append(
                        f"launch.roles[{name!r}].attempts must be a "
                        f"non-negative integer, got {attempts!r}"
                    )
                elif activation != "skipped" and attempts == 0:
                    errors.append(
                        f"launch.roles[{name!r}].attempts must be >= 1 "
                        f"unless activation is 'skipped', got {attempts!r}"
                    )
            elif activation != "skipped":
                errors.append(
                    f"launch.roles[{name!r}].attempts is required unless "
                    f"activation is 'skipped'"
                )
            if "detail" in record and not isinstance(record["detail"], str):
                errors.append(
                    f"launch.roles[{name!r}].detail must be a string, "
                    f"got {record['detail']!r}"
                )

    if isinstance(bindings, dict) and isinstance(roles, dict):
        for role_id in roles:
            name = role_id if isinstance(role_id, str) else repr(role_id)
            installation_bindings = bindings.get(role_id)
            entry = (
                installation_bindings.get(installation_id)
                if isinstance(installation_bindings, dict)
                else None
            )
            if not isinstance(entry, dict):
                errors.append(
                    f"launch role {name!r} must carry a bindings entry for "
                    f"installation {installation_id!r} in bindings"
                )

    return errors


def validate_report(
    data: Dict[str, Any],
    expected_type: Optional[str] = None,
    allow_legacy_fingerprints: bool = False,
) -> List[str]:
    """
    Validate report structure and schemas against fail-closed invariants.

    Wave F M6: completed init/manage reports must carry
    'input_fingerprints' covering the essential decision inputs. The check
    is STRICT by default (new reports: verify CLI, save_report, intake).
    Backward compatibility: callers that merely READ persisted reports
    (report directory resolution via find_latest_report) pass
    allow_legacy_fingerprints=True so legacy completed reports created
    before fingerprinting remain readable — they are surfaced with their
    recorded data and judged by the staleness legacy safeguards instead of
    being hidden as corrupt documents. update/tune reports are unaffected
    this lane.
    """
    errors: List[str] = []

    if not isinstance(data, dict):
        return ["Report content must be a JSON object"]

    schema_version = str(data.get("schema_version", "")).strip()
    if not schema_version:
        errors.append("Missing required field 'schema_version'")
    elif schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        errors.append(
            f"Unsupported schema_version: '{schema_version}' "
            f"(allowed: {sorted(SUPPORTED_SCHEMA_VERSIONS)})"
        )

    report_type = str(data.get("report_type", "")).strip()
    if not report_type:
        errors.append("Missing required field 'report_type'")
    elif report_type not in VALID_REPORT_TYPES:
        errors.append(
            f"Invalid report_type: '{report_type}'. Allowed: {sorted(list(VALID_REPORT_TYPES))}"
        )
    elif expected_type and report_type != expected_type:
        errors.append(
            f"Expected report_type '{expected_type}', got '{report_type}'"
        )

    for field in [
        "project_id",
        "installation_id",
        "harness_id",
        "actor_id",
        "run_id",
    ]:
        val = str(data.get(field, "")).strip()
        if not val:
            errors.append(f"Missing required field '{field}'")

    status = str(data.get("status", "")).strip()
    if not status:
        errors.append("Missing required field 'status'")
    elif status not in VALID_REPORT_STATUSES:
        errors.append(
            f"Invalid status: '{status}'. Allowed: {sorted(list(VALID_REPORT_STATUSES))}"
        )

    git_state = data.get("git_state")
    if not isinstance(git_state, dict):
        errors.append("Missing or invalid field 'git_state' (must be an object)")

    # Wave F M6: freshness evidence is mandatory for completed init/manage
    # reports — without input_fingerprints the essential decision inputs
    # (registry, boundaries, passport) cannot be checked for drift.
    if (
        report_type in ("init", "manage")
        and status == "completed"
        and not allow_legacy_fingerprints
    ):
        errors.extend(_validate_input_fingerprints(data.get("input_fingerprints")))

    # Type-specific validation
    if report_type == "init":
        scenario = data.get("scenario")
        if not isinstance(scenario, dict):
            errors.append("Missing or invalid field 'scenario' in init report")
        else:
            profile = scenario.get("profile")
            if profile and profile not in VALID_SCENARIO_PROFILES:
                errors.append(
                    f"Invalid scenario profile: '{profile}'. Allowed: {sorted(list(VALID_SCENARIO_PROFILES))}"
                )
            subagents = scenario.get("subagents")
            if subagents is not None and subagents not in VALID_SUBAGENT_POLICIES:
                errors.append(
                    f"Invalid scenario subagents: '{subagents}'. "
                    f"Allowed: {sorted(list(VALID_SUBAGENT_POLICIES))}"
                )
            handoff_relay = scenario.get("handoff_relay")
            if handoff_relay is not None and handoff_relay not in VALID_HANDOFF_RELAY_POLICIES:
                errors.append(
                    f"Invalid scenario handoff_relay: '{handoff_relay}'. "
                    f"Allowed: {sorted(list(VALID_HANDOFF_RELAY_POLICIES))}"
                )
            # A completed report must carry a real agreement (audit §5): no
            # empty scenarios, no unresolved mandatory questions, no failed
            # mandatory checks hidden behind status 'completed'.
            if status == "completed":
                if not profile:
                    errors.append(
                        "Completed init report must carry an agreed scenario "
                        "('scenario.profile' missing or empty)"
                    )
                unresolved = scenario.get("unresolved_questions")
                if isinstance(unresolved, list) and unresolved:
                    errors.append(
                        "Completed init report must not contain unresolved "
                        "scenario questions"
                    )

        # Wave S: optional native-sessions capability observation and
        # dispatcher binding recommendation (additive; absent keys pass).
        environment = data.get("environment")
        capabilities = (
            environment.get("capabilities")
            if isinstance(environment, dict)
            else None
        )
        errors.extend(validate_native_sessions_capability(capabilities))
        errors.extend(
            validate_dispatcher_binding_recommendation(
                data.get("recommendations_for_manage"), capabilities
            )
        )
        # Wave U: optional interaction-mode recommendation (additive; an
        # absent key passes).
        errors.extend(
            validate_interaction_mode_recommendation(
                data.get("recommendations_for_manage"), scenario
            )
        )

        if status == "completed" and isinstance(data.get("checks"), list):
            failed_required = [
                c.get("name", "<unnamed>")
                for c in data["checks"]
                if isinstance(c, dict)
                and c.get("status") in ("fail", "failed", "error")
            ]
            if failed_required:
                errors.append(
                    "Completed init report contains failed checks: "
                    + ", ".join(failed_required)
                )

        readiness = data.get("next_step_readiness")
        if not isinstance(readiness, dict):
            errors.append(
                "Missing or invalid field 'next_step_readiness' in init report"
            )

    elif report_type == "manage":
        init_run_id = str(data.get("init_run_id", "")).strip()
        if not init_run_id:
            errors.append(
                "Missing required field 'init_run_id' in manage report"
            )

        roles = data.get("roles")
        if not isinstance(roles, dict):
            errors.append("Missing or invalid field 'roles' in manage report")

        bindings = data.get("bindings")
        if not isinstance(bindings, dict):
            errors.append("Missing or invalid field 'bindings' in manage report")

        # Wave S: optional launch section (native session orchestration).
        if "launch" in data:
            errors.extend(
                validate_launch_section(
                    data.get("launch"),
                    data.get("bindings"),
                    str(data.get("installation_id", "")),
                    data.get("harness_id"),
                )
            )

    elif report_type == "update":
        versions = data.get("versions")
        if (
            not isinstance(versions, dict)
            or not str(versions.get("before", "")).strip()
        ):
            errors.append(
                "Missing or invalid field 'versions' in update report "
                "(must be an object with non-empty 'before' and 'after')"
            )
        else:
            after = versions.get("after")
            if isinstance(after, dict):
                if (
                    not str(after.get("framework_version", "")).strip()
                    or not str(after.get("commit_sha", "")).strip()
                ):
                    errors.append(
                        "Invalid field 'versions.after' in update report "
                        "(object must carry non-empty 'framework_version' and 'commit_sha')"
                    )
            elif not str(after or "").strip():
                errors.append(
                    "Missing or invalid field 'versions' in update report "
                    "(must be an object with non-empty 'before' and 'after')"
                )

        source = data.get("source")
        if not isinstance(source, dict):
            errors.append(
                "Missing or invalid field 'source' in update report "
                "(must be an object)"
            )
        else:
            for sub_field in ("ref", "commit_sha", "origin"):
                if not str(source.get(sub_field, "")).strip():
                    errors.append(
                        f"Missing or invalid field 'source.{sub_field}' "
                        "in update report"
                    )

        affected = data.get("affected_components")
        if not isinstance(affected, list) or not affected:
            errors.append(
                "Missing or invalid field 'affected_components' in update "
                "report (must be a non-empty list)"
            )

        conflicts = data.get("conflicts")
        if status == "completed" and isinstance(conflicts, list) and conflicts:
            errors.append(
                "Completed update report must not carry unresolved conflicts: "
                "use status 'awaiting_decision' until conflicts are resolved"
            )

    elif report_type == "tune":
        proposals = data.get("proposals")
        if not isinstance(proposals, list) or not proposals:
            errors.append(
                "Missing or invalid field 'proposals' in tune report "
                "(must be a non-empty list)"
            )
        else:
            for idx, proposal in enumerate(proposals):
                if not isinstance(proposal, dict):
                    errors.append(
                        f"Invalid proposal at index {idx} in tune report "
                        "(must be an object)"
                    )
                    continue
                decision = str(proposal.get("decision", "")).strip()
                if not decision:
                    errors.append(
                        f"Proposal {idx} in tune report is missing required "
                        "field 'decision'"
                    )
                elif decision not in VALID_TUNE_DECISIONS:
                    errors.append(
                        f"Invalid decision '{decision}' for proposal {idx} in "
                        f"tune report. Allowed: {sorted(list(VALID_TUNE_DECISIONS))}"
                    )
                if (
                    decision == "rejected"
                    and not str(proposal.get("rationale", "")).strip()
                ):
                    errors.append(
                        f"Rejected proposal {idx} in tune report must carry "
                        "a non-empty 'rationale'"
                    )
                if status == "completed" and decision in ("", "proposed"):
                    errors.append(
                        f"Completed tune report requires a recorded decision "
                        f"for every proposal; proposal {idx} is undecided"
                    )

    return errors


def verify_update_report(data: Dict[str, Any]) -> List[str]:
    """Validate an update report document against schema and semantic invariants."""
    return validate_report(data, expected_type="update")
