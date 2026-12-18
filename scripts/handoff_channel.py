#!/usr/bin/env python3
"""
Handoff Relay Inbox & Claude Code Channel Provider CLI Utility.
Zero-dependency utility (pure Python 3.10+ standard library).

Provides a transport-independent local inbox of structured Handoff Packets
under ``<repo>/.agents/handoffs/<role_id>/{inbox,delivered}/`` plus an MCP
stdio channel provider (``serve``) declaring ``experimental["claude/channel"]``
for pushing packets into an interactive Claude Code session.

Commands:
    send    Queue a validated handoff packet into a target role's inbox.
    list    List pending (and optionally delivered) packets for a role.
    read    Print the body of a packet (the whole packet with --json).
    ack     Move a pending packet from inbox/ to delivered/.
    delivered  Sender-side: mark a packet the sender itself delivered.
    push    Sender-side: push a stored packet into an Antigravity role conversation via the agentapi CLI.
    serve   Run the stdio JSON-RPC 2.0 channel provider for a role.
    doctor  Inspect relay policy, print registration snippet, and self-test.

Wave S: ``delivered`` is the sender-side counterpart of ``ack`` for a provider
that pushes the packet text into the receiver's session itself
(``zcode-session``). A packet is sent before it is delivered (at-least-once).

Wave U: the chain protocol (``skills/relay-handoff/references/
chain-protocol.md``). ``send --kind handoff|escalation|rework`` names the kind
of a packet; ``--attempt`` is its fix round inside a budget of three;
``--roster`` names the launched role chats of the task; ``--mode`` is the
interaction mode the recorded dispatcher sets on its first packet. A packet
that names none of them is the Wave S packet. ``read --json`` prints the
whole packet and ``doctor`` states the effective interaction mode.

Fail-closed policy: every command except ``doctor`` requires a valid
``.agents/meta-project.json`` registry with ``scenario.handoff_relay`` set
to ``"enabled"``, valid role identifiers, and (where applicable) an admitted
active actor binding. On refusal, nothing is written and exit code is 2.

Exit codes: 0 ok; 2 refusal; 1 unexpected error.
"""

from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import math
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, TextIO, Tuple

try:  # shared helpers (ADR #22): package-style import
    from scripts._common import (
        DISPATCHER_ROLE_ID,
        VALID_DISPATCHER_BINDINGS,
        VALID_INTERACTION_MODES,
    )
    from scripts._common import _error_envelope
    from scripts._report_intake import find_latest_report
    from scripts.verify_identity import (
        evaluate_actor_admission,
        load_registry,
        resolve_conversation_identity,
        resolve_handoff_relay_policy,
        resolve_interaction_mode,
        validate_identity_registry,
    )
except ImportError:  # direct script execution: python scripts/handoff_channel.py
    from _common import (
        DISPATCHER_ROLE_ID,
        VALID_DISPATCHER_BINDINGS,
        VALID_INTERACTION_MODES,
    )
    from _common import _error_envelope
    from _report_intake import find_latest_report
    from verify_identity import (
        evaluate_actor_admission,
        load_registry,
        resolve_conversation_identity,
        resolve_handoff_relay_policy,
        resolve_interaction_mode,
        validate_identity_registry,
    )

SCHEMA_VERSION = "1.0.0"
DEFAULT_REGISTRY_REL = Path(".agents/meta-project.json")
HANDOFFS_REL = Path(".agents/handoffs")
REGISTRY_REF = ".agents/meta-project.json"
HANDOFFS_REF = ".agents/handoffs"
REFUSED_CODE = "HANDOFF_RELAY_REFUSED"

ROLE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
FACT_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
PACKET_ID_RE = re.compile(r"^h-[0-9a-f]{12}$")

# Wave S: providers through which the SENDER itself pushes the packet text
# into the receiver's session and then marks the packet delivered. The
# receiver's ``ack`` and the Claude channel server are the other two ways a
# packet reaches ``delivered/``. Lane N1 (Assignment 8) adds the Antigravity
# native carrier through the app's own agentapi CLI.
SENDER_DELIVERY_PROVIDERS = ("zcode-session", "antigravity-agentapi")

# The preconditions each sender provider holds, as data (lane N1, D1): the
# dispatcher binding it requires and the installation harness it requires
# (None = unconstrained). ``_require_provider_allowed`` walks this table, so a
# new provider is a row here, never a pile of new branches.
PROVIDER_PRECONDITIONS: Dict[str, Dict[str, Optional[str]]] = {
    "zcode-session": {"binding": "orchestrator-hosted", "harness": None},
    "antigravity-agentapi": {"binding": "orchestrator-hosted", "harness": "antigravity"},
}

# Wave U: the chain protocol. A verdict allows at most FIX_ROUNDS fix
# rounds; the round after them is an escalation to the intake dispatcher.
PACKET_KINDS = ("handoff", "escalation", "rework")
FIX_ROUNDS = 3
ROSTER_ENTRY_FIELDS = frozenset({"role", "session_id"})

MAX_SUBJECT_LEN = 200
MAX_BODY_LEN = 16384
MAX_CHANNEL_CONTENT_LEN = 12000
TRUNCATION_MARKER = "... [truncated]"

# Lane N1 (Assignment 8): the Antigravity native carrier. The message is the
# doorbell (D2) — the pointer line plus the subject; the packet stays the file
# the receiver reads. The transport refusal closes O8 by refusal until lane N4
# measures the batch wrapper. The CSRF token is never read by this module.
AG_CLI_NAME = "agentapi"
AG_CARRIER_REF = "antigravity-agentapi"
AG_MAX_MESSAGE_LEN = 8000  # conservative bound below the cmd.exe limit (8191)
AG_DEFAULT_TIMEOUT_SECONDS = 60
AG_REFUSED_CHARS = frozenset('&|<>^%!"()')  # cmd.exe metacharacters via the wrapper
AG_REFUSED_CONTROL = ("\n", "\r")
AG_ERROR_CAP = 500

DEFAULT_PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "meta-project-handoff", "version": "1.0.0"}

INSTRUCTIONS = (
    "Handoff packets from other meta-project roles arrive as "
    "notifications/claude/channel events carrying meta fields packet_id, "
    "from_role, skill, and authority (plus plan_ref when present). "
    "Obey authority strictly: notify_only = summarize and do not act until "
    "the user approves; approved_plan = act within the referenced plan; "
    "autonomous = act within your role boundaries. "
    "When finished, call handoff_reply with the packet_id, summary text, "
    "and verdict (pass, fail, or info)."
)

HANDOFF_REPLY_TOOL: Dict[str, Any] = {
    "name": "handoff_reply",
    "description": "Send the verdict back to the role that handed off a packet",
    "inputSchema": {
        "type": "object",
        "properties": {
            "packet_id": {
                "type": "string",
                "description": "Packet ID of the handoff being answered",
            },
            "text": {
                "type": "string",
                "description": "Summary or verdict body to deliver back",
            },
            "verdict": {
                "type": "string",
                "enum": ["pass", "fail", "info"],
                "description": "Optional verdict classification",
            },
        },
        "required": ["packet_id", "text"],
        "additionalProperties": False,
    },
}


class HandoffRelayRefusal(Exception):
    """Fail-closed refusal carrying the ADR error envelope fields (exit code 2)."""

    def __init__(
        self,
        file_ref: str,
        reason: str,
        expected: str,
        actual: str,
        next_step: str,
        details: Optional[List[str]] = None,
    ) -> None:
        super().__init__(reason)
        self.file_ref = file_ref
        self.reason = reason
        self.expected = expected
        self.actual = actual
        self.next_step = next_step
        self.details = details or []


# ---------------------------------------------------------------------------
# Repository, registry, and identity helpers
# ---------------------------------------------------------------------------
def resolve_repo_root(explicit: Optional[str]) -> Optional[Path]:
    """Resolve --repo-root or walk upward from cwd for .agents/meta-project.json."""
    if explicit:
        return Path(explicit).resolve()
    current = Path.cwd().resolve()
    while True:
        if (current / DEFAULT_REGISTRY_REL).is_file():
            return current
        if current.parent == current:
            return None
        current = current.parent


def locate_binding(
    registry: Dict[str, Any], actor_id: str
) -> Optional[Tuple[Dict[str, Any], str, str]]:
    """Locate the binding whose actor_id equals `actor_id`.
    Returns (binding, role_id, installation_id) or None."""
    roles = registry.get("roles") or {}
    if not isinstance(roles, dict):
        return None
    for role_id, role_data in roles.items():
        if not isinstance(role_data, dict):
            continue
        bindings = role_data.get("bindings") or {}
        if not isinstance(bindings, dict):
            continue
        for inst_id, binding in bindings.items():
            if isinstance(binding, dict) and binding.get("actor_id") == actor_id:
                return binding, str(role_id), str(inst_id)
    return None


def _require_repo_root(explicit: Optional[str]) -> Path:
    repo_root = resolve_repo_root(explicit)
    if repo_root is None:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "identity registry is missing or unreadable",
            f"{REGISTRY_REF} at or above the current directory",
            "no .agents/meta-project.json found on the upward walk",
            "run inside the repository or pass --repo-root explicitly",
        )
    return repo_root


def _load_and_validate_registry(repo_root: Path) -> Dict[str, Any]:
    registry, load_error = load_registry(repo_root)
    if load_error or registry is None:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "identity registry is missing or unreadable",
            f"readable JSON registry at {REGISTRY_REF}",
            load_error or "registry is None",
            "initialize or repair the registry via init-meta-project, then re-run",
        )
    valid, errors = validate_identity_registry(repo_root)
    if not valid:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "identity registry validation failed",
            "a schema-valid registry in sync with role profiles",
            f"{len(errors)} validation issue(s) detected",
            "repair the registry/profiles per the issues listed below, then re-run",
            details=[f"  * {error}" for error in errors],
        )
    return registry


def _require_relay_enabled(registry: Dict[str, Any]) -> None:
    policy_info = resolve_handoff_relay_policy(registry)
    if policy_info["policy"] != "enabled":
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "handoff relay is not enabled in the scenario",
            "scenario.handoff_relay == 'enabled'",
            f"policy={policy_info['policy']} (source={policy_info['source']})",
            "set scenario.handoff_relay to 'enabled' in .agents/meta-project.json",
        )


def _require_admitted_actor(
    registry: Dict[str, Any], actor_id: str
) -> Tuple[Dict[str, Any], str, str]:
    actor_clean = actor_id.strip()
    located = locate_binding(registry, actor_clean)
    if located is None:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "unknown actor_id",
            f"'{actor_clean}' present as a binding in {REGISTRY_REF}",
            f"no roles.<role>.bindings.<installation> entry matches '{actor_clean}'",
            "fix --from-actor or register the binding via manage-meta-project",
        )
    binding, role_id, inst_id = located
    denial = evaluate_actor_admission(registry, dict(binding, installation_id=inst_id))
    if denial:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            denial,
            "an 'active' binding on an 'active' installation",
            f"admission denied for '{actor_clean}'",
            "activate the binding/installation via manage-meta-project, then re-run",
        )
    return binding, role_id, inst_id


def _require_valid_role(
    registry: Dict[str, Any], role_id: str, flag_name: str
) -> str:
    if not role_id or not ROLE_ID_RE.match(role_id):
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            f"invalid role identifier for {flag_name}",
            "role id matching ^[a-z0-9][a-z0-9_-]*$",
            f"{flag_name}={role_id!r}",
            "pass a valid role id declared in .agents/meta-project.json",
        )
    roles = registry.get("roles") or {}
    if role_id not in roles:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            f"unknown role for {flag_name}",
            f"a role key declared under roles in {REGISTRY_REF}",
            f"role '{role_id}' not found in registry",
            "use a registered role id or add the role via manage-meta-project",
        )
    return role_id


def _declared_dispatcher_binding(
    registry: Dict[str, Any], installation_id: str
) -> Tuple[str, str]:
    """Wave S: the dispatcher binding declared on an installation, read the
    way the inspector reads it (inspect_meta_project.resolve_orchestration).
    Returns (binding, source): 'orchestrator-hosted' or 'standalone' with the
    source 'registry' (declared) or 'default' (absent block, explicit null or
    an unsupported value); ('invalid', 'invalid') when the block is not an
    object."""
    installations = registry.get("installations")
    entry = installations.get(installation_id) if isinstance(installations, dict) else None
    block = entry.get("orchestration") if isinstance(entry, dict) else None
    if block is None:
        return "standalone", "default"
    if not isinstance(block, dict):
        return "invalid", "invalid"
    binding = block.get("dispatcher_binding")
    if binding not in VALID_DISPATCHER_BINDINGS:
        return "standalone", "default"
    return binding, "registry"


def _installation_harness(registry: Dict[str, Any], installation_id: str) -> Optional[str]:
    """The ``harness_id`` an installation declares (lane N1); None when the
    installation or the field is absent."""
    installations = registry.get("installations")
    entry = installations.get(installation_id) if isinstance(installations, dict) else None
    harness = entry.get("harness_id") if isinstance(entry, dict) else None
    return harness if isinstance(harness, str) and harness else None


def _require_provider_allowed(
    registry: Dict[str, Any], via: str, from_inst: str
) -> None:
    """A sender-side provider may mark a packet delivered only where its own
    preconditions hold. The preconditions are data (``PROVIDER_PRECONDITIONS``,
    lane N1 D1): the dispatcher binding the provider requires and the
    installation harness it requires (``None`` = unconstrained).
    ``zcode-session`` drives role chats under ``orchestrator-hosted``;
    ``antigravity-agentapi`` drives role conversations through the app's own
    CLI on an Antigravity installation."""
    pre = PROVIDER_PRECONDITIONS.get(via)
    if pre is None:
        return
    required_binding = pre.get("binding")
    if required_binding is not None:
        binding, source = _declared_dispatcher_binding(registry, from_inst)
        if binding != required_binding:
            raise HandoffRelayRefusal(
                REGISTRY_REF,
                f"delivery provider '{via}' requires dispatcher binding "
                f"'{required_binding}'",
                f"installations.{from_inst}.orchestration.dispatcher_binding "
                f"== '{required_binding}'",
                f"binding={binding} (source: {source})",
                "the provider drives role sessions that only manage launches "
                "under that binding; use hook-inbox, or enable the binding "
                "via manage-meta-project",
            )
    required_harness = pre.get("harness")
    if required_harness is not None:
        actual_harness = _installation_harness(registry, from_inst)
        if actual_harness != required_harness:
            raise HandoffRelayRefusal(
                REGISTRY_REF,
                f"delivery provider '{via}' requires an installation on the "
                f"'{required_harness}' harness",
                f"installations.{from_inst}.harness_id == '{required_harness}'",
                f"harness_id={actual_harness!r} (installation {from_inst})",
                "the provider drives that harness's own agent interface; run "
                "the sender on an installation of that harness",
            )


def _validate_skill(repo_root: Path, skill: Optional[str]) -> Optional[str]:
    if skill is None:
        return None
    if (
        not skill
        or "/" in skill
        or "\\" in skill
        or ".." in skill
        or "\x00" in skill
        or skill in (".", "..")
    ):
        raise HandoffRelayRefusal(
            "skills",
            "invalid --skill directory name",
            "an existing skill directory name under skills/ or .agents/skills/",
            f"--skill={skill!r}",
            "pass an existing skill directory name without path separators",
        )
    root = repo_root.resolve()
    candidates = [
        (root / "skills", (root / "skills" / skill).resolve()),
        (root / ".agents" / "skills", (root / ".agents" / "skills" / skill).resolve()),
    ]
    for base, resolved in candidates:
        base_resolved = base.resolve()
        if resolved.parent == base_resolved and resolved.is_dir():
            return skill
    raise HandoffRelayRefusal(
        "skills",
        f"unknown skill '{skill}'",
        "an existing directory under <repo>/skills/ or <repo>/.agents/skills/",
        f"skill directory '{skill}' does not exist",
        "check available skills under skills/ or .agents/skills/ and re-run",
    )


def resolve_authority(registry: Dict[str, Any], plan_ref: Optional[str]) -> str:
    """Derive packet authority from scenario.delegation_level and plan_ref."""
    scenario = registry.get("scenario")
    delegation = scenario.get("delegation_level") if isinstance(scenario, dict) else None
    if delegation == "autonomous":
        return "autonomous"
    if delegation == "controlled":
        return "approved_plan" if plan_ref else "notify_only"
    return "notify_only"


# ---------------------------------------------------------------------------
# Input validation & packet storage helpers
# ---------------------------------------------------------------------------
def _validate_subject(raw: Optional[str]) -> str:
    if raw is None:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--subject is required",
            "single-line text of 1..200 characters",
            "missing --subject",
            "re-run with --subject <text>",
        )
    if "\r" in raw or "\n" in raw or "\x00" in raw:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--subject cannot contain line breaks or null bytes",
            "single-line text of 1..200 characters",
            "--subject contains a line break or null byte",
            "collapse --subject to a single line and re-run",
        )
    text = raw.strip()
    if len(text) < 1 or len(text) > MAX_SUBJECT_LEN:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            f"--subject length must be 1..{MAX_SUBJECT_LEN} characters",
            f"1..{MAX_SUBJECT_LEN} characters",
            f"length {len(text)}",
            f"provide a subject between 1 and {MAX_SUBJECT_LEN} characters",
        )
    return text


def _validate_plan_ref(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    if "\r" in raw or "\n" in raw or "\x00" in raw:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--plan-ref cannot contain line breaks or null bytes",
            "single-line plan reference",
            "--plan-ref contains a line break or null byte",
            "pass a single-line --plan-ref",
        )
    text = raw.strip()
    if not text:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--plan-ref cannot be empty",
            "non-empty plan reference or omit the flag",
            "empty --plan-ref",
            "provide a non-empty --plan-ref or omit it",
        )
    return text


def _normalize_body_text(raw: str, source_ref: str) -> str:
    if "\x00" in raw:
        raise HandoffRelayRefusal(
            source_ref,
            "packet body cannot contain null bytes",
            "UTF-8 text without null bytes",
            "null byte detected in body",
            "remove null bytes from the body and re-run",
        )
    body = raw.replace("\r\n", "\n").replace("\r", "\n")
    if len(body) < 1 or not body.strip():
        raise HandoffRelayRefusal(
            source_ref,
            "packet body cannot be empty",
            f"1..{MAX_BODY_LEN} characters of text",
            "empty body",
            "provide non-empty text via --body or --body-file",
        )
    if len(body) > MAX_BODY_LEN:
        raise HandoffRelayRefusal(
            source_ref,
            f"packet body exceeds {MAX_BODY_LEN} character cap",
            f"1..{MAX_BODY_LEN} characters",
            f"length {len(body)}",
            f"shorten the body to at most {MAX_BODY_LEN} characters",
        )
    return body


def _resolve_body(body_arg: Optional[str], body_file_arg: Optional[str]) -> str:
    if body_arg is not None and body_file_arg is not None:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "specify exactly one of --body or --body-file, not both",
            "either --body or --body-file",
            "both --body and --body-file were provided",
            "drop one of --body or --body-file and re-run",
        )
    if body_arg is None and body_file_arg is None:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "one of --body or --body-file is required",
            "either --body or --body-file",
            "neither --body nor --body-file was provided",
            "re-run with --body <text> or --body-file <path>",
        )
    if body_file_arg is not None:
        path = Path(body_file_arg)
        if not path.is_file():
            raise HandoffRelayRefusal(
                str(body_file_arg),
                "--body-file not found",
                "existing UTF-8 text file",
                f"file does not exist: {body_file_arg}",
                "verify the --body-file path and re-run",
            )
        try:
            with open(path, "r", encoding="utf-8", newline="") as fh:
                raw = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise HandoffRelayRefusal(
                str(body_file_arg),
                "--body-file is not readable UTF-8 text",
                "readable UTF-8 file",
                f"read/decode error: {exc}",
                "ensure the body file is valid UTF-8 and re-run",
            ) from exc
        return _normalize_body_text(raw, str(body_file_arg))
    assert body_arg is not None
    return _normalize_body_text(body_arg, HANDOFFS_REF)


def _parse_facts(facts_arg: Optional[str]) -> Dict[str, str]:
    if facts_arg is None:
        return {}
    raw_text = facts_arg
    is_file = False
    try:
        candidate = Path(facts_arg)
        is_file = candidate.is_file()
    except OSError:
        is_file = False
    if is_file:
        try:
            raw_text = Path(facts_arg).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise HandoffRelayRefusal(
                str(facts_arg),
                "--facts-json file is not readable UTF-8",
                "valid UTF-8 JSON object file",
                f"read/decode error: {exc}",
                "fix the facts file encoding/permissions and re-run",
            ) from exc
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--facts-json is not valid JSON",
            "a JSON object mapping safe keys to scalar values",
            f"JSON decode error: {exc}",
            "pass a valid JSON object string or path to a JSON file",
        ) from exc
    if not isinstance(parsed, dict):
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--facts-json must be a JSON object",
            "a JSON object (dict)",
            f"got {type(parsed).__name__}",
            "pass a JSON object like '{\"key\": \"value\"}'",
        )
    facts: Dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not FACT_KEY_RE.match(key):
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                f"invalid fact key {key!r}",
                "keys matching ^[A-Za-z0-9_.-]+$",
                f"key={key!r}",
                "rename the fact key to use only ASCII letters, digits, '_', '.', '-'",
            )
        if isinstance(value, bool):
            facts[key] = "true" if value else "false"
        elif isinstance(value, str):
            facts[key] = value
        elif isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                raise HandoffRelayRefusal(
                    HANDOFFS_REF,
                    f"non-finite numeric fact value for '{key}'",
                    "finite scalar value (string, number, or boolean)",
                    f"{key}={value!r}",
                    "use a finite number or string value",
                )
            facts[key] = str(value)
        else:
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                f"fact '{key}' must be a scalar value (no nested objects, arrays, or null)",
                "string, number, or boolean",
                f"got {type(value).__name__} for '{key}'",
                "flatten or stringify non-scalar fact values and re-run",
            )
    return facts


def _recorded_dispatcher_actor(
    registry: Dict[str, Any], installation_id: str
) -> Optional[str]:
    """Wave U: the actor the registry binds to the intake dispatcher role on
    an installation by an active binding — the only sender whose ``--mode``
    counts (rule T2: a mode named anywhere else is not a mode switch)."""
    role = (registry.get("roles") or {}).get(DISPATCHER_ROLE_ID)
    bindings = role.get("bindings") if isinstance(role, dict) else None
    binding = bindings.get(installation_id) if isinstance(bindings, dict) else None
    if not isinstance(binding, dict) or binding.get("status") != "active":
        return None
    actor_id = binding.get("actor_id")
    return actor_id if isinstance(actor_id, str) and actor_id else None


def _launch_record(
    repo_root: Path, installation_id: str
) -> Tuple[Optional[Path], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Wave U: the latest manage report of an installation and its ``launch``
    section — the record of the role chats manage launched. Returns
    (path, report, launch): ``path`` is None without a report, ``report`` is
    None when the latest attempt is unreadable, ``launch`` is None when a
    valid report records no launched role."""
    try:
        report_path, report = find_latest_report(repo_root, installation_id, "manage")
    except (ValueError, OSError):
        return None, None, None
    if report is None:
        return report_path, None, None
    launch = report.get("launch")
    roles = launch.get("roles") if isinstance(launch, dict) else None
    # find_latest_report returns validated reports only: a present launch
    # section has the closed shape of Wave S (dict roles, dict records).
    if not isinstance(roles, dict) or not roles:
        return report_path, report, None
    return report_path, report, launch


def _read_json_document(raw: str, flag: str) -> Any:
    """A JSON argument given inline or as a path to a UTF-8 file."""
    text = raw
    try:
        is_file = Path(raw).is_file()
    except OSError:
        is_file = False
    if is_file:
        try:
            text = Path(raw).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise HandoffRelayRefusal(
                raw,
                f"{flag} file is not readable UTF-8",
                "a UTF-8 JSON file",
                f"read/decode error: {exc}",
                "fix the file encoding/permissions and re-run",
            ) from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            f"{flag} is not valid JSON",
            "a JSON document",
            f"JSON decode error: {exc}",
            f"pass a valid JSON string or a path to a JSON file to {flag}",
        ) from exc


def _require_roster_launched(
    roster: List[Dict[str, str]], repo_root: Path, from_inst: str
) -> None:
    """Every roster entry is a role chat manage launched on the sender's
    installation and names the session its launch recorded (a stale session
    id is refused, never re-pointed)."""
    report_path, report, launch = _launch_record(repo_root, from_inst)
    recorded = launch.get("roles") if launch is not None else None
    if not isinstance(recorded, dict):
        if report_path is None:
            actual = f"no manage report for installation {from_inst}"
        elif report is None:
            actual = f"the latest manage report is unreadable: {report_path}"
        else:
            actual = "the latest manage report records no launch"
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--roster needs a manage report with a launch record",
            f"a manage report of installation {from_inst} with launch.roles",
            actual,
            "launch the role chats via manage-meta-project, then re-run",
        )
    for entry in roster:
        record = recorded.get(entry["role"])
        session_id = record.get("session_id") if isinstance(record, dict) else None
        if not session_id or session_id != entry["session_id"]:
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                "--roster session id differs from the launch record",
                f"the session id launch.roles.{entry['role']}.session_id records",
                f"role '{entry['role']}' recorded {session_id!r}, "
                f"roster names {entry['session_id']!r}",
                "copy the roster from the latest manage report; a stale chat "
                "is relaunched by relaunch-team, never re-pointed by hand",
            )


def _parse_roster(
    roster_arg: Optional[str],
    registry: Dict[str, Any],
    repo_root: Path,
    from_inst: str,
) -> Optional[List[Dict[str, str]]]:
    """Wave U: ``--roster`` — the role chats of a task under ``chain``, the
    peers a role may send to. Each entry is a registered, launched role."""
    if roster_arg is None:
        return None
    parsed = _read_json_document(roster_arg, "--roster")
    if not isinstance(parsed, list) or not parsed:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--roster must be a non-empty JSON array of {role, session_id} objects",
            'a non-empty JSON array like [{"role": "...", "session_id": "..."}]',
            f"got {type(parsed).__name__}"
            + (" without entries" if isinstance(parsed, list) else ""),
            "pass the roster inline or as a path to a JSON file",
        )
    roster: List[Dict[str, str]] = []
    for index, entry in enumerate(parsed):
        if (
            not isinstance(entry, dict)
            or set(entry) != ROSTER_ENTRY_FIELDS
            or not all(isinstance(entry[field], str) for field in ROSTER_ENTRY_FIELDS)
        ):
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                f"--roster entry {index} must be an object with exactly the keys "
                "role and session_id, both strings",
                '{"role": "<role id>", "session_id": "<session id>"}',
                f"entry {index} = {json.dumps(entry, ensure_ascii=False)}",
                "drop every other key and give both values as strings",
            )
        role_id = _require_valid_role(registry, entry["role"], f"--roster entry {index}")
        if any(item["role"] == role_id for item in roster):
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                f"--roster names role '{role_id}' twice",
                "every role once",
                f"entry {index} repeats '{role_id}'",
                "keep one entry per role chat",
            )
        roster.append({"role": role_id, "session_id": entry["session_id"]})
    _require_roster_launched(roster, repo_root, from_inst)
    return roster


def _parse_attempt(attempt_arg: Optional[str], kind: str) -> Optional[int]:
    """Wave U: ``--attempt`` — the fix round a packet belongs to. The first
    packet of a task is no fix round, so the flag is refused on a handoff.
    A rework carries its round and stays inside FIX_ROUNDS; an escalation
    reports the round after the budget, so it carries any round from one."""
    if attempt_arg is None:
        if kind == "rework":
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                "--kind rework requires --attempt",
                f"--attempt 1..{FIX_ROUNDS}",
                "no --attempt on a rework",
                "name the fix round the rework belongs to",
            )
        return None
    if kind == "handoff":
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--attempt rides a rework or an escalation",
            "no --attempt on a handoff",
            f"--attempt={attempt_arg!r} on a handoff",
            "drop --attempt: the first packet of a task is not a fix round",
        )
    text = attempt_arg.strip()
    if not re.fullmatch(r"[0-9]+", text) or int(text) < 1:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--attempt must be a positive integer",
            "a positive integer",
            f"--attempt={attempt_arg!r}",
            "pass the fix round as 1, 2, 3, ...",
        )
    attempt = int(text)
    if attempt > FIX_ROUNDS and kind != "escalation":
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            f"--attempt exceeds the fix budget of {FIX_ROUNDS} rounds",
            f"--attempt 1..{FIX_ROUNDS} on a {kind} packet",
            f"--attempt={attempt} on a {kind} packet",
            f"stop reworking: send an escalation to {DISPATCHER_ROLE_ID} "
            f"--kind escalation --attempt {attempt}",
        )
    return attempt


def _parse_mode(
    mode_arg: Optional[str],
    kind: str,
    registry: Dict[str, Any],
    from_role: str,
    from_actor: str,
    from_inst: str,
    roster: Optional[List[Dict[str, str]]],
) -> Optional[str]:
    """Wave U: ``--mode`` — the interaction mode of a task. Only the actor
    the registry binds to the intake dispatcher on the sender's installation
    may set it (rule T2), on a handoff packet only, and ``chain`` only where
    it can run: the ``orchestrator-hosted`` binding (the relay is already
    required) and a roster of launched peers (rule T3)."""
    if mode_arg is None:
        return None
    if kind != "handoff":
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--mode rides a handoff packet",
            "--mode on --kind handoff only",
            f"--kind {kind}",
            "drop --mode: the mode is set once, by the dispatcher's first packet",
        )
    recorded = _recorded_dispatcher_actor(registry, from_inst)
    if recorded != from_actor:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "--mode is admitted from the recorded dispatcher only",
            f"the actor bound to {DISPATCHER_ROLE_ID} on installation {from_inst}",
            f"sender {from_actor} (role '{from_role}')"
            + ("" if recorded else f"; {DISPATCHER_ROLE_ID} has no active binding there"),
            "drop --mode: a role reads the mode of a task from the dispatcher's "
            "first packet; a mode named anywhere else is not a mode switch",
        )
    if mode_arg == "chain":
        binding, source = _declared_dispatcher_binding(registry, from_inst)
        if binding != "orchestrator-hosted":
            raise HandoffRelayRefusal(
                REGISTRY_REF,
                "--mode chain requires dispatcher binding 'orchestrator-hosted'",
                f"installations.{from_inst}.orchestration.dispatcher_binding "
                "== 'orchestrator-hosted'",
                f"binding={binding} (source: {source})",
                "send the task as --mode route, or enable the binding via "
                "manage-meta-project",
            )
        if not roster:
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                "--mode chain requires --roster",
                "the launched role chats of the task",
                "no --roster on a chain packet",
                "pass --roster with the role chats of the task",
            )
    return mode_arg


def _generate_packet_id() -> str:
    return f"h-{secrets.token_hex(6)}"


def _build_packet(
    *,
    kind: str,
    packet_id: str,
    in_reply_to: Optional[str],
    from_role: str,
    from_actor: str,
    from_installation: str,
    to_role: str,
    skill: Optional[str],
    authority: str,
    plan_ref: Optional[str],
    subject: str,
    body: str,
    facts: Dict[str, str],
    now: Optional[datetime.datetime] = None,
    roster: Optional[List[Dict[str, str]]] = None,
    attempt: Optional[int] = None,
    mode: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """The packet and its file name. The Wave U fields (``roster``,
    ``attempt``, ``mode``) are written only when supplied: a packet that
    names none of them is the Wave S packet, key for key."""
    ts = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    created_at = ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    file_prefix = ts.strftime("%Y%m%dT%H%M%SZ")
    filename = f"{file_prefix}-{packet_id}.json"
    packet: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "packet_id": packet_id,
        "in_reply_to": in_reply_to,
        "from": {
            "role": from_role,
            "actor_id": from_actor,
            "installation": from_installation,
        },
        "to": {"role": to_role},
        "skill": skill,
        "authority": authority,
        "plan_ref": plan_ref,
        "subject": subject,
        "body": body,
        "facts": facts,
        "created_at": created_at,
    }
    if mode is not None:
        packet["mode"] = mode
    if attempt is not None:
        packet["attempt"] = attempt
    if roster is not None:
        packet["roster"] = roster
    return packet, filename


def _role_dirs(repo_root: Path, role_id: str) -> Tuple[Path, Path]:
    role_root = repo_root / HANDOFFS_REL / role_id
    return role_root / "inbox", role_root / "delivered"


def _atomic_write_text(target: Path, text: str, *, suffix: str = ".tmp") -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(target.parent),
            prefix=".tmp-",
            suffix=suffix,
            delete=False,
        ) as fh:
            tmp_path = fh.name
            fh.write(text)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return target


def _atomic_write_packet(inbox_dir: Path, filename: str, packet: Dict[str, Any]) -> Path:
    serialized = json.dumps(packet, indent=2, ensure_ascii=False) + "\n"
    return _atomic_write_text(inbox_dir / filename, serialized, suffix=".json")


def _iter_packet_files(directory: Path) -> List[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        (
            p
            for p in directory.iterdir()
            if p.is_file() and p.suffix == ".json" and not p.name.startswith(".")
        ),
        key=lambda p: p.name,
    )


def _read_packet_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _find_packet(
    directory: Path, packet_id: str
) -> Optional[Tuple[Path, Dict[str, Any]]]:
    for path in _iter_packet_files(directory):
        pkt = _read_packet_file(path)
        if pkt is not None and pkt.get("packet_id") == packet_id:
            return path, pkt
    return None


# ---------------------------------------------------------------------------
# Subcommand: send / list / read / ack
# ---------------------------------------------------------------------------
def _cmd_send(args: argparse.Namespace) -> int:
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    _, from_role, from_inst = _require_admitted_actor(registry, args.from_actor)
    to_role = _require_valid_role(registry, args.to_role, "--to-role")
    skill = _validate_skill(repo_root, args.skill)
    subject = _validate_subject(args.subject)
    body = _resolve_body(args.body, args.body_file)
    facts = _parse_facts(args.facts_json)
    plan_ref = _validate_plan_ref(args.plan_ref)

    # Wave U: kind, roster, attempt and mode of a packet (chain-protocol.md).
    kind = args.kind
    roster = None
    if kind == "escalation":
        if to_role != DISPATCHER_ROLE_ID:
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                "--kind escalation addresses the intake dispatcher only",
                f"--to-role {DISPATCHER_ROLE_ID}",
                f"--to-role {to_role}",
                f"address the escalation to {DISPATCHER_ROLE_ID}, or send a "
                "--kind handoff",
            )
        if args.roster is not None:
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                "--kind escalation carries no roster",
                "no --roster on an escalation",
                "--roster given",
                "drop --roster: the escalation reaches the dispatcher's own chat",
            )
    else:
        roster = _parse_roster(args.roster, registry, repo_root, from_inst)
        if roster is not None and to_role not in {entry["role"] for entry in roster}:
            raise HandoffRelayRefusal(
                HANDOFFS_REF,
                "--to-role is not a member of --roster",
                "the target role named by one --roster entry",
                f"--to-role {to_role}",
                "add the target's launch record to --roster, or send to a "
                "member role",
            )
    attempt = _parse_attempt(args.attempt, kind)
    if kind == "rework" and from_role != DISPATCHER_ROLE_ID and roster is None:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--kind rework from a role that is not the dispatcher requires --roster",
            "--roster naming the launched role chats of the task",
            "no --roster on a rework between roles",
            "pass --roster: a role sends only to its roster peers",
        )
    mode = _parse_mode(
        args.mode, kind, registry, from_role, args.from_actor.strip(), from_inst, roster
    )
    # An escalation is a stop signal: it never carries execute authority.
    authority = (
        "notify_only" if kind == "escalation" else resolve_authority(registry, plan_ref)
    )

    packet_id = _generate_packet_id()
    packet, filename = _build_packet(
        kind=kind,
        packet_id=packet_id,
        in_reply_to=None,
        from_role=from_role,
        from_actor=args.from_actor.strip(),
        from_installation=from_inst,
        to_role=to_role,
        skill=skill,
        authority=authority,
        plan_ref=plan_ref,
        subject=subject,
        body=body,
        facts=facts,
        roster=roster,
        attempt=attempt,
        mode=mode,
    )
    inbox_dir, _ = _role_dirs(repo_root, to_role)
    target_path = inbox_dir / filename

    if args.dry_run:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "dry_run": True,
                        "packet_id": packet_id,
                        "path": str(target_path),
                        "authority": authority,
                        "to_role": to_role,
                        "kind": kind,
                        "packet": packet,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(f"[DRY-RUN] Target path: {target_path}")
            print(json.dumps(packet, indent=2, ensure_ascii=False))
        return 0

    written_path = _atomic_write_packet(inbox_dir, filename, packet)
    if args.json:
        result: Dict[str, Any] = {
            "ok": True,
            "packet_id": packet_id,
            "path": str(written_path),
            "authority": authority,
            "to_role": to_role,
            "kind": kind,
        }
        if mode is not None:
            result["mode"] = mode
        if attempt is not None:
            result["attempt"] = attempt
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(
            f"[OK] Packet {packet_id} queued for {to_role} ({authority}): {written_path}"
        )
    return 0


def _format_list_line(packet: Dict[str, Any], delivered: bool) -> str:
    packet_id = str(packet.get("packet_id") or "-")
    kind = str(packet.get("kind") or "-")
    from_info = packet.get("from")
    from_role = str(from_info.get("role") or "-") if isinstance(from_info, dict) else "-"
    skill = packet.get("skill")
    skill_str = str(skill) if skill else "-"
    authority = str(packet.get("authority") or "-")
    subject = str(packet.get("subject") or "")
    line = f"{packet_id}  {kind}  {from_role}  {skill_str}  {authority}  {subject}"
    if delivered:
        line += "  [delivered]"
    return line


def _cmd_list(args: argparse.Namespace) -> int:
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    role_id = _require_valid_role(registry, args.role, "--role")

    inbox_dir, delivered_dir = _role_dirs(repo_root, role_id)
    entries: List[Tuple[Dict[str, Any], bool]] = []
    for path in _iter_packet_files(inbox_dir):
        pkt = _read_packet_file(path)
        if pkt is not None:
            entries.append((pkt, False))
    if args.include_delivered:
        for path in _iter_packet_files(delivered_dir):
            pkt = _read_packet_file(path)
            if pkt is not None:
                entries.append((pkt, True))

    if args.json:
        print(json.dumps([pkt for pkt, _ in entries], ensure_ascii=False))
    else:
        for pkt, is_delivered in entries:
            print(_format_list_line(pkt, is_delivered))
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    """The receiving-side wake (packet h-9e4356c41ae9, Lane W): poll one
    role's inbox and exit on the first new packet (or --expect N).

    READ-ONLY: the only file operations are the tolerant inbox listing and
    reads every other receiver command uses; watch writes nothing, so the
    tree is byte-identical around a run. The compact line (packet id |
    kind | subject | body chars) and the [WATCH] summary are the ad-hoc
    watcher's documented shape; --known-ids carries the ack-hygiene restart
    rule (the ids already read, so a restart never false-triggers on them).
    Without --timeout-minutes the watch runs until a packet arrives or the
    caller kills it — the discipline lives in dispatcher-loop.md."""
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    role_id = _require_valid_role(registry, args.role, "--role")
    inbox_dir, _ = _role_dirs(repo_root, role_id)

    known: set = set()
    raw_known = getattr(args, "known_ids", None)
    if raw_known:
        known = {
            part.strip() for part in str(raw_known).split(",") if part.strip()
        }
    expect = max(1, int(getattr(args, "expect", 1) or 1))
    interval = max(0.05, float(getattr(args, "interval_seconds", 20)))
    timeout_minutes = getattr(args, "timeout_minutes", None)
    deadline = (
        time.monotonic() + float(timeout_minutes) * 60.0
        if timeout_minutes is not None
        else None
    )

    def _poll() -> Tuple[List[Dict[str, Any]], int]:
        pending_total = 0
        new: List[Dict[str, Any]] = []
        for path in _iter_packet_files(inbox_dir):
            pending_total += 1
            pkt = _read_packet_file(path)
            if pkt is None:
                continue  # a concurrent ack may have moved it mid-list
            pid = str(pkt.get("packet_id") or "")
            if pid and pid in known:
                continue
            new.append(pkt)
        return new, pending_total

    while True:
        new, pending_total = _poll()
        timed_out = False
        if len(new) < expect:
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
            else:
                time.sleep(interval)
                continue
        if args.json:
            print(json.dumps({
                "role": role_id,
                "new": new,
                "pending_total": pending_total,
                "timed_out": timed_out,
                "expect": expect,
                "known_ids_filtered": len(known),
            }, ensure_ascii=False))
            return 0
        for pkt in new:
            pid = str(pkt.get("packet_id") or "-")
            kind = str(pkt.get("kind") or "-")
            subject = str(pkt.get("subject") or "")
            body_chars = len(str(pkt.get("body") or ""))
            print(f"{pid} | {kind} | {subject} | {body_chars}")
        if timed_out:
            print(
                f"[WATCH] timed out after {timeout_minutes} minute(s): no new "
                f"packet(s) for {role_id} (inbox pending: {pending_total})"
            )
        else:
            print(
                f"[WATCH] {len(new)} new packet(s) for {role_id}; inbox "
                f"pending: {pending_total}; ack first, then restart watch "
                f"(dispatcher-loop.md)"
            )
        return 0


def _cmd_read(args: argparse.Namespace) -> int:
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    role_id = _require_valid_role(registry, args.role, "--role")
    packet_id = (args.packet or "").strip()

    out_raw = getattr(args, "out", None)
    path_only = bool(getattr(args, "path_only", False))
    if out_raw is not None and path_only:
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}",
            "--out cannot be combined with --path-only",
            "at most one of --out or --path-only",
            "both --out and --path-only were specified",
            "choose --path-only to print the packet path or --out <path> to write the content",
        )

    inbox_dir, delivered_dir = _role_dirs(repo_root, role_id)
    found = _find_packet(inbox_dir, packet_id) or _find_packet(delivered_dir, packet_id)
    if found is None:
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}",
            f"unknown packet '{packet_id}'",
            f"a packet with packet_id '{packet_id}' in inbox/ or delivered/",
            "packet not found",
            "run 'list --include-delivered' to inspect available packet ids",
        )
    src_path, packet = found
    if path_only:
        print(str(src_path.resolve()))
        return 0
    if args.json:
        # Wave U: the whole packet — the roster, the attempt and the mode a
        # role reads from the envelope before it acts on the body.
        content = json.dumps(packet, indent=2, ensure_ascii=False) + "\n"
    else:
        body = str(packet.get("body") or "")
        content = body if body.endswith("\n") else body + "\n"

    if out_raw is not None:
        out_clean = out_raw.strip()
        if not out_clean:
            raise HandoffRelayRefusal(
                f"{HANDOFFS_REF}/{role_id}",
                "--out requires a non-empty file path",
                "a target file path inside the workspace or temp directory",
                "empty --out path",
                "pass a valid path to --out",
            )
        raw_path = Path(out_clean)
        if raw_path.is_symlink():
            raise HandoffRelayRefusal(
                f"{HANDOFFS_REF}/{role_id}",
                "--out refuses symbolic link targets",
                "a regular file path inside the workspace or temp directory",
                str(raw_path),
                "pass a non-symlink path inside the workspace or temp directory",
            )
        out_path = raw_path.resolve()
        temp_root = Path(tempfile.gettempdir()).resolve()
        repo_resolved = repo_root.resolve()
        if not (out_path.is_relative_to(repo_resolved) or out_path.is_relative_to(temp_root)):
            raise HandoffRelayRefusal(
                f"{HANDOFFS_REF}/{role_id}",
                "--out target path escapes the allowed workspace and temp directories",
                f"a path under '{repo_resolved}' or '{temp_root}'",
                str(out_path),
                "write the packet output inside the repository or temp directory",
            )
        written = _atomic_write_text(out_path, content, suffix=".txt")
        print(f"[OK] Packet {packet_id} written to {written}")
        return 0

    sys.stdout.write(content)
    return 0


def _cmd_ack(args: argparse.Namespace) -> int:
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    role_id = _require_valid_role(registry, args.role, "--role")
    packet_id = (args.packet or "").strip()

    inbox_dir, delivered_dir = _role_dirs(repo_root, role_id)
    found_pending = _find_packet(inbox_dir, packet_id)
    if found_pending is None:
        found_delivered = _find_packet(delivered_dir, packet_id)
        if found_delivered is not None:
            raise HandoffRelayRefusal(
                f"{HANDOFFS_REF}/{role_id}/delivered",
                f"packet '{packet_id}' is not pending (already delivered)",
                f"a pending packet '{packet_id}' in inbox/",
                "packet is already in delivered/",
                "no further ack is needed",
            )
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}/inbox",
            f"unknown packet '{packet_id}'",
            f"a pending packet '{packet_id}' in inbox/",
            "packet not found",
            "run 'list' to see pending packet ids",
        )
    src_path, _ = found_pending
    delivered_dir.mkdir(parents=True, exist_ok=True)
    dest_path = delivered_dir / src_path.name
    os.replace(src_path, dest_path)
    print(f"[OK] Packet {packet_id} acknowledged: {dest_path}")
    return 0


def _cmd_delivered(args: argparse.Namespace) -> int:
    """Wave S: the sender marks its own packet delivered after a sender-side
    provider pushed the text into the receiver's session. Same gates as
    ``send``; the packet file moves unchanged."""
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    actor_id = args.from_actor.strip()
    _, _, from_inst = _require_admitted_actor(registry, actor_id)
    role_id = _require_valid_role(registry, args.role, "--role")

    via = (args.via or "").strip()
    if via not in SENDER_DELIVERY_PROVIDERS:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "unsupported delivery provider for --via",
            "one of: " + ", ".join(SENDER_DELIVERY_PROVIDERS),
            f"--via={via!r}",
            "name the provider that pushed the packet into the role's session",
        )
    _require_provider_allowed(registry, via, from_inst)

    packet_id = (args.packet or "").strip()
    inbox_dir, delivered_dir = _role_dirs(repo_root, role_id)
    found_pending = _find_packet(inbox_dir, packet_id)
    if found_pending is None:
        found_delivered = _find_packet(delivered_dir, packet_id)
        if found_delivered is not None:
            raise HandoffRelayRefusal(
                f"{HANDOFFS_REF}/{role_id}/delivered",
                f"packet '{packet_id}' is not pending (already delivered)",
                f"a pending packet '{packet_id}' in inbox/",
                "packet is already in delivered/",
                "no further delivery is needed",
            )
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}/inbox",
            f"unknown packet '{packet_id}'",
            f"a pending packet '{packet_id}' in inbox/",
            "packet not found",
            "run 'list' to see pending packet ids",
        )
    src_path, packet = found_pending
    addressee = packet.get("to") if isinstance(packet.get("to"), dict) else {}
    sender = packet.get("from") if isinstance(packet.get("from"), dict) else {}
    if addressee.get("role") != role_id or sender.get("actor_id") != actor_id:
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}",
            "only the sender can mark a packet delivered",
            f"a packet addressed to '{role_id}' and sent by '{actor_id}'",
            f"addressed to '{addressee.get('role')}', sent by "
            f"'{sender.get('actor_id')}'",
            "the receiver acks its own packets; relay the original packet "
            "unchanged or send a new one",
        )
    delivered_dir.mkdir(parents=True, exist_ok=True)
    dest_path = delivered_dir / src_path.name
    os.replace(src_path, dest_path)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "packet_id": packet_id,
                    "via": via,
                    "path": str(dest_path),
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"[OK] Packet {packet_id} delivered via {via}: {dest_path}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand: push — Antigravity native carrier (lane N1, Assignment 8)
# ---------------------------------------------------------------------------
def _ag_char_name(char: str) -> str:
    """A renderable name for a refused character (the refusal names it)."""
    if char == "\n":
        return "newline"
    if char == "\r":
        return "carriage return"
    return char


def _ag_cap(text: str) -> str:
    """Cap a relayed child error with a visible marker (never a silent cut)."""
    if len(text) <= AG_ERROR_CAP:
        return text
    return text[:AG_ERROR_CAP] + TRUNCATION_MARKER


def _ag_message_text(
    packet: Dict[str, Any], *, first: bool, full_body: bool
) -> str:
    """D2: the message is the doorbell — the pointer line plus the subject; the
    packet is the file the receiver reads. The first message of a role
    conversation also names the role and the files it activates from. The body
    travels only under the opt-in ``full_body``."""
    packet_id = str(packet.get("packet_id", ""))
    subject = str(packet.get("subject", ""))
    body = str(packet.get("body", ""))
    sender = packet.get("from") if isinstance(packet.get("from"), dict) else {}
    sender_role = str(sender.get("role", "?"))
    addressee = packet.get("to") if isinstance(packet.get("to"), dict) else {}
    to_role = str(addressee.get("role", "?"))
    authority = str(packet.get("authority", "?"))
    read_cmd = (
        f"python scripts/handoff_channel.py read --role {to_role} "
        f"--packet {packet_id}"
    )
    if first:
        head = (
            f"[meta-project handoff] Role {to_role}. Packet {packet_id} from "
            f"{sender_role}, authority {authority}. Read the full packet now: "
            f"{read_cmd}. Activate as this role per AGENTS.md and "
            f".agents/project_knowledge/. Subject: {subject}"
        )
    else:
        head = (
            f"[meta-project handoff] Packet {packet_id} from {sender_role} for "
            f"role {to_role}. Read it: {read_cmd}. Subject: {subject}"
        )
    if full_body:
        return f"{head} {body}"
    return head


def _ag_message_refusal(text: str) -> Optional[HandoffRelayRefusal]:
    """The transport refusal that closes O8 by refusal: a message over the
    wrapper limit, or carrying a character cmd.exe interprets through the batch
    wrapper, is refused — never truncated, never escaped."""
    if len(text) > AG_MAX_MESSAGE_LEN:
        return HandoffRelayRefusal(
            AG_CARRIER_REF,
            "the message exceeds the agentapi wrapper limit",
            f"at most {AG_MAX_MESSAGE_LEN} characters",
            f"length {len(text)}",
            "the pointer-plus-subject doorbell fits; an over-limit body is "
            "refused, never truncated (O8 is measured in lane N4)",
        )
    seen: set = set()
    names: List[str] = []
    for char in text:
        if char in AG_REFUSED_CHARS or char in AG_REFUSED_CONTROL:
            name = _ag_char_name(char)
            if name not in seen:
                seen.add(name)
                names.append(name)
    if names:
        return HandoffRelayRefusal(
            AG_CARRIER_REF,
            "the message carries a character the agentapi wrapper interprets",
            "text without the wrapper metacharacters",
            "offending: " + ", ".join(names),
            "rephrase the subject; the doorbell never truncates (O8 is "
            "measured in lane N4)",
        )
    return None


def _require_push_conversation_allowed(
    repo_root: Path, registry: Dict[str, Any], from_inst: str
) -> None:
    """Enforce dispatcher monopoly when push runs inside an Antigravity chat:
    a recorded non-dispatcher role chat in route mode cannot impersonate the
    dispatcher via --from-actor, while an unrecorded bootstrap chat stays
    admitted for initial deployment."""
    conversation_id = (os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not conversation_id:
        return
    try:
        conv_role_id, conv_inst_id, _conv_actor_id = resolve_conversation_identity(
            repo_root, conversation_id
        )
    except ValueError as exc:
        msg = str(exc)
        if "not recorded in any latest manage report" in msg:
            return
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "the calling Antigravity conversation identity could not be verified",
            "an unrecorded bootstrap conversation or a dispatcher conversation",
            msg,
            "repair the manage report launch section before calling push",
        )
    if conv_inst_id != from_inst:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "push cannot cross installation boundaries",
            f"a conversation on installation '{from_inst}'",
            f"conversation '{conversation_id}' belongs to '{conv_inst_id}'",
            "use the --from-actor bound to this conversation's installation",
        )
    mode_info = resolve_interaction_mode(registry, conv_inst_id)
    if conv_role_id != DISPATCHER_ROLE_ID and mode_info.get("mode") == "route":
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"recorded role chat '{conv_role_id}' cannot invoke push in route mode",
            f"a conversation recorded for '{DISPATCHER_ROLE_ID}'",
            f"ANTIGRAVITY_CONVERSATION_ID '{conversation_id}' belongs to '{conv_role_id}'",
            "hand work over via 'send' instead of pushing from a non-dispatcher role chat",
        )


def _require_ag_dispatcher(
    args: argparse.Namespace,
) -> Tuple[Path, Dict[str, Any], str, str]:
    """Enforce Antigravity hosted provider preconditions and dispatcher monopoly
    (both --from-actor and ANTIGRAVITY_CONVERSATION_ID impersonation in route)."""
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    actor_id = args.from_actor.strip()
    _binding, from_role, from_inst = _require_admitted_actor(registry, actor_id)
    _require_provider_allowed(registry, AG_CARRIER_REF, from_inst)
    if from_role != DISPATCHER_ROLE_ID:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"command is reserved for '{DISPATCHER_ROLE_ID}'",
            f"--from-actor bound to '{DISPATCHER_ROLE_ID}'",
            f"actor '{actor_id}' is bound to '{from_role}'",
            "only the intake dispatcher manages or addresses Antigravity conversations; "
            "hand work over via 'send' instead",
        )
    _require_push_conversation_allowed(repo_root, registry, from_inst)
    return repo_root, registry, actor_id, from_inst


def _validate_ag_cli_flag(raw: Optional[str], flag_name: str) -> Optional[str]:
    """Validate optional agentapi CLI flag values (--title / --model) against
    the cmd.exe metacharacter, control-char, and length refusal."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"{flag_name} must not be empty",
            f"a non-empty value for {flag_name}",
            f"{flag_name}={raw!r}",
            f"omit {flag_name} or supply a valid non-empty value",
        )
    refusal = _ag_message_refusal(cleaned)
    if refusal is not None:
        raise refusal
    return cleaned


def _cmd_push(args: argparse.Namespace) -> int:
    """Lane N1 + Assignment 10 H1: push a stored packet into an Antigravity role
    conversation through the app's own agentapi CLI. The packet stays pending —
    the sender marks delivery with ``delivered --via antigravity-agentapi`` as
    a separate step (the at-least-once order). The CSRF token is never read:
    the helper inherits the environment to the child and states only the
    presence of ANTIGRAVITY_LS_ADDRESS."""
    repo_root, registry, _actor_id, _from_inst = _require_ag_dispatcher(args)
    role_id = _require_valid_role(registry, args.role, "--role")

    title = _validate_ag_cli_flag(getattr(args, "title", None), "--title")
    model = _validate_ag_cli_flag(getattr(args, "model", None), "--model")
    conversation = (args.conversation or "").strip() or None
    if conversation is not None and model is not None:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "--model is not supported when targeting an existing --conversation",
            "push without --model on send-message (model is set at conversation creation)",
            f"--conversation={conversation!r} with --model={model!r}",
            "omit --model when pushing to an existing conversation, or pass --model to conv-create-idle",
        )

    packet_id = (args.packet or "").strip()
    inbox_dir, delivered_dir = _role_dirs(repo_root, role_id)
    found = _find_packet(inbox_dir, packet_id)
    if found is None:
        if _find_packet(delivered_dir, packet_id) is not None:
            raise HandoffRelayRefusal(
                f"{HANDOFFS_REF}/{role_id}/delivered",
                f"packet '{packet_id}' is not pending (already delivered)",
                f"a pending packet '{packet_id}' in inbox/",
                "packet is already in delivered/",
                "no further push is needed",
            )
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}/inbox",
            f"unknown packet '{packet_id}'",
            f"a pending packet '{packet_id}' in inbox/",
            "packet not found",
            "run 'list' to see pending packet ids",
        )
    _src_path, packet = found
    addressee = packet.get("to") if isinstance(packet.get("to"), dict) else {}
    if addressee.get("role") != role_id:
        raise HandoffRelayRefusal(
            f"{HANDOFFS_REF}/{role_id}",
            f"packet '{packet_id}' is not addressed to '{role_id}'",
            f"a packet addressed to '{role_id}'",
            f"addressed to '{addressee.get('role')}'",
            "push the packet the target role owns",
        )

    text = _ag_message_text(
        packet, first=conversation is None, full_body=args.full_body
    )
    refusal = _ag_message_refusal(text)
    if refusal is not None:
        raise refusal

    if "ANTIGRAVITY_LS_ADDRESS" not in os.environ:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "ANTIGRAVITY_LS_ADDRESS is not set",
            "the Antigravity agent terminal environment",
            "the variable is absent",
            "run push from inside an Antigravity agent terminal",
        )

    cli = shutil.which(AG_CLI_NAME)
    if cli is None:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"the {AG_CLI_NAME} CLI is not on PATH",
            f"an executable named {AG_CLI_NAME}",
            "not found",
            "run inside Antigravity, where the app CLI is on PATH",
        )

    if conversation is not None:
        argv = [cli, "send-message"]
        if title is not None:
            argv.append(f"--title={title}")
        argv.extend([conversation, text])
    else:
        argv = [cli, "new-conversation"]
        if model is not None:
            argv.append(f"--model={model}")
        if title is not None:
            argv.append(f"--title={title}")
        argv.append(text)

    timeout = args.timeout_seconds
    if timeout is None:
        timeout = AG_DEFAULT_TIMEOUT_SECONDS
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"the {AG_CLI_NAME} call timed out after {timeout}s",
            f"a call completing within {timeout}s",
            "the call hung",
            "retry, or raise --timeout-seconds",
        )
    except OSError as exc:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"the {AG_CLI_NAME} call could not run",
            "a runnable CLI",
            str(exc),
            "verify the agentapi wrapper on PATH",
        )

    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"the {AG_CLI_NAME} call exited {proc.returncode}",
            "exit code 0",
            f"exit {proc.returncode}: {_ag_cap(stderr or stdout)}",
            "the raw non-secret error is relayed above; inspect the carrier",
        )
    try:
        answer = json.loads(stdout)
    except ValueError:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "the answer is not the expected JSON",
            "a JSON object",
            _ag_cap(stdout),
            "the carrier is documented for sidecars only; the answer shape "
            "may change",
        )
    response = answer.get("response") if isinstance(answer, dict) else None
    if conversation is not None:
        block = response.get("sendMessage") if isinstance(response, dict) else None
        conv_id = block.get("recipientId") if isinstance(block, dict) else None
    else:
        block = response.get("newConversation") if isinstance(response, dict) else None
        conv_id = block.get("conversationId") if isinstance(block, dict) else None
    if not isinstance(conv_id, str) or not conv_id.strip():
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "the answer carries an empty conversationId",
            "a non-empty conversation id",
            f"conversationId={conv_id!r}",
            "the carrier did not name the conversation; inspect the raw answer",
        )

    if args.json:
        print(
            json.dumps(
                {"ok": True, "conversation_id": conv_id, "response": response},
                ensure_ascii=False,
            )
        )
    else:
        print(
            f"[OK] Pushed packet {packet_id} to conversation {conv_id} "
            f"via {AG_CLI_NAME}"
        )
        print(json.dumps(response, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# Subcommands: conv-* — Hardened loopback ConversationService client (Lane H2)
# ---------------------------------------------------------------------------
def _scrub_secret(text: str, secret: str) -> str:
    """Defense-in-depth scrubbing ensuring secret never appears in output."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _ag_parse_loopback_address(raw_addr: Optional[str]) -> Tuple[str, int]:
    """Validate ANTIGRAVITY_LS_ADDRESS strictly as loopback <host>:<port> BEFORE
    reading ANTIGRAVITY_CSRF_TOKEN. Refuses schemes, userinfo, paths, queries,
    fragments, invalid ports, and non-loopback hosts fail-closed."""
    if raw_addr is None or not raw_addr.strip():
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "ANTIGRAVITY_LS_ADDRESS is not set",
            "a loopback <host>:<port> in ANTIGRAVITY_LS_ADDRESS",
            "the variable is absent or empty",
            "run inside an Antigravity agent terminal",
        )
    raw = raw_addr.strip()
    if (
        any(ch.isspace() for ch in raw)
        or "://" in raw
        or "@" in raw
        or "/" in raw
        or "?" in raw
        or "#" in raw
    ):
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "ANTIGRAVITY_LS_ADDRESS must be a bare <host>:<port> without scheme, credentials, path, or query",
            "loopback <host>:<port>",
            raw,
            "provide a bare loopback host:port in ANTIGRAVITY_LS_ADDRESS",
        )
    if raw.startswith("["):
        end_bracket = raw.find("]:")
        if end_bracket <= 1:
            raise HandoffRelayRefusal(
                AG_CARRIER_REF,
                "ANTIGRAVITY_LS_ADDRESS has invalid bracketed IPv6 host:port",
                "[::1]:<port>",
                raw,
                "provide a valid loopback [host]:port",
            )
        host = raw[1:end_bracket]
        port_str = raw[end_bracket + 2 :]
    else:
        if raw.count(":") != 1:
            raise HandoffRelayRefusal(
                AG_CARRIER_REF,
                "ANTIGRAVITY_LS_ADDRESS must have exactly one host:port separator",
                "loopback <host>:<port>",
                raw,
                "provide a bare loopback host:port in ANTIGRAVITY_LS_ADDRESS",
            )
        host, port_str = raw.split(":", 1)
    if not host or not port_str.isdigit():
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "ANTIGRAVITY_LS_ADDRESS must carry a valid host and numeric port",
            "loopback <host>:<port> with port 1..65535",
            raw,
            "provide a valid loopback host:port",
        )
    port = int(port_str)
    if not (1 <= port <= 65535):
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "ANTIGRAVITY_LS_ADDRESS port is out of range",
            "port 1..65535",
            str(port),
            "provide a valid loopback port",
        )
    if host.lower() != "localhost":
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            raise HandoffRelayRefusal(
                AG_CARRIER_REF,
                "ANTIGRAVITY_LS_ADDRESS host is not a valid loopback address",
                "localhost, 127.0.0.1, ::1, or a loopback IP",
                host,
                "refuse non-loopback targets before reading ANTIGRAVITY_CSRF_TOKEN",
            )
        if not ip_obj.is_loopback:
            raise HandoffRelayRefusal(
                AG_CARRIER_REF,
                "ANTIGRAVITY_LS_ADDRESS host is non-loopback",
                "a loopback address (localhost, 127.0.0.1, ::1)",
                host,
                "ConversationService calls are strictly loopback-only",
            )
    return host, port


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail-closed HTTP redirect handler preventing header/token exfiltration."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"HTTP redirect ({code}) refused", headers, fp
        )

    def http_error_302(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(
            req.full_url, code, f"HTTP redirect ({code}) refused", headers, fp
        )

    http_error_301 = http_error_302
    http_error_303 = http_error_302
    http_error_307 = http_error_302
    http_error_308 = http_error_302


def _ag_conv_rpc(
    method: str,
    payload: Dict[str, Any],
    *,
    timeout_seconds: int = AG_DEFAULT_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """Execute one Connect-JSON POST against loopback ConversationService."""
    host, port = _ag_parse_loopback_address(os.environ.get("ANTIGRAVITY_LS_ADDRESS"))
    token = (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not token:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "ANTIGRAVITY_CSRF_TOKEN is not set",
            "non-empty ANTIGRAVITY_CSRF_TOKEN in the Antigravity terminal environment",
            "the variable is absent or empty",
            "run inside an Antigravity agent terminal",
        )

    netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    url = f"http://{netloc}/product.v1.ConversationService/{method}"
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body_bytes,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
    )
    # Lane C (defect 03): the explicit empty ProxyHandler suppresses the default
    # environment-derived one — build_opener skips a default handler when its
    # class is passed again — so an HTTP_PROXY in the environment can never
    # divert a loopback ConversationService call. The redirect refusal stays.
    opener = urllib.request.build_opener(
        _NoRedirectHandler(), urllib.request.ProxyHandler({})
    )
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(exc.reason or "")
        detail = _ag_cap(_scrub_secret(err_body or str(exc.reason or ""), token))
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"ConversationService/{method} returned HTTP {exc.code}",
            "HTTP 200 JSON response",
            f"HTTP {exc.code}: {detail}",
            "verify ConversationService reachability and request parameters",
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        detail = _ag_cap(_scrub_secret(str(exc), token))
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"ConversationService/{method} transport failure",
            "reachable loopback ConversationService",
            detail,
            "verify Antigravity language server is running on ANTIGRAVITY_LS_ADDRESS",
        )

    clean_raw = _scrub_secret(raw, token)
    try:
        parsed = json.loads(clean_raw) if clean_raw.strip() else {}
    except ValueError:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"ConversationService/{method} returned non-JSON response",
            "a JSON object",
            _ag_cap(clean_raw),
            "inspect the ConversationService endpoint",
        )
    if not isinstance(parsed, dict):
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"ConversationService/{method} returned non-object JSON",
            "a JSON object",
            type(parsed).__name__,
            "inspect the ConversationService response shape",
        )
    return parsed


def _ag_require_answered(method: str, resp: Dict[str, Any]) -> Dict[str, Any]:
    """Lane C (defect 04): an empty answer is a refusal, never a success.

    An empty body, whitespace or ``{}`` carries no evidence that the
    ConversationService handled the call; reporting it as success would let a
    silent endpoint masquerade as an applied change.
    """
    if not resp:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"ConversationService/{method} returned an empty answer",
            "a non-empty JSON object answering the call",
            "empty response body (no fields at all)",
            "verify the Antigravity language server handled the call; an empty "
            "answer is not evidence that anything happened",
        )
    return resp


def _ag_require_same_conversation(method: str, resp: Dict[str, Any], conv_id: str) -> None:
    """Lane C (defect 04): an answer about another conversation is a refusal."""
    resp_id = resp.get("id")
    if isinstance(resp_id, str) and resp_id.strip() and resp_id != conv_id:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            f"ConversationService/{method} answered about another conversation",
            f"the requested conversation id {conv_id}",
            f"id {resp_id!r}",
            "inspect the ConversationService endpoint and the request payload",
        )


def _ag_annotations_cover(requested: Dict[str, Any], candidate: Any) -> bool:
    """True when candidate is a mapping carrying every requested value."""
    if not isinstance(candidate, dict):
        return False
    return all(candidate.get(key) == value for key, value in requested.items())


def _cmd_conv_create_idle(args: argparse.Namespace) -> int:
    _require_ag_dispatcher(args)
    payload: Dict[str, Any] = {}
    project_id = (
        args.project_id
        if args.project_id is not None
        else os.environ.get("ANTIGRAVITY_PROJECT_ID") or ""
    ).strip()
    if project_id:
        payload["projectId"] = project_id
    if args.title is not None and args.title.strip():
        payload["title"] = args.title.strip()
    if args.model is not None and args.model.strip():
        payload["model"] = args.model.strip()
    if args.tags:
        payload["tags"] = [t for t in args.tags if t.strip()]

    resp = _ag_conv_rpc(
        "CreateConversation", payload, timeout_seconds=args.timeout_seconds
    )
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else {}
    conv_id = conv.get("id")
    if not isinstance(conv_id, str) or not conv_id.strip():
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "CreateConversation returned no conversation.id",
            "non-empty conversation.id",
            repr(conv_id),
            "inspect ConversationService CreateConversation response",
        )
    if args.json:
        print(
            json.dumps(
                {"ok": True, "conversation_id": conv_id, "conversation": conv},
                ensure_ascii=False,
            )
        )
    else:
        print(f"[OK] Created idle conversation: {conv_id}")
    return 0


def _cmd_conv_status(args: argparse.Namespace) -> int:
    _require_ag_dispatcher(args)
    conv_id = (args.conversation or "").strip()
    if not conv_id:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "--conversation must be non-empty",
            "a conversation UUID",
            repr(args.conversation),
            "pass --conversation <uuid>",
        )
    resp = _ag_conv_rpc(
        "GetConversation",
        {"conversationId": conv_id},
        timeout_seconds=args.timeout_seconds,
    )
    _ag_require_answered("GetConversation", resp)
    _ag_require_same_conversation("GetConversation", resp, conv_id)
    state = resp.get("state") if isinstance(resp.get("state"), dict) else {}
    annotations = resp.get("annotations") if isinstance(resp.get("annotations"), dict) else {}
    run_state = state.get("runState") or "unknown"
    update_time = state.get("updateTime") or ""
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "conversation_id": resp.get("id") or conv_id,
                    "run_state": run_state,
                    "update_time": update_time,
                    "annotations": annotations,
                    "conversation": resp,
                },
                ensure_ascii=False,
            )
        )
    else:
        title = annotations.get("title") or ""
        archived = annotations.get("archived")
        print(
            f"[OK] Conversation {resp.get('id') or conv_id}: "
            f"runState={run_state}, archived={archived}, title={title!r}, updateTime={update_time}"
        )
    return 0


def _cmd_conv_update(args: argparse.Namespace) -> int:
    _require_ag_dispatcher(args)
    conv_id = (args.conversation or "").strip()
    if not conv_id:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "--conversation must be non-empty",
            "a conversation UUID",
            repr(args.conversation),
            "pass --conversation <uuid>",
        )
    annotations: Dict[str, Any] = {}
    if args.title is not None:
        annotations["title"] = args.title
    if args.archive:
        annotations["archived"] = True
    elif args.unarchive:
        annotations["archived"] = False
    if args.pin:
        annotations["pinned"] = True
    elif args.unpin:
        annotations["pinned"] = False
    if args.tags:
        annotations["tags"] = [t for t in args.tags if t.strip()]
    if not annotations:
        raise HandoffRelayRefusal(
            AG_CARRIER_REF,
            "conv-update requires at least one annotation change",
            "one of --title, --archive, --unarchive, --pin, --unpin, or --tag",
            "no annotation flags supplied",
            "specify at least one annotation field to update",
        )
    # Lane C (defect 04): success is reported only on the answer's own
    # confirmation, or on a read-back that shows the requested annotations
    # applied. Anything else — an empty answer, another conversation, an
    # unchanged value — is a refusal, and the requested values are never
    # echoed back as applied.
    try:
        resp = _ag_conv_rpc(
            "UpdateConversation",
            {"conversationId": conv_id, "annotations": annotations},
            timeout_seconds=args.timeout_seconds,
        )
        _ag_require_answered("UpdateConversation", resp)
        _ag_require_same_conversation("UpdateConversation", resp, conv_id)
        confirmed_by = ""
        confirmed_annotations: Dict[str, Any] = {}
        if _ag_annotations_cover(annotations, resp.get("annotations")):
            confirmed_by = "response"
            confirmed_annotations = resp["annotations"]
        else:
            readback = _ag_conv_rpc(
                "GetConversation",
                {"conversationId": conv_id},
                timeout_seconds=args.timeout_seconds,
            )
            _ag_require_answered("GetConversation", readback)
            _ag_require_same_conversation("GetConversation", readback, conv_id)
            if _ag_annotations_cover(annotations, readback.get("annotations")):
                confirmed_by = "readback"
                confirmed_annotations = readback["annotations"]
        if not confirmed_by:
            raise HandoffRelayRefusal(
                AG_CARRIER_REF,
                "UpdateConversation returned no confirmation of the requested annotations",
                "the response's own annotations covering every requested value, or "
                "a read-back showing them applied",
                "neither the answer nor the read-back carries the requested values",
                "run conv-status to see the actual state; an unconfirmed update is "
                "not evidence that anything was applied",
            )
    except HandoffRelayRefusal as exc:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "conversation_id": conv_id,
                        "confirmed": False,
                        "detail": exc.reason,
                    },
                    ensure_ascii=False,
                )
            )
        raise
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "conversation_id": resp.get("id") or conv_id,
                    "confirmation": confirmed_by,
                    "annotations": confirmed_annotations,
                    "conversation": resp,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"[OK] Updated conversation {resp.get('id') or conv_id} (confirmed by {confirmed_by})")
    return 0


def _cmd_conv_list(args: argparse.Namespace) -> int:
    _require_ag_dispatcher(args)
    payload: Dict[str, Any] = {"includeArchived": bool(args.include_archived)}
    if not args.all_projects:
        project_id = (
            args.project_id
            if args.project_id is not None
            else os.environ.get("ANTIGRAVITY_PROJECT_ID") or ""
        ).strip()
        if project_id:
            payload["projectId"] = project_id
    if args.tags:
        payload["tags"] = [t for t in args.tags if t.strip()]
    if args.page_size is not None:
        if not (1 <= args.page_size <= 100):
            raise HandoffRelayRefusal(
                AG_CARRIER_REF,
                "--page-size must be between 1 and 100",
                "integer 1..100",
                str(args.page_size),
                "pass a valid --page-size in 1..100",
            )
        payload["pageSize"] = args.page_size

    resp = _ag_conv_rpc(
        "ListConversations", payload, timeout_seconds=args.timeout_seconds
    )
    _ag_require_answered("ListConversations", resp)
    convs = resp.get("conversations") if isinstance(resp.get("conversations"), list) else []
    next_token = resp.get("nextPageToken") or ""
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "conversations": convs,
                    "next_page_token": next_token,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"[OK] Listed {len(convs)} conversation(s)")
        for item in convs:
            if not isinstance(item, dict):
                continue
            ann = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
            st = item.get("state") if isinstance(item.get("state"), dict) else {}
            print(
                f"  - {item.get('id', '?')} | runState={st.get('runState', '?')} | "
                f"archived={ann.get('archived', False)} | title={ann.get('title', '')!r}"
            )
    return 0


# ---------------------------------------------------------------------------
# Subcommand: serve — Claude Code MCP Channel Provider
# ---------------------------------------------------------------------------
def _truncate_channel_content(subject: str, body: str) -> str:
    content = f"{subject}\n\n{body}"
    if len(content) <= MAX_CHANNEL_CONTENT_LEN:
        return content
    keep = MAX_CHANNEL_CONTENT_LEN - len(TRUNCATION_MARKER)
    return content[:keep] + TRUNCATION_MARKER


def _build_channel_meta(packet: Dict[str, Any]) -> Dict[str, str]:
    from_info = packet.get("from") if isinstance(packet.get("from"), dict) else {}
    to_info = packet.get("to") if isinstance(packet.get("to"), dict) else {}
    meta: Dict[str, str] = {
        "packet_id": str(packet.get("packet_id") or ""),
        "kind": str(packet.get("kind") or ""),
        "from_role": str(from_info.get("role") or ""),
        "from_actor": str(from_info.get("actor_id") or ""),
        "authority": str(packet.get("authority") or "notify_only"),
        "to_role": str(to_info.get("role") or ""),
    }
    skill = packet.get("skill")
    if skill is not None and str(skill):
        meta["skill"] = str(skill)
    plan_ref = packet.get("plan_ref")
    if plan_ref is not None and str(plan_ref):
        meta["plan_ref"] = str(plan_ref)
    return meta


class ChannelServer:
    """Newline-delimited JSON-RPC 2.0 MCP server declaring claude/channel."""

    def __init__(
        self,
        repo_root: Path,
        role_id: str,
        actor_id: str,
        installation_id: str,
        registry: Dict[str, Any],
        in_stream: TextIO,
        out_stream: TextIO,
        err_stream: TextIO,
        poll_ms: int = 1000,
    ) -> None:
        self.repo_root = repo_root
        self.role_id = role_id
        self.actor_id = actor_id
        self.installation_id = installation_id
        self.registry = registry
        self.in_stream = in_stream
        self.out_stream = out_stream
        self.err_stream = err_stream
        self.poll_interval = max(poll_ms, 1) / 1000.0

        self._write_lock = threading.Lock()
        self._poll_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._poller: Optional[threading.Thread] = None
        self._bad_files: set[str] = set()

    def _log(self, message: str) -> None:
        try:
            self.err_stream.write(f"[handoff-channel] {message}\n")
            self.err_stream.flush()
        except OSError:
            pass

    def _send_json(self, payload: Dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._write_lock:
            self.out_stream.write(line)
            self.out_stream.flush()

    def _send_result(self, req_id: Any, result: Dict[str, Any]) -> None:
        self._send_json({"jsonrpc": "2.0", "id": req_id, "result": result})

    def _send_error(self, req_id: Any, code: int, message: str) -> None:
        self._send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": code, "message": message},
            }
        )

    def _start_poller(self) -> None:
        with self._poll_lock:
            if self._poller is not None:
                return
            self._poller = threading.Thread(
                target=self._poll_loop, name="handoff-poller", daemon=True
            )
            self._poller.start()

    def _deliver_pending(self) -> None:
        inbox_dir, delivered_dir = _role_dirs(self.repo_root, self.role_id)
        for path in _iter_packet_files(inbox_dir):
            if self._stop_event.is_set():
                return
            if path.name in self._bad_files:
                continue
            packet = _read_packet_file(path)
            if packet is None:
                self._bad_files.add(path.name)
                self._log(f"skipping unreadable/malformed packet file: {path.name}")
                continue
            subject = str(packet.get("subject") or "")
            body = str(packet.get("body") or "")
            notification = {
                "jsonrpc": "2.0",
                "method": "notifications/claude/channel",
                "params": {
                    "content": _truncate_channel_content(subject, body),
                    "meta": _build_channel_meta(packet),
                },
            }
            delivered_dir.mkdir(parents=True, exist_ok=True)
            dest = delivered_dir / path.name
            # At-least-once: send first, mark afterwards. A crash between the two
            # re-sends the packet on the next start (the receiver de-duplicates by
            # packet_id); the reverse order could lose a packet silently.
            try:
                self._send_json(notification)
            except OSError as exc:
                self._log(f"stdout write failed while delivering {path.name}: {exc}")
                self._stop_event.set()
                return
            try:
                os.replace(path, dest)
            except FileNotFoundError:
                continue
            except OSError as exc:
                # Sent but still pending on disk: stop instead of re-sending it
                # on every poll; the receiver can `ack` it by hand.
                self._log(f"sent but not moved to delivered/: {path.name}: {exc}")
                self._stop_event.set()
                return

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._deliver_pending()
            except Exception as exc:  # keep poller alive on unexpected fs glitches
                self._log(f"poller error: {exc}")
            self._stop_event.wait(self.poll_interval)

    def _handle_handoff_reply(self, arguments: Any) -> Dict[str, Any]:
        if not isinstance(arguments, dict):
            return {
                "content": [{"type": "text", "text": "arguments must be an object"}],
                "isError": True,
            }
        allowed_keys = {"packet_id", "text", "verdict"}
        extra = set(arguments.keys()) - allowed_keys
        if extra:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"unexpected argument(s): {', '.join(sorted(extra))}",
                    }
                ],
                "isError": True,
            }
        packet_id = arguments.get("packet_id")
        text = arguments.get("text")
        verdict = arguments.get("verdict")
        if not isinstance(packet_id, str) or not packet_id.strip():
            return {
                "content": [{"type": "text", "text": "packet_id must be a non-empty string"}],
                "isError": True,
            }
        if not isinstance(text, str) or not text.strip():
            return {
                "content": [{"type": "text", "text": "text must be a non-empty string"}],
                "isError": True,
            }
        body = text.replace("\r\n", "\n").replace("\r", "\n")
        if len(body) > MAX_BODY_LEN or "\x00" in body:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"text must be <= {MAX_BODY_LEN} chars without null bytes",
                    }
                ],
                "isError": True,
            }
        if verdict is not None and verdict not in ("pass", "fail", "info"):
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"invalid verdict {verdict!r}; expected pass, fail, or info",
                    }
                ],
                "isError": True,
            }

        packet_id = packet_id.strip()
        inbox_dir, delivered_dir = _role_dirs(self.repo_root, self.role_id)
        # The poller may still be moving the file inbox -> delivered right
        # after the notification went out (at-least-once order): look in both
        # places and give the move a moment instead of reporting "unknown".
        found = None
        for _ in range(25):
            found = _find_packet(delivered_dir, packet_id) or _find_packet(inbox_dir, packet_id)
            if found is not None:
                break
            time.sleep(0.02)
        if found is None:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Unknown packet_id '{packet_id}' in {self.role_id} delivered/ or inbox/",
                    }
                ],
                "isError": True,
            }
        _, original = found
        orig_from = original.get("from")
        target_role = orig_from.get("role") if isinstance(orig_from, dict) else None
        if (
            not isinstance(target_role, str)
            or not ROLE_ID_RE.match(target_role)
            or target_role not in (self.registry.get("roles") or {})
        ):
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Original packet sender role {target_role!r} is not a valid registered role",
                    }
                ],
                "isError": True,
            }

        orig_subject = str(original.get("subject") or "").replace("\r", " ").replace("\n", " ")
        reply_subject = f"Re: {orig_subject}"[:MAX_SUBJECT_LEN]
        reply_facts: Dict[str, str] = {"verdict": str(verdict)} if verdict is not None else {}
        new_id = _generate_packet_id()
        reply_packet, filename = _build_packet(
            kind="reply",
            packet_id=new_id,
            in_reply_to=packet_id,
            from_role=self.role_id,
            from_actor=self.actor_id,
            from_installation=self.installation_id,
            to_role=target_role,
            skill=None,
            authority="notify_only",
            plan_ref=None,
            subject=reply_subject,
            body=body,
            facts=reply_facts,
        )
        target_inbox, _ = _role_dirs(self.repo_root, target_role)
        written = _atomic_write_packet(target_inbox, filename, reply_packet)
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Reply {new_id} queued for {target_role}: {written}",
                }
            ],
            "isError": False,
        }

    def _handle_message(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            self._log(f"ignoring non-object JSON-RPC payload: {type(msg).__name__}")
            return
        method = msg.get("method")
        has_id = "id" in msg
        req_id = msg.get("id")
        params = msg.get("params")

        if method == "notifications/initialized":
            self._start_poller()
            return

        if not has_id:
            # Other notifications are ignored per contract.
            return

        if method == "initialize":
            client_version = None
            if isinstance(params, dict):
                pv = params.get("protocolVersion")
                if isinstance(pv, str) and pv.strip():
                    client_version = pv.strip()
            self._send_result(
                req_id,
                {
                    "protocolVersion": client_version or DEFAULT_PROTOCOL_VERSION,
                    "capabilities": {
                        "experimental": {"claude/channel": {}},
                        "tools": {},
                    },
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                },
            )
            return

        if method == "ping":
            self._send_result(req_id, {})
            return

        if method == "tools/list":
            self._send_result(req_id, {"tools": [HANDOFF_REPLY_TOOL]})
            return

        if method == "tools/call":
            if not isinstance(params, dict):
                self._send_error(req_id, -32602, "tools/call params must be an object")
                return
            tool_name = params.get("name")
            if tool_name != "handoff_reply":
                self._send_error(req_id, -32602, f"Unknown tool: {tool_name!r}")
                return
            result = self._handle_handoff_reply(params.get("arguments", {}))
            self._send_result(req_id, result)
            return

        self._send_error(req_id, -32601, f"Method not found: {method!r}")

    def run(self) -> int:
        try:
            while not self._stop_event.is_set():
                line = self.in_stream.readline()
                if line == "":
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    self._log(f"malformed JSON line ignored: {exc}")
                    continue
                self._handle_message(msg)
        finally:
            self._stop_event.set()
            with self._poll_lock:
                poller = self._poller
            if poller is not None and poller.is_alive():
                poller.join(timeout=2.0)
        return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.poll_ms is not None and args.poll_ms < 1:
        raise HandoffRelayRefusal(
            HANDOFFS_REF,
            "--poll-ms must be a positive integer",
            "--poll-ms >= 1",
            f"--poll-ms={args.poll_ms}",
            "pass a positive millisecond polling interval",
        )
    repo_root = _require_repo_root(args.repo_root)
    registry = _load_and_validate_registry(repo_root)
    _require_relay_enabled(registry)
    role_id = _require_valid_role(registry, args.role, "--role")
    _, actor_role, actor_inst = _require_admitted_actor(registry, args.from_actor)
    if actor_role != role_id:
        raise HandoffRelayRefusal(
            REGISTRY_REF,
            "--from-actor role does not match --role",
            f"an admitted binding for role '{role_id}'",
            f"--from-actor resolves to role '{actor_role}'",
            "pass the actor_id belonging to --role",
        )

    server = ChannelServer(
        repo_root=repo_root,
        role_id=role_id,
        actor_id=args.from_actor.strip(),
        installation_id=actor_inst,
        registry=registry,
        in_stream=sys.stdin,
        out_stream=sys.stdout,
        err_stream=sys.stderr,
        poll_ms=args.poll_ms,
    )
    return server.run()


# ---------------------------------------------------------------------------
# Subcommand: doctor (with in-process protocol self-test)
# ---------------------------------------------------------------------------
class _QueueStream:
    """In-memory line stream backed by queue.Queue for in-process self-test."""

    def __init__(self) -> None:
        self._q: queue.Queue[Optional[str]] = queue.Queue()
        self._closed = False

    def write(self, data: str) -> int:
        if not self._closed:
            self._q.put(data)
        return len(data)

    def flush(self) -> None:
        return None

    def readline(self, timeout: float = 5.0) -> str:
        try:
            item = self._q.get(timeout=timeout)
        except queue.Empty:
            return ""
        if item is None:
            return ""
        return item

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._q.put(None)


def _check_path_writable_readonly(target: Path) -> Tuple[bool, Path]:
    """Check whether `target` (or its nearest existing ancestor) is writable
    without creating any files or directories."""
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return os.access(probe, os.W_OK), probe


def _run_protocol_self_test() -> None:
    """Exercise ChannelServer end-to-end inside an isolated temp directory."""
    with tempfile.TemporaryDirectory(prefix="handoff_selftest_") as tmpdir:
        tmp_root = Path(tmpdir).resolve()
        sender_actor = "selftest/app::claude-code::cc-main::role-sender"
        receiver_actor = "selftest/app::claude-code::cc-main::role-receiver"
        registry: Dict[str, Any] = {
            "schema_version": "1.1.0",
            "project_id": "selftest/app",
            "installations": {
                "cc-main": {"harness_id": "claude-code", "status": "active"}
            },
            "roles": {
                "role-sender": {
                    "bindings": {
                        "cc-main": {"actor_id": sender_actor, "status": "active"}
                    }
                },
                "role-receiver": {
                    "bindings": {
                        "cc-main": {"actor_id": receiver_actor, "status": "active"}
                    }
                },
            },
            "scenario": {"profile": "active_development", "handoff_relay": "enabled"},
        }

        c2s = _QueueStream()
        s2c = _QueueStream()
        err = _QueueStream()
        server = ChannelServer(
            repo_root=tmp_root,
            role_id="role-receiver",
            actor_id=receiver_actor,
            installation_id="cc-main",
            registry=registry,
            in_stream=c2s,  # type: ignore[arg-type]
            out_stream=s2c,  # type: ignore[arg-type]
            err_stream=err,  # type: ignore[arg-type]
            poll_ms=20,
        )
        srv_thread = threading.Thread(target=server.run, daemon=True)
        srv_thread.start()

        try:
            # 1. initialize
            c2s.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18"},
                    }
                )
                + "\n"
            )
            init_resp = json.loads(s2c.readline(timeout=3.0))
            if (
                init_resp.get("result", {})
                .get("capabilities", {})
                .get("experimental", {})
                .get("claude/channel")
                != {}
            ):
                raise RuntimeError("self-test: initialize missing claude/channel capability")

            # 2. notifications/initialized + deliver one packet
            pkt_id = _generate_packet_id()
            pkt, fname = _build_packet(
                kind="handoff",
                packet_id=pkt_id,
                in_reply_to=None,
                from_role="role-sender",
                from_actor=sender_actor,
                from_installation="cc-main",
                to_role="role-receiver",
                skill=None,
                authority="notify_only",
                plan_ref=None,
                subject="Doctor self-test",
                body="Self-test packet body.",
                facts={},
            )
            recv_inbox, recv_delivered = _role_dirs(tmp_root, "role-receiver")
            _atomic_write_packet(recv_inbox, fname, pkt)

            c2s.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            )
            notif = json.loads(s2c.readline(timeout=3.0))
            if notif.get("method") != "notifications/claude/channel":
                raise RuntimeError(f"self-test: expected channel notification, got {notif!r}")
            if notif.get("params", {}).get("meta", {}).get("packet_id") != pkt_id:
                raise RuntimeError("self-test: notification packet_id mismatch")
            # At-least-once delivery: the notification goes out first and the
            # move to delivered/ follows immediately; give it a moment.
            moved = False
            for _ in range(300):
                if (recv_delivered / fname).is_file():
                    moved = True
                    break
                time.sleep(0.01)
            if not moved:
                raise RuntimeError("self-test: packet was not moved to delivered/")

            # 3. tools/list
            c2s.write(
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n"
            )
            tools_resp = json.loads(s2c.readline(timeout=3.0))
            tools = tools_resp.get("result", {}).get("tools", [])
            if len(tools) != 1 or tools[0].get("name") != "handoff_reply":
                raise RuntimeError(f"self-test: unexpected tools/list response: {tools_resp!r}")

            # 4. tools/call (handoff_reply)
            c2s.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "handoff_reply",
                            "arguments": {
                                "packet_id": pkt_id,
                                "text": "Self-test reply ok.",
                                "verdict": "pass",
                            },
                        },
                    }
                )
                + "\n"
            )
            call_resp = json.loads(s2c.readline(timeout=3.0))
            if call_resp.get("result", {}).get("isError") is not False:
                raise RuntimeError(f"self-test: handoff_reply failed: {call_resp!r}")
            sender_inbox, _ = _role_dirs(tmp_root, "role-sender")
            if len(_iter_packet_files(sender_inbox)) != 1:
                raise RuntimeError("self-test: reply packet missing from sender inbox/")
        finally:
            c2s.close()
            srv_thread.join(timeout=3.0)


def _recorded_chats_lines(repo_root: Path, installation_id: str) -> List[str]:
    """Wave S: the role chats manage launched on an installation — the
    ``launch.roles`` of its latest manage report. ``doctor`` only states them;
    an unreadable report is reported, never raised."""
    none = "Recorded chats: none"
    try:
        report_path, report = find_latest_report(repo_root, installation_id, "manage")
    except (ValueError, OSError):
        return [f"{none} (the manage report directory is unreadable)"]
    if report_path is None:
        return [f"{none} (no manage report for installation {installation_id})"]
    if report is None:
        return [f"{none} (the latest manage report is unreadable: {report_path})"]
    # find_latest_report returns validated reports only: a present launch
    # section has the closed shape of Wave S (dict roles, dict records).
    launch = report.get("launch")
    roles = launch.get("roles") if isinstance(launch, dict) else None
    if not isinstance(roles, dict) or not roles:
        return [f"{none} (the latest manage report records no launch)"]
    lines = [f"Recorded chats (latest manage report, installation {installation_id}):"]
    for role_id in sorted(roles, key=str):
        record = roles[role_id]
        session_id = record.get("session_id")
        if session_id:
            lines.append(f"  {role_id}  {session_id}  {record.get('activation')}")
        else:
            lines.append(f"  {role_id}  (no chat: {record.get('activation')})")
    return lines


def _launch_record_lines(
    repo_root: Path, installation_id: str, effective: Dict[str, str]
) -> List[str]:
    """Wave U: the interaction mode of the latest launch record next to the
    effective mode of the installation. Stated when it matters — under
    chain, or when the two differ. A difference is reported, never repaired:
    the registry and the launch record keep their values."""
    report_path, report, launch = _launch_record(repo_root, installation_id)
    if launch is not None:
        # A validated report names a mode or no key; absent means route.
        recorded = launch.get("interaction_mode", "route")
        head = (
            f"Launch record: {recorded} (run {report.get('run_id')}, "
            f"installation {installation_id})"
        )
        if recorded == effective["mode"]:
            return [f"{head} - matches the effective mode"]
        return [
            f"{head} - DIFFERS from the effective mode {effective['mode']}: the role "
            "chats were launched under another mode; relaunch the team "
            "(relaunch-team) or change the mode through manage-meta-project"
        ]
    if effective["mode"] != "chain":
        return []
    if report_path is None:
        why = f"no manage report for installation {installation_id}"
    elif report is None:
        why = f"the latest manage report is unreadable: {report_path}"
    else:
        why = "the latest manage report records no launch"
    return [f"Launch record: none ({why}) - chain needs role chats launched under chain"]


def _native_provider_lines(
    repo_root: Optional[Path],
    registry: Optional[Dict[str, Any]],
    located: Optional[Tuple[Dict[str, Any], str, str]],
) -> List[str]:
    """Wave S: what ``doctor`` states about native sessions — the dispatcher
    binding of the actor's installation, the provider it enables, and the
    chats manage launched on it. Wave U adds the effective interaction mode
    (resolved the way the inspector resolves it, never the raw registry key)
    and the mode of the latest launch record. Read-only in every state."""
    if located is None or registry is None:
        context = "actor unresolved" if registry is not None else "no registry"
        return [
            f"Dispatcher binding: unknown ({context})",
            f"Interaction mode: unknown ({context})",
            f"Native session provider: none ({context})",
            f"Recorded chats: none ({context})",
        ]
    _, _, inst_id = located
    binding, source = _declared_dispatcher_binding(registry, inst_id)
    if binding == "orchestrator-hosted":
        if _installation_harness(registry, inst_id) == "antigravity":
            provider = (
                "antigravity-agentapi (delivers into a role conversation via the "
                "app CLI; needs ANTIGRAVITY_LS_ADDRESS in the agent terminal)"
            )
        else:
            provider = "zcode-session (delivers into a launched role chat)"
    else:
        provider = "none (the dispatcher binding is not orchestrator-hosted)"
    mode = resolve_interaction_mode(registry, inst_id)
    mode_line = (
        f"Interaction mode: {mode['mode']} (installation {inst_id}, source: {mode['source']})"
    )
    if mode["note"]:
        mode_line += f" - {mode['note']}"
    lines = [
        f"Dispatcher binding: {binding} (installation {inst_id}, source: {source})",
        mode_line,
        f"Native session provider: {provider}",
    ]
    if repo_root is None:
        lines.append("Recorded chats: none (no repository)")
    else:
        lines.extend(_recorded_chats_lines(repo_root, inst_id))
        lines.extend(_launch_record_lines(repo_root, inst_id, mode))
    return lines


def _cmd_doctor(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_root)
    if repo_root is None:
        print("Repository root: not found (.agents/meta-project.json missing)")
        print("Relay policy: disabled (source: default)")
        for line in _native_provider_lines(None, None, None):
            print(line)
        return 0

    registry, load_error = load_registry(repo_root)
    if load_error or registry is None:
        print(f"Repository root: {repo_root}")
        print(f"Registry status: error ({load_error})")
        print("Relay policy: disabled (source: default)")
        for line in _native_provider_lines(repo_root, None, None):
            print(line)
        return 0

    policy_info = resolve_handoff_relay_policy(registry)
    inbox_root = repo_root / HANDOFFS_REL
    writable, checked_ancestor = _check_path_writable_readonly(inbox_root)

    actor_id = args.from_actor.strip()
    located = locate_binding(registry, actor_id)
    if located is not None:
        binding, role_id, inst_id = located
        denial = evaluate_actor_admission(registry, dict(binding, installation_id=inst_id))
        admission_status = "admitted" if denial is None else f"not admitted ({denial})"
        snippet_role = role_id
    else:
        role_id = "<unresolved>"
        admission_status = "unresolved"
        snippet_role = "<role_id>"

    script_abs = Path(__file__).resolve().as_posix()
    mcp_snippet = {
        "command": "python",
        "args": [
            script_abs,
            "serve",
            "--role",
            snippet_role,
            "--from-actor",
            actor_id,
            "--repo-root",
            str(repo_root),
        ],
    }

    print(f"Relay policy: {policy_info['policy']} (source: {policy_info['source']})")
    print(
        f"Inbox root: {inbox_root} "
        f"(writable: {'yes' if writable else 'no'}, checked: {checked_ancestor})"
    )
    print(f"Actor: {actor_id} -> role: {role_id} ({admission_status})")
    for line in _native_provider_lines(repo_root, registry, located):
        print(line)
    print("Claude Code .mcp.json entry:")
    print(json.dumps(mcp_snippet, indent=2, ensure_ascii=False))
    print("Caveats:")
    print("  - Claude Code channels are a research preview; the protocol may change.")
    print(
        "  - Start the session with the channel named in --channels "
        "(custom servers: --dangerously-load-development-channels server:<name>)."
    )
    print("  - Interactive sessions only (not available in non-interactive/headless runs).")

    if policy_info["policy"] != "enabled":
        print(
            "[INFO] Handoff relay is disabled; no files were created and "
            "live relay commands will refuse until enabled."
        )
        return 0

    _run_protocol_self_test()
    print("[OK] protocol self-test passed")
    return 0


# ---------------------------------------------------------------------------
# Argument parser and entrypoint
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Meta-project handoff packet inbox and Claude Code MCP channel provider."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_send = sub.add_parser("send", help="Queue a handoff packet for a target role")
    p_send.add_argument("--from-actor", required=True, help="Qualified sender actor_id")
    p_send.add_argument("--to-role", required=True, help="Target role id")
    p_send.add_argument("--skill", default=None, help="Optional skill directory name")
    p_send.add_argument("--subject", required=True, help="Single-line subject (1..200 chars)")
    p_send.add_argument("--body", default=None, help="Packet body text (1..16384 chars)")
    p_send.add_argument(
        "--body-file", default=None, help="UTF-8 file containing the packet body"
    )
    p_send.add_argument(
        "--facts-json",
        default=None,
        help="JSON object string or path to a JSON file of scalar facts",
    )
    p_send.add_argument("--plan-ref", default=None, help="Optional plan reference")
    # Wave U: the chain protocol (skills/relay-handoff/references/chain-protocol.md)
    p_send.add_argument(
        "--kind",
        default="handoff",
        choices=PACKET_KINDS,
        help="Packet kind: handoff (default), escalation or rework",
    )
    p_send.add_argument(
        "--roster",
        default=None,
        help=(
            "Launched role chats of the task: JSON array of {role, session_id} "
            "inline or as a path to a JSON file"
        ),
    )
    p_send.add_argument(
        "--attempt",
        default=None,
        help=f"Fix round of the packet, 1..{FIX_ROUNDS} (any round on an escalation)",
    )
    p_send.add_argument(
        "--mode",
        default=None,
        choices=VALID_INTERACTION_MODES,
        help=(
            "Interaction mode of the task; set by the recorded dispatcher on "
            "its first packet only"
        ),
    )
    p_send.add_argument("--repo-root", default=None, help="Repository root path")
    p_send.add_argument(
        "--dry-run", action="store_true", help="Print packet and target path without writing"
    )
    p_send.add_argument("--json", action="store_true", help="Emit JSON output")

    p_list = sub.add_parser("list", help="List handoff packets for a role")
    p_list.add_argument("--role", required=True, help="Role id")
    p_list.add_argument(
        "--include-delivered",
        action="store_true",
        help="Include delivered packets after pending ones",
    )
    p_list.add_argument("--repo-root", default=None, help="Repository root path")
    p_list.add_argument("--json", action="store_true", help="Emit JSON array")

    p_watch = sub.add_parser(
        "watch",
        help="Receiver-side: poll a role inbox and exit on the first new packet",
    )
    p_watch.add_argument("--role", required=True, help="Role id whose inbox is watched")
    p_watch.add_argument(
        "--known-ids",
        default=None,
        help="CSV of packet ids already read; they never trigger the exit "
             "(the ack-hygiene restart rule)",
    )
    p_watch.add_argument(
        "--expect",
        type=int,
        default=1,
        help="Exit once this many new packets have arrived (default 1)",
    )
    p_watch.add_argument(
        "--interval-seconds",
        type=float,
        default=20.0,
        help="Poll interval in seconds (default 20)",
    )
    p_watch.add_argument(
        "--timeout-minutes",
        type=float,
        default=None,
        help="Exit after this many minutes with a timed-out summary "
             "(default: none - exit on packet or kill)",
    )
    p_watch.add_argument("--repo-root", default=None, help="Repository root path")
    p_watch.add_argument("--json", action="store_true", help="Emit JSON output")

    p_read = sub.add_parser("read", help="Print the body of a handoff packet")
    p_read.add_argument("--role", required=True, help="Role id")
    p_read.add_argument("--packet", required=True, help="Packet id (h-...)")
    p_read.add_argument("--repo-root", default=None, help="Repository root path")
    p_read.add_argument(
        "--json", action="store_true", help="Print the whole packet, not only its body"
    )
    p_read.add_argument(
        "--path-only",
        action="store_true",
        help="Print the resolved absolute packet file path for direct read_file",
    )
    p_read.add_argument(
        "--out",
        default=None,
        help="Write packet output atomically with LF line endings to <path>",
    )

    p_ack = sub.add_parser("ack", help="Move a pending packet from inbox/ to delivered/")
    p_ack.add_argument("--role", required=True, help="Role id")
    p_ack.add_argument("--packet", required=True, help="Packet id (h-...)")
    p_ack.add_argument("--repo-root", default=None, help="Repository root path")

    p_delivered = sub.add_parser(
        "delivered",
        help="Sender-side: move a packet the sender delivered to delivered/",
    )
    p_delivered.add_argument("--from-actor", required=True, help="Qualified sender actor_id")
    p_delivered.add_argument("--role", required=True, help="Role id the packet is addressed to")
    p_delivered.add_argument("--packet", required=True, help="Packet id (h-...)")
    p_delivered.add_argument(
        "--via",
        required=True,
        help="Sender-side provider that pushed the packet (zcode-session or antigravity-agentapi)",
    )
    p_delivered.add_argument("--repo-root", default=None, help="Repository root path")
    p_delivered.add_argument("--json", action="store_true", help="Emit JSON output")

    p_push = sub.add_parser(
        "push",
        help="Sender-side: push a stored packet into an Antigravity role conversation via the agentapi CLI",
    )
    p_push.add_argument("--from-actor", required=True, help="Qualified sender actor_id")
    p_push.add_argument("--role", required=True, help="Role id the packet is addressed to")
    p_push.add_argument("--packet", required=True, help="Packet id (h-...)")
    p_push.add_argument(
        "--conversation",
        default=None,
        help="Existing conversation id; omit to start a new conversation",
    )
    p_push.add_argument(
        "--title",
        default=None,
        help="Optional conversation title passed to agentapi via --title=<v>",
    )
    p_push.add_argument(
        "--model",
        default=None,
        help="Optional model passed to agentapi new-conversation via --model=<v> (new conversations only)",
    )
    p_push.add_argument(
        "--full-body",
        action="store_true",
        help="Include the packet body in the message (opt-in; bounded by the same limit)",
    )
    p_push.add_argument(
        "--timeout-seconds",
        type=int,
        default=AG_DEFAULT_TIMEOUT_SECONDS,
        help=f"Bound on the agentapi call in seconds (default {AG_DEFAULT_TIMEOUT_SECONDS})",
    )
    p_push.add_argument("--repo-root", default=None, help="Repository root path")
    p_push.add_argument("--json", action="store_true", help="Emit JSON output")

    p_conv_create = sub.add_parser(
        "conv-create-idle",
        help="Create an empty idle Antigravity conversation via loopback ConversationService",
    )
    p_conv_create.add_argument("--from-actor", required=True, help="Qualified dispatcher actor_id")
    p_conv_create.add_argument("--title", default=None, help="Conversation title")
    p_conv_create.add_argument("--model", default=None, help="Model alias or model ID")
    p_conv_create.add_argument("--tag", action="append", dest="tags", default=[], help="Conversation tag (repeatable)")
    p_conv_create.add_argument("--project-id", default=None, help="Project ID (defaults to ANTIGRAVITY_PROJECT_ID)")
    p_conv_create.add_argument("--timeout-seconds", type=int, default=AG_DEFAULT_TIMEOUT_SECONDS)
    p_conv_create.add_argument("--repo-root", default=None, help="Repository root path")
    p_conv_create.add_argument("--json", action="store_true", help="Emit JSON output")

    p_conv_status = sub.add_parser(
        "conv-status",
        help="Read runState and annotations via loopback ConversationService/GetConversation",
    )
    p_conv_status.add_argument("--from-actor", required=True, help="Qualified dispatcher actor_id")
    p_conv_status.add_argument("--conversation", required=True, help="Conversation UUID")
    p_conv_status.add_argument("--timeout-seconds", type=int, default=AG_DEFAULT_TIMEOUT_SECONDS)
    p_conv_status.add_argument("--repo-root", default=None, help="Repository root path")
    p_conv_status.add_argument("--json", action="store_true", help="Emit JSON output")

    p_conv_update = sub.add_parser(
        "conv-update",
        help="Update conversation annotations via loopback ConversationService/UpdateConversation",
    )
    p_conv_update.add_argument("--from-actor", required=True, help="Qualified dispatcher actor_id")
    p_conv_update.add_argument("--conversation", required=True, help="Conversation UUID")
    p_conv_update.add_argument("--title", default=None, help="Custom conversation title")
    arch_grp = p_conv_update.add_mutually_exclusive_group()
    arch_grp.add_argument("--archive", action="store_true", help="Archive conversation")
    arch_grp.add_argument("--unarchive", action="store_true", help="Unarchive conversation")
    pin_grp = p_conv_update.add_mutually_exclusive_group()
    pin_grp.add_argument("--pin", action="store_true", help="Pin conversation")
    pin_grp.add_argument("--unpin", action="store_true", help="Unpin conversation")
    p_conv_update.add_argument("--tag", action="append", dest="tags", default=[], help="Replace tags (repeatable)")
    p_conv_update.add_argument("--timeout-seconds", type=int, default=AG_DEFAULT_TIMEOUT_SECONDS)
    p_conv_update.add_argument("--repo-root", default=None, help="Repository root path")
    p_conv_update.add_argument("--json", action="store_true", help="Emit JSON output")

    p_conv_list = sub.add_parser(
        "conv-list",
        help="List conversations via loopback ConversationService/ListConversations",
    )
    p_conv_list.add_argument("--from-actor", required=True, help="Qualified dispatcher actor_id")
    p_conv_list.add_argument("--project-id", default=None, help="Filter by projectId (defaults to ANTIGRAVITY_PROJECT_ID)")
    p_conv_list.add_argument("--all-projects", action="store_true", help="Omit projectId filter")
    p_conv_list.add_argument("--tag", action="append", dest="tags", default=[], help="Filter by tag (repeatable)")
    p_conv_list.add_argument("--include-archived", action="store_true", help="Include archived conversations")
    p_conv_list.add_argument("--page-size", type=int, default=None, help="Page size (1..100)")
    p_conv_list.add_argument("--timeout-seconds", type=int, default=AG_DEFAULT_TIMEOUT_SECONDS)
    p_conv_list.add_argument("--repo-root", default=None, help="Repository root path")
    p_conv_list.add_argument("--json", action="store_true", help="Emit JSON output")

    p_serve = sub.add_parser(
        "serve", help="Run the stdio JSON-RPC 2.0 Claude Code channel provider"
    )
    p_serve.add_argument("--role", required=True, help="Role id whose inbox to watch")
    p_serve.add_argument("--from-actor", required=True, help="Qualified actor_id for replies")
    p_serve.add_argument("--repo-root", default=None, help="Repository root path")
    p_serve.add_argument(
        "--poll-ms",
        type=int,
        default=1000,
        help="Inbox polling interval in milliseconds (default: 1000)",
    )

    p_doctor = sub.add_parser(
        "doctor", help="Inspect relay state, print registration snippet, and self-test"
    )
    p_doctor.add_argument("--from-actor", required=True, help="Qualified actor_id")
    p_doctor.add_argument("--repo-root", default=None, help="Repository root path")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1

    dispatch = {
        "send": _cmd_send,
        "list": _cmd_list,
        "watch": _cmd_watch,
        "read": _cmd_read,
        "ack": _cmd_ack,
        "delivered": _cmd_delivered,
        "push": _cmd_push,
        "conv-create-idle": _cmd_conv_create_idle,
        "conv-status": _cmd_conv_status,
        "conv-update": _cmd_conv_update,
        "conv-list": _cmd_conv_list,
        "serve": _cmd_serve,
        "doctor": _cmd_doctor,
    }
    try:
        return dispatch[args.command](args)
    except HandoffRelayRefusal as exc:
        envelope = _error_envelope(
            REFUSED_CODE,
            exc.file_ref,
            exc.reason,
            exc.expected,
            exc.actual,
            exc.next_step,
        )
        print(envelope, file=sys.stderr)
        for detail in exc.details:
            print(detail, file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[ERROR] Unexpected handoff_channel failure: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
