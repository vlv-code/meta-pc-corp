#!/usr/bin/env python3
"""Native Python bridge for the OpenCode (v2.5.1+) meta-pc-corp adapter (W4).

Shared policy/boundary/session logic stays in Python 3.10+ stdlib; the JS
plugin delegates only lifecycle events and translates decisions.

Guarantees:
- Native ``opencode`` harness identity end-to-end (never impersonates claude-code).
- Dynamic nearest-attic discovery from the event's actual ``cwd`` on every call
  (never caches absence of an attic).
- Explicit trust gate (user-profile trust registry): opening an untrusted folder
  with fake ``.attic/`` markers never executes code from it.
- Strict session + root isolation (no shared model/hint/decision state).
- Stricter-decision merge: never weakens a client ``deny`` to ``ask`` or ``allow``.
- Relative paths resolve against actual ``cwd``, never blindly against attic root.
- Redacted diagnostics: never echoes raw commands, resources, file contents,
  tokens, connection strings, raw stderr, or raw session IDs.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_FRAMEWORK_ROOT = Path(__file__).resolve().parents[2]
if str(_FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(_FRAMEWORK_ROOT))

from hooks.dispatch import (  # noqa: E402
    NO_BYPASS_REMINDER,
    OPERATOR_DIALOG_TOOLS,
    READ_TOOLS,
    SHELL_TOOLS,
    WRITE_TOOLS,
    _classify_target_path,
    _evaluate_paths,
    _evaluate_write_policy,
    _extract_model,
    _extract_patch_paths,
    _extract_shell_command,
    _extract_tool_input,
    _extract_tool_name,
    _extract_write_paths,
    _find_attic_workspace,
    _handle_pre_compact,
    _handle_session_start,
    _has_tool_error,
    _PATCH_FILE_RE,
    _PATCH_MOVE_RE,
    _resolve_write_policy,
    _write_policy_authorized,
    is_operator_dialog_tool,
)
from scripts._delivery import is_trusted_attic  # noqa: E402
from scripts._workpolicy import classify_bash_mutation  # noqa: E402
from scripts._write_routes import write_refusal_reason  # noqa: E402
from scripts.check_access import (  # noqa: E402
    check_shell_command,
    evaluate_session_access,
    parse_access_policy,
)
from scripts.check_boundaries import parse_boundaries  # noqa: E402

HARNESS_ID = "opencode"
SUPPORTED_EVENTS = (
    "session-context",
    "permission-evaluate",
    "pre-tool-use",
    "post-tool-use",
    "pre-compact",
)
_DECISION_RANK = {"allow": 0, "ask": 1, "force_ask": 2, "deny": 3}
_PERMISSION_WRITE_ACTIONS = frozenset(
    {
        *WRITE_TOOLS,
        "file_write",
        "file_edit",
        "delete",
        "remove",
        "move",
        "rename",
    }
)
_PERMISSION_NON_WRITE_PAYLOAD_ACTIONS = frozenset(
    {
        # A34 reconciliation: OpenCode payloads carry a `resources` key for
        # non-write actions too (plugin.js attaches it universally), and an
        # EMPTY resources list would otherwise fail-close an unknown action as
        # an unreadable write target. These names never mutate attic files, so
        # bare resources presence must not gate them. UNKNOWN names carrying
        # resources stay fail-closed (A33 audit posture, H9-verified); extend
        # this set + pin on field evidence, never by widening the write gate.
        "todowrite",
        "todoread",
    }
)

_PERMISSION_READ_ACTIONS = frozenset(
    {
        *READ_TOOLS,
        "list",
        "view",
        # A33: OpenCode presents `resources` on SKILL LOAD events too; a skill
        # load is a READ operation (the model-access and endpoint gates at
        # section 1 still apply). Without these names a skill load fell into
        # the write gate on bare `resources` presence and was denied.
        "skill",
        "load_skill",
        "skill_load",
        "use_skill",
        "invoke_skill",
        "read_skill",
    }
)
_CB_WINDOW_SECONDS = 300
_CB_THRESHOLD = 2


def _decision_to_v2_effect(decision: str) -> str:
    norm = str(decision or "deny").strip().lower()
    if norm == "deny":
        return "deny"
    if norm in ("ask", "force_ask"):
        return "ask"
    if norm == "allow":
        return "allow"
    return "deny"


def merge_decisions(client_decision: str | None, attic_decision: str) -> str:
    """Return the stricter of the client's decision and the attic's decision (W4 #5/#6)."""
    attic_norm = attic_decision if attic_decision in _DECISION_RANK else "deny"
    if not client_decision:
        return attic_norm
    c_norm = str(client_decision).strip().lower()
    if c_norm not in _DECISION_RANK:
        return attic_norm
    return c_norm if _DECISION_RANK[c_norm] >= _DECISION_RANK[attic_norm] else attic_norm


def _safe_id_hash(raw: str | None) -> str:
    if not raw or not str(raw).strip():
        return "anon"
    return hashlib.sha256(str(raw).strip().encode("utf-8")).hexdigest()[:12]


def _extract_endpoint(payload: dict[str, Any]) -> str | None:
    for key in ("endpoint", "baseURL", "base_url", "providerEndpoint"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    provider = payload.get("provider")
    if isinstance(provider, dict):
        for key in ("endpoint", "baseURL", "base_url", "url"):
            val = provider.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    raw_model = payload.get("model")
    if isinstance(raw_model, dict):
        model_data = raw_model.get("data") if isinstance(raw_model.get("data"), dict) else raw_model
        for key in ("endpoint", "baseURL", "base_url", "url"):
            val = model_data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        settings = model_data.get("settings")
        if isinstance(settings, dict):
            for key in ("baseURL", "base_url", "endpoint", "url"):
                val = settings.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    env_ep = os.environ.get("ATTIC_ENDPOINT", "").strip()
    return env_ep or None


def _read_hooks_mode(root: Path) -> str:
    attic_json = root / ".attic" / "attic.json"
    if not attic_json.is_file():
        return "optional"
    try:
        data = json.loads(attic_json.read_text(encoding="utf-8"))
        mode = str(data.get("hooks_mode", "optional")).strip().lower()
        if mode in ("optional", "required", "disabled"):
            return mode
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    return "optional"


def _session_cb_file(root: Path, session_id: str | None, tool_name: str) -> Path:
    root_h = _safe_id_hash(root.resolve().as_posix())
    sess_h = _safe_id_hash(session_id)
    tool_h = _safe_id_hash(tool_name.strip().lower() or "tool")
    return Path(tempfile.gettempdir()) / "meta-pc-corp-opencode-cb" / f"{sess_h}-{root_h}-{tool_h}.json"


def _record_session_failure(root: Path, session_id: str | None, tool_name: str) -> str | None:
    path = _session_cb_file(root, session_id, tool_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    cutoff = now - _CB_WINDOW_SECONDS
    timestamps: list[float] = []
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                timestamps = [float(x) for x in loaded if isinstance(x, (int, float)) and float(x) >= cutoff]
        except Exception:
            timestamps = []
    timestamps.append(now)
    timestamps = timestamps[-32:]
    try:
        path.write_text(json.dumps(timestamps), encoding="utf-8")
    except OSError:
        pass
    if len(timestamps) >= _CB_THRESHOLD:
        return (
            f"[Circuit Breaker] {len(timestamps)} repeated tool failures in this session. "
            "Pause retries and follow triage-attic via .attic/scripts/triage_incident.py."
        )
    return None


def _diagnostic(operation: str, component: str, category: str, outcome: str) -> dict[str, str]:
    """Redacted diagnostic envelope — never contains raw paths, commands, tokens, or session IDs."""
    return {
        "operation": operation,
        "component": component,
        "category": category,
        "outcome": outcome,
    }


def _check_trust(root: Path, *, trusted_local: bool) -> bool:
    if is_trusted_attic(root):
        return True
    if trusted_local:
        # Trusted-local is valid ONLY when this bridge file itself sits inside <root>/.attic/
        try:
            expected_attic = (root / ".attic").resolve()
            if _FRAMEWORK_ROOT.resolve() == expected_attic:
                return True
        except OSError:
            return False
    return False


def _is_initial_init_in_progress(root: Path) -> bool:
    """Deferred guard activation (W2/W4 P0): stay inactive while first-time init is still running."""
    state_file = root / ".attic" / "runtime" / "init-state.json"
    if not state_file.is_file():
        return False
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        return data.get("state_before") == "NONE" and data.get("stage") != "completed"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False


def _evaluate_read_paths(
    paths: list[str], root: Path, cwd: Path
) -> tuple[str, str, str]:
    """Evaluate read tool targets: reads inside permitted zones obey ADR #15."""
    spec = parse_boundaries(root / "policies" / "boundaries.md")
    if spec.policy_error:
        return "deny", "boundaries_policy_error", "policy_error"
    return "allow", "read-only tool exempted (ADR #15)", "read_exempt"


def evaluate_event(
    event: str,
    payload: dict[str, Any],
    *,
    cwd: Path | None = None,
    red_policy: str = "ask",
    trusted_local: bool = False,
) -> tuple[dict[str, Any], int]:
    """Evaluate one OpenCode event deterministically without leaking raw payload secrets."""
    raw_cwd = cwd
    if raw_cwd is None:
        for key in ("cwd", "workingDirectory", "workspaceRoot"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                raw_cwd = Path(val.strip())
                break
    effective_cwd = (raw_cwd or Path.cwd()).resolve()
    root = _find_attic_workspace(effective_cwd)
    if root is None:
        # Outside any attic: silent no-op, zero reads/writes, zero prompt injection (W4 #3)
        return {}, 0

    # Deferred guard activation during first-time initialization (P0 self-lockout fix)
    if _is_initial_init_in_progress(root):
        return (
            {
                "active": False,
                "harness": HARNESS_ID,
                "status": "INIT_IN_PROGRESS",
                "decision": "allow",
                "diagnostic": _diagnostic(event, "deferred_guard", "init_in_progress", "deferred"),
            },
            0,
        )

    if not _check_trust(root, trusted_local=trusted_local):
        return (
            {
                "active": False,
                "harness": HARNESS_ID,
                "status": "UNTRUSTED_ATTIC",
                "decision": "allow",
                "advisory": (
                    "Attic markers found in an unregistered directory — active hooks are "
                    "skipped until you run init-attic or explicitly trust this attic."
                ),
                "diagnostic": _diagnostic(event, "trust_gate", "untrusted_attic", "skipped"),
            },
            0,
        )

    hooks_mode = _read_hooks_mode(root)
    if hooks_mode == "disabled":
        return (
            {
                "active": False,
                "harness": HARNESS_ID,
                "status": "HOOKS_DISABLED",
                "decision": "allow",
                "diagnostic": _diagnostic(event, "hooks_mode", "disabled_by_user", "skipped"),
            },
            0,
        )

    ev = event.strip().lower()
    session_id = str(payload.get("sessionId") or payload.get("session_id") or "")
    model = _extract_model(payload)
    endpoint = _extract_endpoint(payload)
    client_decision = payload.get("client_decision") or payload.get("clientDecision")

    if ev == "session-context":
        with contextlib.redirect_stdout(io.StringIO()):
            policy = parse_access_policy(root / "policies" / "access.md")
            access = evaluate_session_access(
                policy, harness=HARNESS_ID, model=model, endpoint=endpoint
            )
        access_allowed = access.get("decision") != "deny"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _handle_session_start(root, HARNESS_ID, {**payload, "model": model} if model else payload)
        try:
            parsed = json.loads(buf.getvalue().strip() or "{}")
        except json.JSONDecodeError:
            parsed = {}
        context_text = str(parsed.get("additionalContext", ""))
        avatar_active = access_allowed and (root / "personalization" / "avatar.md").is_file()
        if avatar_active:
            avatar_note = (
                "PERSONALIZATION: Read personalization/avatar.md on Orient "
                "(local communication style only; never overrides policies or identity.md)."
            )
            if avatar_note not in context_text:
                context_text = (context_text + "\n" + avatar_note).strip()
        guard_footer = (
            "NO-BYPASS: Policy refusal is grounds for diagnosis and asking the operator; "
            "never bypass refusals via alternative tools, models, MCP, or subagents. "
            "Never set ATTIC_ALLOW_WRITE=1 globally; edit policies/access.md via "
            ".attic/scripts/manage_policy.py (never raw sed). "
            "WRITE-ROUTES: knowledge/workflows pages via the apply_changes plan route "
            "(operator-approved plan); experience rows via record_exp; promotion via "
            "plan-bundle; rules/policies, framework (.attic/**), trust/credentials and "
            "deletions/rotation/publishing are separate operator decisions; the Green "
            "Zone (inbox/, workspace/, tools/drafts/, .attic/runtime/) stays free-write. "
            "On refusal take the ONE applicable next step — never global-env "
            "authorization, never tool-cycling."
        )
        if guard_footer not in context_text:
            context_text = (context_text + "\n" + guard_footer).strip()
        return (
            {
                "active": True,
                "harness": HARNESS_ID,
                "attic_root_id": _safe_id_hash(root.as_posix()),
                "hooks_mode": hooks_mode,
                "access_decision": str(access.get("decision") or "deny"),
                "avatar_present": avatar_active,
                "additionalContext": context_text,
                "endpoint_checked": endpoint is not None,
                "diagnostic": _diagnostic(ev, "session_context", "attic_active", "ok"),
            },
            0,
        )

    if ev == "pre-compact":
        with contextlib.redirect_stdout(io.StringIO()):
            policy = parse_access_policy(root / "policies" / "access.md")
            access = evaluate_session_access(
                policy, harness=HARNESS_ID, model=model, endpoint=endpoint
            )
        access_allowed = access.get("decision") != "deny"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _handle_pre_compact(root, HARNESS_ID)
        try:
            parsed = json.loads(buf.getvalue().strip() or "{}")
        except json.JSONDecodeError:
            parsed = {}
        compact_ctx = str(parsed.get("additionalContext", ""))
        avatar_active = access_allowed and (root / "personalization" / "avatar.md").is_file()
        if avatar_active:
            compact_note = (
                "After compaction, re-read personalization/avatar.md and verify budget via "
                "pref_ledger.py list (keep current facts distinct from prior session records)."
            )
            compact_ctx = (compact_ctx + "\n" + compact_note).strip()
        return (
            {
                "active": True,
                "harness": HARNESS_ID,
                "access_decision": str(access.get("decision") or "deny"),
                "avatar_present": avatar_active,
                "additionalContext": compact_ctx,
                "endpoint_checked": endpoint is not None,
                "diagnostic": _diagnostic(ev, "pre_compact", "compaction", "ok"),
            },
            0,
        )

    if ev == "post-tool-use":
        if not _has_tool_error(payload):
            return {"active": True, "harness": HARNESS_ID, "diagnostic": _diagnostic(ev, "post_tool", "ok", "noop")}, 0
        tool_name = _extract_tool_name(payload) or "tool"
        hint = _record_session_failure(root, session_id, tool_name)
        out: dict[str, Any] = {
            "active": True,
            "harness": HARNESS_ID,
            "diagnostic": _diagnostic(ev, "circuit_breaker", "tool_error", "hint" if hint else "recorded"),
        }
        if hint:
            out["additionalContext"] = hint
        return out, 0

    if ev in ("pre-tool-use", "permission-evaluate"):
        is_perm = ev == "permission-evaluate"
        tool_name = (
            str(payload.get("action") or _extract_tool_name(payload) or "").strip().lower()
            if is_perm
            else _extract_tool_name(payload).lower()
        )
        tool_input = dict(_extract_tool_input(payload))
        top_resources = payload.get("resources")
        if isinstance(top_resources, list) and "resources" not in tool_input:
            tool_input["resources"] = top_resources

        def _finalize(
            attic_dec: str,
            *,
            category: str,
            reason: str,
            component: str,
            include_endpoint: bool = True,
        ) -> tuple[dict[str, Any], int]:
            final_dec = merge_decisions(client_decision, attic_dec)
            res_obj: dict[str, Any] = {
                "active": True,
                "harness": HARNESS_ID,
                "decision": final_dec,
                "effect": _decision_to_v2_effect(final_dec),
                "category": category,
                "reason": reason,
                "diagnostic": _diagnostic(ev, component, category, final_dec),
            }
            if include_endpoint:
                res_obj["endpoint_checked"] = endpoint is not None
            return res_obj, 0

        # 0. Operator dialog tools MUST stay available on any refusal (P0 self-lockout fix)
        if is_operator_dialog_tool(tool_name):
            return _finalize(
                "allow",
                category="operator_dialog",
                reason="Operator dialog tool stays available for diagnosis and operator confirmation.",
                component="dialog_passthrough",
            )

        # 1. Access gate (fresh read of policies/access.md — never stale!)
        with contextlib.redirect_stdout(io.StringIO()):
            policy = parse_access_policy(root / "policies" / "access.md")
            access = evaluate_session_access(
                policy, harness=HARNESS_ID, model=model, endpoint=endpoint
            )
        if access.get("decision") == "deny":
            return _finalize(
                "deny",
                category="access_policy",
                reason=(
                    "Session blocked by attic access policy (check harness, model, or endpoint allowlist). "
                    f"{NO_BYPASS_REMINDER} Update policies/access.md via .attic/scripts/manage_policy.py."
                ),
                component="access_gate",
            )

        # 2. Read-only tools (ADR #15)
        if tool_name in _PERMISSION_READ_ACTIONS:
            dec, reason, cat = _evaluate_read_paths([], root, effective_cwd)
            return _finalize(dec, category=cat, reason=reason, component="read_gate")

        # 3. Shell / Bash tools (redacted reasons — never echo raw commands!)
        if tool_name in SHELL_TOOLS:
            cmd = _extract_shell_command(tool_input)
            if not cmd and isinstance(tool_input.get("resources"), list):
                res_cmds = [str(x).strip() for x in tool_input["resources"] if isinstance(x, str) and x.strip()]
                cmd = " && ".join(res_cmds)
            with contextlib.redirect_stdout(io.StringIO()):
                sh_res = check_shell_command(policy, cmd)
            if sh_res.get("decision") == "deny":
                return _finalize(
                    "deny",
                    category="shell_guard",
                    reason=f"Shell command denied by attic access/security guard. {NO_BYPASS_REMINDER}",
                    component="shell_gate",
                )

            if "*** begin patch" in cmd.lower() or _PATCH_FILE_RE.search(cmd) or _PATCH_MOVE_RE.search(cmd):
                patch_paths = _extract_patch_paths(cmd)
                if not patch_paths:
                    return _finalize(
                        "deny",
                        category="unreadable_patch",
                        reason="Inline patch targets could not be verified (fail-closed).",
                        component="patch_gate",
                        include_endpoint=False,
                    )
                with contextlib.redirect_stdout(io.StringIO()):
                    wp_dec, _ = _evaluate_write_policy(patch_paths, root, cwd=effective_cwd)
                    if wp_dec:
                        dec, cat = wp_dec, "write_policy"
                        # A44-W1 (F1a): neutral reason naming the canonical
                        # procedure for the patch targets — never flag/env
                        # advice for a tool that has no such flag (audit §2 F1).
                        reason = write_refusal_reason(
                            root,
                            paths=list(patch_paths),
                            action="write",
                            work_policy="deny",
                            cwd=effective_cwd,
                            detail="inline patch targets refused",
                        )
                    else:
                        dec, _ = _evaluate_paths(patch_paths, root, red_policy, cwd=effective_cwd)
                        cat = "boundaries"
                        reason = "Inline patch evaluated against attic zone boundaries."
                return _finalize(dec, category=cat, reason=reason, component="patch_gate", include_endpoint=False)

            if _resolve_write_policy(root) == "deny" and not _write_policy_authorized():
                is_mutation, targets = classify_bash_mutation(cmd)
                if is_mutation:
                    wp_spec = parse_boundaries(root / "policies" / "boundaries.md")
                    if not targets:
                        return _finalize(
                            "deny",
                            category="write_policy",
                            reason=(
                                "Write Policy: deny — shell mutation blocked; target "
                                "unverifiable (fail-closed). Stop and report to the "
                                "operator; do not retry through another tool."
                            ),
                            component="write_policy_gate",
                            include_endpoint=False,
                        )
                    classified_all = {
                        t: _classify_target_path(t, root, wp_spec, cwd=effective_cwd)
                        for t in targets
                    }
                    non_green = [
                        t for t, (_rel, zone) in classified_all.items()
                        if zone in ("yellow", "red", "black")
                    ]
                    if non_green:
                        return _finalize(
                            "deny",
                            category="write_policy",
                            # A44-W1 (F1): the refusal names the canonical
                            # procedure per target class; the stop discipline
                            # (case ii: report, no retry) rides the builder tail.
                            reason=write_refusal_reason(
                                root,
                                paths=list(non_green),
                                classified={t: classified_all[t] for t in non_green},
                                action="write",
                                work_policy="deny",
                                cwd=effective_cwd,
                                detail="non-Green shell mutation blocked",
                            ),
                            component="write_policy_gate",
                            include_endpoint=False,
                        )

            return _finalize(
                "allow",
                category="shell_allowed",
                reason="Shell command allowed by attic policy.",
                component="shell_gate",
            )

        # 4. File Write / Edit / Patch tools (supports multi-resource payloads + cwd resolution).
        # A33: mutation intent = write-set membership or a patch payload; classified
        # non-mutating tools (read/skill/dialog/shell) return BEFORE this section,
        # so bare `resources` presence no longer implies mutation for them. An
        # UNCLASSIFIED tool carrying resources still lands here fail-closed (audit
        # posture: classify explicitly in the vocabularies above; do not widen).
        if (
            tool_name in _PERMISSION_WRITE_ACTIONS
            or "patch" in tool_input
            or "patchText" in tool_input
            or (
                "resources" in tool_input
                and tool_name not in _PERMISSION_NON_WRITE_PAYLOAD_ACTIONS
            )
        ):
            paths = _extract_write_paths(payload, tool_name, tool_input)
            patch_text = tool_input.get("patchText")
            if isinstance(patch_text, str) and patch_text:
                for p_item in _extract_patch_paths(patch_text):
                    if p_item not in paths:
                        paths.append(p_item)
            resources = tool_input.get("resources")
            if isinstance(resources, list):
                for item in resources:
                    if isinstance(item, str) and item.strip() and item.strip() not in paths:
                        paths.append(item.strip())
                    elif isinstance(item, dict):
                        for k in ("file_path", "path", "filePath", "uri"):
                            v = item.get(k)
                            if isinstance(v, str) and v.strip() and v.strip() not in paths:
                                paths.append(v.strip())
            # Also support camelCase filePath used by OpenCode tools
            for k in ("filePath", "targetPath", "destination"):
                v = tool_input.get(k)
                if isinstance(v, str) and v.strip() and v.strip() not in paths:
                    paths.append(v.strip())

            if not paths:
                return _finalize(
                    "deny",
                    category="unreadable_target",
                    reason="Write tool target path could not be verified (fail-closed).",
                    component="write_gate",
                    include_endpoint=False,
                )

            with contextlib.redirect_stdout(io.StringIO()):
                wp_dec, _ = _evaluate_write_policy(paths, root, cwd=effective_cwd)
                if wp_dec:
                    dec, cat = wp_dec, "write_policy"
                    # A44-W1 (F1b): neutral class-level reason (the bridge
                    # never echoes target paths) naming the canonical
                    # procedure for the target at hand (audit §2 F1).
                    reason = write_refusal_reason(
                        root,
                        paths=list(paths),
                        action="write",
                        work_policy="deny",
                        cwd=effective_cwd,
                    )
                else:
                    dec, _ = _evaluate_paths(paths, root, red_policy, cwd=effective_cwd)
                    cat = "boundaries_protected" if dec != "allow" else "boundaries_allowed"
                    reason = (
                        "Target path protected by attic zone boundaries."
                        if dec != "allow"
                        else "Target path permitted by attic zone boundaries."
                    )
            return _finalize(dec, category=cat, reason=reason, component="write_gate")

        return _finalize(
            "allow",
            category="tool_allowed",
            reason="Tool allowed by attic policy.",
            component="tool_gate",
        )

    return {}, 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        prog="opencode_bridge",
        description="Native OpenCode adapter bridge for meta-pc-corp.",
    )
    parser.add_argument("--event", required=True, choices=SUPPORTED_EVENTS)
    parser.add_argument("--cwd", default=None, help="Session working directory")
    parser.add_argument("--red-policy", default="ask", choices=("ask", "force_ask", "deny"))
    parser.add_argument(
        "--trusted-local",
        action="store_true",
        help="Allow execution when running from inside the attic's own .attic/adapters/ directory",
    )
    args = parser.parse_args(argv)

    try:
        raw = sys.stdin.read()
        if raw.strip():
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("stdin payload must be a JSON object")
        else:
            parsed = {}
    except Exception:
        if args.event in ("pre-tool-use", "permission-evaluate"):
            out = {
                "active": True,
                "harness": HARNESS_ID,
                "decision": "deny",
                "effect": "deny",
                "category": "malformed_payload",
                "reason": "Malformed hook payload (fail-closed).",
                "diagnostic": _diagnostic(args.event, "bridge", "malformed_payload", "deny"),
            }
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            return 0
        sys.stdout.write("{}\n")
        return 0

    try:
        out, rc = evaluate_event(
            args.event,
            parsed,
            cwd=Path(args.cwd) if args.cwd else None,
            red_policy=args.red_policy,
            trusted_local=bool(args.trusted_local),
        )
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        return rc
    except Exception:
        # Redacted fail-closed error (never echo raw exception strings that might hold secrets)
        if args.event in ("pre-tool-use", "permission-evaluate"):
            out = {
                "active": True,
                "harness": HARNESS_ID,
                "decision": "deny",
                "effect": "deny",
                "category": "bridge_error",
                "reason": "Internal adapter error (fail-closed; details redacted).",
                "diagnostic": _diagnostic(args.event, "bridge", "bridge_error", "deny"),
            }
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            return 0
        sys.stdout.write("{}\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
