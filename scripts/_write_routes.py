"""A44-W1: advisory write-route decisions — the helper for CHOICE (audit §5).

``decide_write_route`` answers ONE question for an agent that is about to
write: «what is the canonical procedure for THIS target?» It is NOT a
grant, NOT a bypass, and it NEVER exempts plan verification. Enforcement
remains exactly where it was: ``scripts/_workpolicy.py`` (``authorize_write``
semantics frozen for this wave) plus the boundaries/guard stack. This module
only routes — choosing the canonical owner+procedure so a refusal can name
ONE applicable next step instead of advising flags the calling tool does not
have (audit §2 F1).

Choice rationale (new module instead of extending ``_workpolicy.py``):
enforcement and guidance are different contracts — _workpolicy is the
fail-closed gate (frozen by the W1 scope note), this is a read-only
advisor consumed by the guards, the planner advisory, and skill text; a
small dedicated module keeps the gate byte-clean and the advisor auditable.

Output shape (audit §5 core seven, always present; extras additive):
    {schema, operation, zone, mode, direct_write, route,
     requires_confirmation, decision, targets, diagnostics, policy_active}

``mode`` is ALWAYS ``"manual"`` (legacy-effective) — Maintenance Mode
parsing is the W2 wave and is deliberately absent here. Unknown or
exactly-unknown operations produce diagnostics WITHOUT promising automatic
allowance (``decision == "diagnostics_only"``).

Zone classification mirrors ``hooks.dispatch._classify_target_path`` on the
SAME canonical primitives (``scripts._common.normalize_relpath``,
``scripts.check_boundaries.classify_path``) so there is no second truth;
callers that already classified (guards) may pass their verdicts via
``classified`` and skip the mirror entirely.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from scripts._common import normalize_relpath
from scripts._workpolicy import (
    parse_work_policy,
    resolve_maintenance_mode,
    resolve_work_policy,
)
from scripts.check_boundaries import classify_path, parse_boundaries

ROUTE_SCHEMA = "write-route/1"
#: A45-W2: kept as the documented legacy fallback value — the route output
#: ``mode`` is now RESOLVED per call (the effective Maintenance Mode); on a
#: malformed directive the resolver fails closed to this same value.
MODE_LEGACY_MANUAL = "manual"

# --- decision vocabulary (advisory — never an authorization) ---------------
DECISION_ALLOWED = "allowed"                        # policy gate adds no verdict
DECISION_ALLOWED_DIRECT = "allowed_direct"          # Green Zone carve-out
DECISION_PLAN_REQUIRED = "plan_required"            # canonical route = plan engine
DECISION_CONFIRM_REQUIRED = "confirm_required"      # per-call authorized mutator
DECISION_SEPARATE = "separate_decision"             # separate operator decision
DECISION_DIAGNOSTICS_ONLY = "diagnostics_only"      # unknown op — no promise
DECISION_STOP = "stop"                              # forbidden — report, do not retry

_DECISION_RANK = {
    DECISION_STOP: 6,
    DECISION_SEPARATE: 5,
    DECISION_DIAGNOSTICS_ONLY: 4,
    DECISION_PLAN_REQUIRED: 3,
    DECISION_CONFIRM_REQUIRED: 3,
    DECISION_ALLOWED_DIRECT: 2,
    DECISION_ALLOWED: 1,
}
_ZONE_RANK = {"black": 4, "red": 3, "yellow": 2, "green": 1, "outside": 0}

# --- action vocabulary ------------------------------------------------------
READ_ACTIONS = frozenset({
    "read", "view", "plan", "diagnostic", "diagnostics", "check", "scan",
    "inspect", "list", "status", "show",
})
DELETION_ACTIONS = frozenset({"delete", "remove", "purge", "rotate", "publish", "push"})
WRITE_ACTIONS = frozenset({
    "write", "edit", "create", "modify", "update", "append", "patch",
    "replace", "move", "rename", "promote", "apply", "shell", "bash", "run",
    "execute", "deploy", "install", "migrate", "archive", "touch", "mkdir",
})
KNOWN_ACTIONS = READ_ACTIONS | DELETION_ACTIONS | WRITE_ACTIONS

# --- canonical route texts (flag-free and neutral: hook reasons must never
# advise --confirm-write / ATTIC_ALLOW_WRITE to flag-less tools; the full
# authorization vocabulary lives in policies/work.md + templates/AGENTS.md) --
ROUTE_READONLY = "read-only surface — never gated"
ROUTE_GREEN = "Green Zone intake — free-write carve-out"
ROUTE_PLAN_KNOWLEDGE = (
    "apply_changes.py plan-knowledge route (operator-approved hashed plan; "
    "apply follows operator consent)"
)
ROUTE_PLAN_BUNDLE = "apply_changes.py plan-bundle route (operator-approved hashed plan)"
ROUTE_RECORD_EXP = "record_exp.py experience ledger (per-call authorized mutator)"
ROUTE_MANAGE_POLICY = "manage_policy.py safe editor (show/plan/apply with operator approval)"
ROUTE_POLICY_SEPARATE = "separate operator decision — policies are never auto-rewritten by update"
ROUTE_UPDATE_ATTIC = "source-project patch + update-attic — installed runtime is never hand-edited"
ROUTE_TASK_BOOKS = "task-book ledger tooling (record_step.py / tune-attic apply)"
ROUTE_TRUST = "dedicated trust/credentials tooling — separate operator decision"
ROUTE_PROTECTED = "protected target — separate operator decision; no canonical agent route"
ROUTE_GUARDED = "guarded content — consult policies/work.md layer table for the canonical owner"
ROUTE_DELETION = "separate operator decision (deletion/rotation/publishing)"
ROUTE_UNKNOWN_OP = "unknown operation — no automatic allowance is promised; report to the operator"
ROUTE_UNROUTABLE = "stop — unroutable target; report diagnostics to the operator"
ROUTE_OUTSIDE = "outside the attic workspace — standard tooling applies"


def _zone_of(raw: str, root: Path, spec: Any, cwd: Path | None) -> tuple[str, str]:
    """Mirror of hooks.dispatch._classify_target_path -> (rel_display, zone).

    Keep in sync with the canonical classifier (same primitives, same
    fail-closed semantics: traversal/invalid -> black, absolute-outside ->
    outside, NUL/empty -> black).
    """
    cleaned = str(raw).strip()
    if "\x00" in cleaned or not cleaned:
        return cleaned, "black"
    is_abs = Path(cleaned).is_absolute() or bool(re.match(r"^[A-Za-z]:[/\\]", cleaned))
    if is_abs:
        try:
            rel = normalize_relpath(cleaned, root)
            return rel, classify_path(rel, spec)
        except ValueError:
            return cleaned, "outside"
    if cwd is not None:
        try:
            candidate = (Path(cwd).resolve() / cleaned).resolve()
            rel = normalize_relpath(candidate, root)
            return rel, classify_path(rel, spec)
        except ValueError:
            return cleaned, "black"
    try:
        rel = normalize_relpath(cleaned, root)
        return rel, classify_path(rel, spec)
    except ValueError:
        return cleaned, "black"


def _route_for_write(rel: str, zone: str) -> tuple[str, str, bool, str]:
    """Write-action routing by normalized relpath + zone.

    Returns (operation, route, requires_confirmation, decision). Order
    matters: Green carve-out first, then content-class prefixes, then the
    zone fallbacks (red -> stop, black -> stop, yellow -> guarded, outside
    -> out of scope).
    """
    if zone == "green":
        return "intake", ROUTE_GREEN, False, DECISION_ALLOWED_DIRECT
    if rel.startswith("knowledge/"):
        return "knowledge_page", ROUTE_PLAN_KNOWLEDGE, True, DECISION_PLAN_REQUIRED
    if rel.startswith("workflows/"):
        return "process_text", ROUTE_PLAN_KNOWLEDGE, True, DECISION_PLAN_REQUIRED
    if rel.startswith("experience/"):
        return "experience_record", ROUTE_RECORD_EXP, True, DECISION_CONFIRM_REQUIRED
    if rel.startswith("tools/scripts/") or rel == "tools/catalog.md":
        return "promotion", ROUTE_PLAN_BUNDLE, True, DECISION_PLAN_REQUIRED
    if rel == "policies/access.md":
        return "access_rule", ROUTE_MANAGE_POLICY, True, DECISION_SEPARATE
    if rel.startswith("policies/"):
        return "policy_rule", ROUTE_POLICY_SEPARATE, True, DECISION_SEPARATE
    if rel.startswith(".attic/"):
        return "framework_code", ROUTE_UPDATE_ATTIC, True, DECISION_SEPARATE
    if rel.startswith("tasks/"):
        return "task_book", ROUTE_TASK_BOOKS, True, DECISION_CONFIRM_REQUIRED
    if rel == "trusted-attics.json" or rel.startswith("credentials/"):
        return "trust_credentials", ROUTE_TRUST, True, DECISION_SEPARATE
    if zone == "red":
        return "protected", ROUTE_PROTECTED, True, DECISION_STOP
    if zone == "black":
        return "blacklisted", ROUTE_UNROUTABLE, False, DECISION_STOP
    if zone == "outside":
        return "out_of_scope", ROUTE_OUTSIDE, False, DECISION_ALLOWED
    if zone == "yellow":
        return "guarded_content", ROUTE_GUARDED, True, DECISION_SEPARATE
    return "unknown_target", ROUTE_UNROUTABLE, False, DECISION_STOP


def decide_write_route(
    book_root: Path,
    *,
    action: str,
    paths: list[str],
    classified: dict[str, tuple[str, str]] | None = None,
    work_policy: str | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Advisory route decision for ``action`` over ``paths`` (HELP, never grant).

    ``classified`` optionally carries caller-computed ``(rel, zone)`` verdicts
    (the guards already classify with ``_classify_target_path``); without it
    the mirror classifier runs. ``work_policy`` overrides the effective
    policy resolution (guards pass the policy they evaluated).
    """
    root = Path(book_root).resolve()
    diagnostics: list[str] = []
    wp_spec = parse_work_policy(root / "policies" / "work.md")
    if work_policy is None:
        work_policy = resolve_work_policy(wp_spec)
    policy_active = work_policy == "deny"
    # A45-W2 (§3): mode-resolving consumer — the route output mode = the
    # EFFECTIVE Maintenance Mode; resolve_maintenance_mode fails closed to
    # manual on a malformed directive (a policy error is NEVER consent).
    # Mode resolution never grants: decisions stay route-shaped (W3 owns
    # automatic enforcement).
    mode = resolve_maintenance_mode(wp_spec)
    if wp_spec.mode_error is not None:
        diagnostics.append(
            f"maintenance mode directive is invalid — automatic authority blocked "
            f"(fails closed to manual): {wp_spec.mode_error}"
        )
    spec = parse_boundaries(root / "policies" / "boundaries.md")
    action_norm = str(action or "").strip().lower()

    targets: list[dict[str, Any]] = []
    if action_norm in READ_ACTIONS:
        per_path = ("read_only", ROUTE_READONLY, False, DECISION_ALLOWED)
    elif action_norm in DELETION_ACTIONS:
        per_path = ("deletion", ROUTE_DELETION, True, DECISION_SEPARATE)
    elif action_norm in WRITE_ACTIONS:
        per_path = None  # per-target routing below
    else:
        per_path = ("unknown_operation", ROUTE_UNKNOWN_OP, False, DECISION_DIAGNOSTICS_ONLY)
        diagnostics.append(
            f"operation '{action_norm or '(empty)'}' is outside the known vocabulary — "
            "the route is advisory; no automatic allowance is promised"
        )

    for raw in paths:
        rel, zone = (classified or {}).get(str(raw)) or _zone_of(raw, root, spec, cwd)
        if per_path is None:
            operation, route, conf, decision = _route_for_write(rel, zone)
        else:
            operation, route, conf, decision = per_path
        if zone == "outside" and operation != "out_of_scope":
            diagnostics.append(
                "a target is outside the attic workspace — attic policy does not govern it"
            )
        if not policy_active and operation not in ("blacklisted", "unknown_operation"):
            decision = DECISION_ALLOWED
        targets.append({
            "path": str(raw),
            "rel": rel,
            "zone": zone,
            "operation": operation,
            "route": route,
            "requires_confirmation": conf,
            "decision": decision,
        })

    if not policy_active and targets:
        diagnostics.append(
            "Write Policy inactive — the gate adds no verdict (legacy semantics; the "
            "boundaries layer still governs); the named route is advisory (helps choose)"
        )

    dominant = max(
        targets,
        key=lambda t: _DECISION_RANK.get(str(t["decision"]), 0),
    ) if targets else {
        "decision": DECISION_DIAGNOSTICS_ONLY,
        "route": ROUTE_UNKNOWN_OP,
        "requires_confirmation": False,
    }
    zone_agg = max(
        (str(t["zone"]) for t in targets),
        key=lambda z: _ZONE_RANK.get(z, 0),
        default="unknown",
    )
    decision = str(dominant["decision"])
    direct_write = decision == DECISION_ALLOWED_DIRECT or (
        not policy_active and decision == DECISION_ALLOWED
    )
    return {
        "schema": ROUTE_SCHEMA,
        "operation": action_norm,
        "zone": zone_agg,
        "mode": mode,
        "direct_write": bool(direct_write),
        "route": str(dominant["route"]),
        "requires_confirmation": bool(dominant["requires_confirmation"]),
        "decision": decision,
        "policy_active": policy_active,
        "targets": targets,
        "diagnostics": diagnostics,
    }


def write_refusal_reason(
    book_root: Path,
    *,
    paths: list[str],
    action: str = "write",
    classified: dict[str, tuple[str, str]] | None = None,
    work_policy: str = "deny",
    cwd: Path | None = None,
    detail: str | None = None,
) -> str:
    """Neutral refusal reason naming ONE applicable canonical procedure.

    Strict stdout-friendly: no command content, no secrets, no extra paths
    beyond the caller-supplied class-level ``detail``. Never advises
    ``--confirm-write`` / ``ATTIC_ALLOW_WRITE`` to a tool that has no such
    flag (audit §2 F1); keeps the stop discipline (case ii: report to the
    operator, no retry through another tool/model/session).
    """
    result = decide_write_route(
        book_root,
        action=action,
        paths=paths,
        classified=classified,
        work_policy=work_policy,
        cwd=cwd,
    )
    route = str(result.get("route") or ROUTE_UNROUTABLE)
    tail = (
        "Report this refusal to the operator; do not retry through another "
        "tool, model, or session."
    )
    if detail:
        return f"Write Policy: deny — {detail}; canonical procedure: {route}. {tail}"
    return f"Write Policy: deny — non-Green target refused. Canonical procedure: {route}. {tail}"