#!/usr/bin/env python3
"""Thin cross-harness hook dispatcher for meta-pc-corp.

Supported harnesses: claude-code, zcode, antigravity, codex, gemini, cursor, copilot.
Supported events: session-start, pre-tool-use, post-tool-use, post-tool-use-failure,
pre-invocation, pre-compact.

Decision classes (v1.2 §B / s2): access-policy gate, boundaries red-zone
protection, and the Write-Policy mutation class — Edit/Write-shaped calls
targeting non-Green-Zone paths, and mutation-shaped Bash commands, are
denied in a `Write Policy: deny` workspace unless the exact-value
`ATTIC_ALLOW_WRITE=1` env authorization is active (the Red-Zone override
does NOT satisfy the Write Policy — it demands its own authorization).
Green Zone (inbox/, workspace/, tools/drafts/, .attic/runtime/) stays
free-write; the gate engages only when `policies/work.md` exists; outside
attics the dispatcher remains a silent no-op. This layer is best-effort
(cooperative agents); the CLI mutator gates are the enforceable core.

Zero external dependencies: Python 3.10+ standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
if str(_FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(_FRAMEWORK_ROOT))

from scripts._common import normalize_relpath  # noqa: E402
from scripts.check_access import (  # noqa: E402
    check_shell_command,
    evaluate_session_access,
    parse_access_policy,
)
from scripts.check_boundaries import (  # noqa: E402
    classify_path,
    parse_boundaries,
    resolve_red_policy,
)
from scripts._workpolicy import (  # noqa: E402
    WORK_WRITE_ENV,
    classify_bash_mutation,
    parse_work_policy,
    resolve_work_policy,
)
from scripts._write_routes import write_refusal_reason  # noqa: E402
from scripts.compact_memory import compact_experience  # noqa: E402
from scripts.inspect_attic import inspect_workspace  # noqa: E402
from scripts.triage_incident import check_tasks  # noqa: E402

SUPPORTED_HARNESSES = (
    "claude-code",
    "zcode",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
    "opencode",
)

SUPPORTED_EVENTS = (
    "session-start",
    "pre-tool-use",
    "post-tool-use",
    "post-tool-use-failure",
    "pre-invocation",
    "pre-compact",
)

READ_TOOLS = frozenset(
    {
        "read",
        "read_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "grep",
        "grep_search",
        "glob",
        "list_dir",
        "list_directory",
        "find_by_name",
        "ls",
        "ripgrep",
        "search",
        "search_files",
        "skill",
        "load_skill",
        "read_skill",
        "use_skill",
        "todoread",
    }
)

SHELL_TOOLS = frozenset(
    {
        "bash",
        "run_command",
        "shell",
        "terminal",
        "execute_command",
        "powershell",
        "run_shell_command",
        "shell_command",
        "exec_command",
    }
)

WRITE_TOOLS = frozenset(
    {
        "edit",
        "write",
        "patch",
        "multiedit",
        "edit_file",
        "write_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "apply_patch",
        "notebookedit",
        "replace",
        "replace_string",
        "strreplace",
        "create_file",
    }
)

# Operator dialog tools that ONLY communicate with the human operator and NEVER
# mutate files, execute commands, or invoke external tools/subagents. Keeping
# them available on policy/model refusal prevents self-lockout where the agent
# cannot even ask the operator for diagnosis or authorization (field P0 fix).
OPERATOR_DIALOG_TOOLS = frozenset(
    {
        "question",
        "ask_question",
        "ask_user",
        "askuserquestion",
        "request_user_input",
        "prompt_user",
        "notify_user",
    }
)

NO_BYPASS_REMINDER = (
    "Report this refusal to the operator (dialog tools remain available); "
    "do NOT search for alternative tools, models, MCP servers, or subagents to bypass it."
)


def is_operator_dialog_tool(tool_name: str | None) -> bool:
    """True strictly for built-in human-operator dialog tools (exact match, never MCP/shell/write)."""
    if not isinstance(tool_name, str):
        return False
    norm = tool_name.strip().lower()
    return bool(norm) and norm in OPERATOR_DIALOG_TOOLS

_PATCH_FILE_RE = re.compile(
    r"^\*\*\*\s*(?:Update|Add|Delete)\s+File:\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_PATCH_MOVE_RE = re.compile(r"^\*\*\*\s*Move\s+to:\s*(.+)$", re.IGNORECASE | re.MULTILINE)

_CB_WINDOW_SECONDS = 300
_CB_FAILURE_THRESHOLD = 2
_MAX_DIGEST_CHARS = 4000


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _find_attic_workspace(start: Path) -> Path | None:
    """Locate an initialized attic workspace root with both attic.json and boundaries.md."""
    try:
        cur = Path(start).resolve()
    except OSError:
        return None
    if cur.is_file():
        cur = cur.parent
    for candidate in (cur, *cur.parents):
        if (
            (candidate / ".attic" / "attic.json").is_file()
            and (candidate / "policies" / "boundaries.md").is_file()
        ):
            return candidate
    return None


def _read_stdin_payload() -> tuple[dict[str, Any], bool]:
    """Read JSON object from stdin; return (payload, malformed_flag)."""
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}, True
    if not raw or not raw.strip():
        return {}, False
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}, True
    if not isinstance(parsed, dict):
        return {}, True
    return parsed, False


def _resolve_cwd(cli_cwd: str | None, payload: dict[str, Any]) -> Path:
    if cli_cwd:
        return Path(cli_cwd)
    for key in ("cwd", "workspaceRoot", "workingDirectory"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
    return Path.cwd()


def _format_model_value(raw: Any) -> str | None:
    """Normalize a string or structured model object (e.g. OpenCode V2 {providerID, id|modelID})."""
    if isinstance(raw, str):
        val = raw.strip()
        return val or None
    if not isinstance(raw, dict):
        return None
    # Unwrap OpenCode V2 ctx.model.default() envelope: { location, data: { providerID, id, ... } }
    nested_data = raw.get("data")
    if isinstance(nested_data, dict):
        unwrapped = _format_model_value(nested_data)
        if unwrapped:
            return unwrapped

    provider_str = ""
    for pk in ("providerID", "providerId", "provider_id", "provider"):
        pv = raw.get(pk)
        if isinstance(pv, str) and pv.strip():
            provider_str = pv.strip()
            break
        if isinstance(pv, dict):
            for spk in ("id", "providerID", "name"):
                spv = pv.get(spk)
                if isinstance(spv, str) and spv.strip():
                    provider_str = spv.strip()
                    break
            if provider_str:
                break

    model_str = ""
    for mk in ("modelID", "modelId", "model_id", "id", "name", "model"):
        mv = raw.get(mk)
        if isinstance(mv, str) and mv.strip():
            model_str = mv.strip()
            break
        if isinstance(mv, dict) and mk == "model":
            nested = _format_model_value(mv)
            if nested:
                model_str = nested
                break

    if not model_str:
        return None
    if provider_str and not model_str.startswith(f"{provider_str}/"):
        return f"{provider_str}/{model_str}"
    return model_str


def _extract_model(payload: dict[str, Any]) -> str | None:
    if not isinstance(payload, dict):
        env_model = os.environ.get("ATTIC_MODEL", "").strip()
        return env_model or None

    direct = _format_model_value(payload.get("model"))
    if direct:
        return direct

    top_provider = ""
    for pk in ("providerID", "providerId", "provider_id"):
        pv = payload.get(pk)
        if isinstance(pv, str) and pv.strip():
            top_provider = pv.strip()
            break

    for key in ("modelID", "modelId", "model_id", "model_name", "modelName"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            m = val.strip()
            if top_provider and not m.startswith(f"{top_provider}/"):
                return f"{top_provider}/{m}"
            return m

    for container_key in ("session", "message", "request", "context", "meta"):
        container = payload.get(container_key)
        if isinstance(container, dict):
            nested = _format_model_value(container.get("model"))
            if nested:
                return nested
            if any(k in container for k in ("modelID", "modelId", "model_id", "providerID", "providerId")):
                nested_obj = _format_model_value(container)
                if nested_obj:
                    return nested_obj

    env_model = os.environ.get("ATTIC_MODEL", "").strip()
    return env_model or None


def _extract_endpoint(payload: dict[str, Any]) -> str | None:
    if isinstance(payload, dict):
        for key in ("endpoint", "baseURL", "base_url", "providerEndpoint"):
            val = payload.get(key)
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


def _extract_tool_name(payload: dict[str, Any]) -> str:
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict) and tool_call.get("name"):
        return str(tool_call["name"]).strip()
    for key in ("tool_name", "toolName", "tool"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_tool_input(payload: dict[str, Any]) -> dict[str, Any]:
    tool_call = payload.get("toolCall")
    raw_input: Any = None
    if isinstance(tool_call, dict) and tool_call.get("args") is not None:
        raw_input = tool_call["args"]
    else:
        for key in ("tool_input", "toolInput", "toolArgs", "args", "input"):
            if key in payload and payload[key] is not None:
                raw_input = payload[key]
                break

    if raw_input is None:
        return {}
    if isinstance(raw_input, str):
        try:
            parsed = json.loads(raw_input)
            return parsed if isinstance(parsed, dict) else {"input": raw_input}
        except Exception:
            return {"input": raw_input}
    return raw_input if isinstance(raw_input, dict) else {}


def _extract_patch_paths(text: str) -> list[str]:
    paths: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        m_file = _PATCH_FILE_RE.match(stripped)
        if m_file:
            candidate = m_file.group(1).strip()
            if candidate and candidate not in paths:
                paths.append(candidate)
            continue
        m_move = _PATCH_MOVE_RE.match(stripped)
        if m_move:
            candidate = m_move.group(1).strip()
            if candidate and candidate not in paths:
                paths.append(candidate)
    return paths


def _extract_write_paths(
    payload: dict[str, Any],
    tool_name: str,
    tool_input: dict[str, Any],
) -> list[str]:
    extracted: list[str] = []

    def _add(val: str) -> None:
        clean = val.strip()
        if clean and clean not in extracted:
            extracted.append(clean)

    # 1. Patch payloads (Codex apply_patch or generic patch/input/command text)
    patch_sources: list[str] = []
    for key in ("patch", "input", "command", "diff"):
        val = tool_input.get(key)
        if isinstance(val, str) and val:
            patch_sources.append(val)
    if tool_name == "apply_patch" and isinstance(payload.get("input"), str):
        patch_sources.append(payload["input"])
    for src in patch_sources:
        for p in _extract_patch_paths(src):
            _add(p)

    # 2. Single path keys
    for key in (
        "file_path",
        "path",
        "Path",
        "TargetFile",
        "target_file",
        "AbsolutePath",
        "file",
        "notebook_path",
    ):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            _add(val)

    # 3. List path keys (e.g., paths, files, edits)
    for list_key in ("paths", "files"):
        raw_list = tool_input.get(list_key)
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, str) and item.strip():
                    _add(item)
                elif isinstance(item, dict):
                    for k in ("file_path", "path", "Path", "TargetFile"):
                        v = item.get(k)
                        if isinstance(v, str) and v.strip():
                            _add(v)

    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                for k in ("file_path", "path", "TargetFile"):
                    v = item.get(k)
                    if isinstance(v, str) and v.strip():
                        _add(v)

    return extracted


def _extract_shell_command(tool_input: dict[str, Any]) -> str:
    for key in ("command", "CommandLine", "cmd", "script", "input"):
        val = tool_input.get(key)
        if isinstance(val, str):
            return val
    return ""


def _classify_target_path(
    raw_path: str, root: Path, spec: Any, *, cwd: Path | None = None
) -> tuple[str, str]:
    """Return (display_path, zone) where zone is green|yellow|red|black|outside.

    When ``cwd`` is supplied, relative paths resolve against the actual session
    working directory first before normalizing against ``root`` (W4 #6).
    """
    if "\x00" in raw_path or not raw_path.strip():
        return raw_path, "black"

    cleaned = raw_path.strip()
    is_abs = Path(cleaned).is_absolute() or bool(re.match(r"^[A-Za-z]:[/\\]", cleaned))
    if is_abs:
        try:
            rel = normalize_relpath(cleaned, root)
            return rel, classify_path(rel, spec)
        except ValueError:
            # Absolute path outside attic workspace (e.g. OS temp files) is outside attic scope.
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
        # Relative traversal (e.g. ../outside) is treated as black (Red-Zone protected).
        return cleaned, "black"


def _evaluate_paths(
    paths: list[str],
    root: Path,
    red_policy: str,
    *,
    cwd: Path | None = None,
) -> tuple[str, str]:
    """Evaluate one or more target paths against boundaries.md."""
    spec = parse_boundaries(root / "policies" / "boundaries.md")
    if spec.policy_error:
        return "deny", f"boundaries policy error: {spec.policy_error}"
    protected: list[tuple[str, str]] = []
    for raw_p in paths:
        rel_disp, zone = _classify_target_path(raw_p, root, spec, cwd=cwd)
        if zone in ("red", "black"):
            protected.append((rel_disp, zone))

    if not protected:
        return "allow", "target path(s) in permitted zone"

    detail = ", ".join(f"{p} ({z})" for p, z in protected)
    if os.environ.get("ATTIC_ALLOW_RED_ZONE") == "1":
        return "allow", f"ATTIC_ALLOW_RED_ZONE=1 override active for {detail}"

    effective = resolve_red_policy(spec, cli_policy=red_policy)
    return effective, f"Red-Zone boundary protection ({effective}) for: {detail}"


def _resolve_write_policy(root: Path) -> str | None:
    """Effective Write Policy of the workspace; None = gate inactive."""
    return resolve_work_policy(parse_work_policy(root / "policies" / "work.md"))


def _write_policy_authorized() -> bool:
    """Exact-value env authorization (Step 17 pattern — never implicit)."""
    return os.environ.get(WORK_WRITE_ENV) == "1"


def _evaluate_write_policy(
    paths: list[str],
    root: Path,
    *,
    cwd: Path | None = None,
) -> tuple[str | None, str]:
    """Stacked verdict for NON-Green-Zone targets under `Write Policy: deny`.

    Returns ``(None, "")`` when the gate is inactive, the session is
    write-authorized, or every target is Green/outside (carve-out —
    zero-ceremony raw intake survives). Under deny the Write Policy demands
    its OWN authorization: ``ATTIC_ALLOW_RED_ZONE=1`` does NOT satisfy it
    (spec §2.4). Fail-closed: a malformed boundaries file classifies every
    path black (blocked), mirroring ``_evaluate_paths``.
    """
    if _resolve_write_policy(root) != "deny":
        return None, ""
    if _write_policy_authorized():
        return None, ""
    spec = parse_boundaries(root / "policies" / "boundaries.md")
    blocked: list[str] = []
    classified: dict[str, tuple[str, str]] = {}
    for raw_p in paths:
        rel_disp, zone = _classify_target_path(raw_p, root, spec, cwd=cwd)
        if zone in ("yellow", "red", "black"):
            blocked.append(f"{rel_disp} ({zone})")
            classified[str(raw_p)] = (rel_disp, zone)
    if not blocked:
        return None, ""
    detail = ", ".join(blocked)
    # A44-W1 (F1, audit §2/§4): the refusal NAMES the canonical procedure
    # for the target at hand — it never advises --confirm-write / env to a
    # flag-less tool and never promises tool-cycling after a denial.
    return (
        "deny",
        write_refusal_reason(
            root,
            paths=list(classified),
            classified=classified,
            action="write",
            work_policy="deny",
            cwd=cwd,
            detail=f"mutation blocked for {detail}",
        ),
    )


def _map_pre_tool_output(
    harness: str,
    raw_decision: str,
    reason: str,
) -> tuple[dict[str, Any], int]:
    """Map internal decision (allow|ask|force_ask|deny) to harness schema & exit code."""
    h = harness.lower()

    if h == "antigravity":
        dec = raw_decision if raw_decision in ("allow", "ask", "force_ask", "deny") else "deny"
        if dec == "allow":
            return {"decision": "allow"}, 0
        return {"decision": dec, "reason": reason}, 0

    if h in ("claude-code", "zcode"):
        dec = "ask" if raw_decision == "force_ask" else raw_decision
        if dec not in ("allow", "ask", "deny"):
            dec = "deny"
        out: dict[str, Any] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": dec,
        }
        if reason:
            out["permissionDecisionReason"] = reason
        # v1.4 A14 Phase-2 (C6, audit L48): the structured permissionDecision
        # contract requires exit 0 — the documented Claude/ZCode behaviour is
        # that exit 2 takes the block reason from STDERR and IGNORES stdout
        # JSON, so the pre-fix deny (rc=2 + empty stderr + JSON) delivered
        # the block reason to nobody. The JSON IS the contract: rc=0 for
        # every decision, the reason rides permissionDecisionReason. The
        # codex/cursor/copilot branches keep their audited exit codes (H24
        # territory — C6 does not touch them).
        return {"hookSpecificOutput": out}, 0

    if h in ("gemini", "opencode"):
        dec = "ask" if raw_decision == "force_ask" else raw_decision
        if dec not in ("allow", "ask", "deny"):
            dec = "deny"
        if dec == "allow":
            return {"decision": "allow"}, 0
        return {"decision": dec, "reason": reason}, 0

    if h == "copilot":
        dec = "ask" if raw_decision == "force_ask" else raw_decision
        if dec not in ("allow", "ask", "deny"):
            dec = "deny"
        out = {"permissionDecision": dec}
        if reason:
            out["permissionDecisionReason"] = reason
        return out, (2 if dec == "deny" else 0)

    if h == "codex":
        if raw_decision == "allow":
            return {"decision": "allow"}, 0
        return {"decision": "block", "reason": reason}, 2

    # cursor
    if raw_decision == "allow":
        return {"decision": "allow"}, 0
    return {"decision": "deny", "reason": reason}, 2


def _format_context_output(
    harness: str,
    event: str,
    context: str,
    short_status: str = "",
) -> dict[str, Any]:
    if not context:
        return {}
    h = harness.lower()
    ev = event.lower()

    if h == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": context}}]}

    if h in ("claude-code", "zcode"):
        event_names = {
            "session-start": "SessionStart",
            "post-tool-use-failure": "PostToolUseFailure",
            "post-tool-use": "PostToolUse",
            "pre-compact": "PreCompact",
            "pre-invocation": "PreInvocation",
        }
        return {
            "hookSpecificOutput": {
                "hookEventName": event_names.get(ev, "SessionStart"),
                "additionalContext": context,
            }
        }

    if h == "codex":
        if ev == "session-start":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": context,
                }
            }
        event_names = {
            "post-tool-use-failure": "PostToolUseFailure",
            "pre-compact": "PreCompact",
        }
        return {
            "hookSpecificOutput": {
                "hookEventName": event_names.get(ev, "PostToolUseFailure"),
                "additionalContext": context,
            }
        }

    if h == "gemini":
        res: dict[str, Any] = {"hookSpecificOutput": {"additionalContext": context}}
        if ev == "session-start" and short_status:
            res["systemMessage"] = short_status
        return res

    # cursor, copilot
    return {"additionalContext": context}


def _emit_json(payload: dict[str, Any], rc: int = 0) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return rc


def _handle_session_start(root: Path, harness: str, payload: dict[str, Any]) -> int:
    model = _extract_model(payload)
    with contextlib.redirect_stdout(io.StringIO()):
        policy = parse_access_policy(root / "policies" / "access.md")
        access = evaluate_session_access(policy, harness=harness, model=model)
        report = inspect_workspace(root, harness=harness)
        tasks = check_tasks(root)
        compact = compact_experience(root, dry_run=True)

    state = str(report.get("state", "UNKNOWN"))
    metrics = report.get("metrics") if isinstance(report.get("metrics"), dict) else {}
    inbox_count = int(metrics.get("inbox_count", 0))
    draft_count = int(metrics.get("draft_count", 0))
    stale_recipes = list(metrics.get("stale_recipes", []))
    open_probes = int(tasks.get("open_probes", metrics.get("open_probes", 0)))

    access_dec = str(access.get("decision", "allow"))
    access_reason = str(access.get("reason", ""))

    lines: list[str] = [
        f"Attic: state={state} | harness={harness} | inbox={inbox_count} | "
        f"drafts={draft_count} | stale={len(stale_recipes)} | open_probes={open_probes}"
    ]
    if access_dec in ("warn", "deny"):
        lines.append(f"[ACCESS {access_dec.upper()}] {access_reason}")

    # v1.2 §B (s2): the advisory digest surfaces the Write-Policy state
    # (mandatory grounding preload feed, spec §2.4/§5.3).
    write_policy_state = _resolve_write_policy(root)
    if write_policy_state == "deny":
        lines.append(
            "[WRITE-POLICY deny] Read-only by default: mutations need explicit "
            "per-call authorization (--confirm-write on mutator CLIs; never set "
            "ATTIC_ALLOW_WRITE=1 globally in client/server env). Green Zone "
            "(inbox/, workspace/, tools/drafts/, .attic/runtime/) stays free-write."
        )
        if _write_policy_authorized():
            lines.append(
                "[WRITE-POLICY WARN] ATTIC_ALLOW_WRITE=1 is active in process env — "
                "do NOT keep it set globally; prefer per-call --confirm-write."
            )
    lines.append(
        "[NO-BYPASS] Policy refusal requires diagnosis and asking the operator; "
        "never bypass refusals via other tools, models, MCP, or subagents."
    )

    if stale_recipes:
        shown = ", ".join(str(p) for p in stale_recipes[:10])
        suffix = f" (+{len(stale_recipes) - 10} more)" if len(stale_recipes) > 10 else ""
        lines.append(f"Stale source-recipes: {shown}{suffix}")

    if compact.get("needs_compaction"):
        files_map = compact.get("files") if isinstance(compact.get("files"), dict) else {}
        need_files = [
            f for f, info in files_map.items()
            if isinstance(info, dict) and int(info.get("rotate_count", 0)) > 0
        ]
        target_str = ", ".join(need_files) if need_files else "experience/*.md"
        lines.append(
            f"Memory compaction advisory: {target_str} exceeded threshold; "
            "run scripts/compact_memory.py --apply."
        )

    lines.append("Read .attic/index.md before exploring the workspace.")
    digest = "\n".join(lines)
    if len(digest) > _MAX_DIGEST_CHARS:
        digest = digest[: _MAX_DIGEST_CHARS - 3] + "..."

    short_status = (
        f"Attic {state}: inbox={inbox_count}, drafts={draft_count}, "
        f"stale={len(stale_recipes)}, open_probes={open_probes}"
    )
    if access_dec in ("warn", "deny"):
        short_status += f" [access={access_dec}]"
    if write_policy_state == "deny":
        short_status += " [write=deny]"

    out = _format_context_output(harness, "session-start", digest, short_status=short_status)
    return _emit_json(out, rc=0)


def _handle_pre_tool_use(
    root: Path,
    harness: str,
    payload: dict[str, Any],
    red_policy: str,
    malformed_stdin: bool,
    *,
    cwd: Path | None = None,
) -> int:
    if malformed_stdin:
        out, rc = _map_pre_tool_output(harness, "deny", "malformed pre-tool-use JSON payload")
        return _emit_json(out, rc=rc)

    tool_name_raw = _extract_tool_name(payload)
    tool_name = tool_name_raw.lower()
    tool_input = _extract_tool_input(payload)

    # 0. Operator dialog tools NEVER lock out communication with the user (P0 fix).
    if is_operator_dialog_tool(tool_name):
        out, rc = _map_pre_tool_output(
            harness,
            "allow",
            "operator dialog tool stays available for diagnosis and authorization",
        )
        return _emit_json(out, rc=rc)

    # 1. Access gate (enforced on all harnesses, crucial for Gemini BeforeTool / OpenCode)
    model = _extract_model(payload)
    endpoint = _extract_endpoint(payload)
    with contextlib.redirect_stdout(io.StringIO()):
        policy = parse_access_policy(root / "policies" / "access.md")
        access = evaluate_session_access(policy, harness=harness, model=model, endpoint=endpoint)
    if access.get("decision") == "deny":
        base_reason = str(access.get("reason", "access denied"))
        out, rc = _map_pre_tool_output(
            harness,
            "deny",
            f"{base_reason}. {NO_BYPASS_REMINDER}",
        )
        return _emit_json(out, rc=rc)

    # 2. Read-only exemption (ADR #15)
    if tool_name in READ_TOOLS:
        out, rc = _map_pre_tool_output(harness, "allow", "read-only tool exempted (ADR #15)")
        return _emit_json(out, rc=rc)

    # 3. Shell / Bash tools
    if tool_name in SHELL_TOOLS:
        cmd = _extract_shell_command(tool_input)
        with contextlib.redirect_stdout(io.StringIO()):
            sh_res = check_shell_command(policy, cmd)
        if sh_res.get("decision") == "deny":
            # Shell git push / --no-verify / secret guards are NOT bypassed by ATTIC_ALLOW_RED_ZONE=1
            out, rc = _map_pre_tool_output(harness, "deny", str(sh_res.get("reason", "shell command denied")))
            return _emit_json(out, rc=rc)

        # Also inspect inline apply_patch heredocs inside shell commands
        if "*** begin patch" in cmd.lower() or _PATCH_FILE_RE.search(cmd) or _PATCH_MOVE_RE.search(cmd):
            patch_paths = _extract_patch_paths(cmd)
            if not patch_paths:
                out, rc = _map_pre_tool_output(harness, "deny", "unreadable inline apply_patch target path")
                return _emit_json(out, rc=rc)
            # Verdicts compute inside the stdout-suppressing block; the
            # emit stays OUTSIDE it (a swallowed emit would return rc
            # without the JSON verdict the harness needs).
            with contextlib.redirect_stdout(io.StringIO()):
                wp_dec, wp_reason = _evaluate_write_policy(patch_paths, root, cwd=cwd)
                if wp_dec:
                    dec, reason = wp_dec, wp_reason
                else:
                    dec, reason = _evaluate_paths(patch_paths, root, red_policy, cwd=cwd)
            out, rc = _map_pre_tool_output(harness, dec, reason)
            return _emit_json(out, rc=rc)

        # v1.2 §B (s2): Write-Policy mutation class for shell commands —
        # mutation-shaped commands in a deny-default workspace are blocked
        # unless the exact-value env authorization is active; Green-target
        # redirects carve out (best-effort cooperative layer, spec §2.4).
        if _resolve_write_policy(root) == "deny" and not _write_policy_authorized():
            is_mutation, targets = classify_bash_mutation(cmd)
            if is_mutation:
                wp_spec = parse_boundaries(root / "policies" / "boundaries.md")
                if not targets:
                    # A44-W1 (F1): fail-closed stop — an unverifiable target
                    # gets diagnostics, never flag/env advice for a flag-less
                    # calling tool.
                    out, rc = _map_pre_tool_output(
                        harness,
                        "deny",
                        "Write Policy: deny — mutation-shaped command blocked; "
                        "target unverifiable (fail-closed). Stop and report to "
                        "the operator; do not retry through another tool.",
                    )
                    return _emit_json(out, rc=rc)
                classified_all = {
                    t: _classify_target_path(t, root, wp_spec, cwd=cwd)
                    for t in targets
                }
                non_green = [
                    t for t, (_rel, zone) in classified_all.items()
                    if zone in ("yellow", "red", "black")
                ]
                if non_green:
                    # A44-W1 (F1): name the canonical procedure per target
                    # class (audit §4 operations matrix).
                    out, rc = _map_pre_tool_output(
                        harness,
                        "deny",
                        write_refusal_reason(
                            root,
                            paths=list(non_green),
                            classified={t: classified_all[t] for t in non_green},
                            action="write",
                            work_policy="deny",
                            cwd=cwd,
                            detail=(
                                "mutation-shaped command blocked; target(s) "
                                "outside the Green Zone"
                            ),
                        ),
                    )
                    return _emit_json(out, rc=rc)

        out, rc = _map_pre_tool_output(harness, "allow", "shell command allowed")
        return _emit_json(out, rc=rc)

    # 4. File Edit / Write / Patch tools
    if tool_name in WRITE_TOOLS or "patch" in tool_input:
        paths = _extract_write_paths(payload, tool_name, tool_input)
        if not paths:
            out, rc = _map_pre_tool_output(harness, "deny", "unreadable write tool target path")
            return _emit_json(out, rc=rc)
        with contextlib.redirect_stdout(io.StringIO()):
            # v1.2 §B (s2): Write-Policy decision class, STACKED over the
            # boundaries verdict — non-Green-Zone targets deny under
            # `Write Policy: deny` unless the exact-value env authorization
            # is active (the Red-Zone override does not satisfy it).
            # Emit stays outside the redirect (see the patch-heredoc note).
            wp_dec, wp_reason = _evaluate_write_policy(paths, root, cwd=cwd)
            if wp_dec:
                dec, reason = wp_dec, wp_reason
            else:
                dec, reason = _evaluate_paths(paths, root, red_policy, cwd=cwd)
        out, rc = _map_pre_tool_output(harness, dec, reason)
        return _emit_json(out, rc=rc)

    out, rc = _map_pre_tool_output(harness, "allow", "tool allowed")
    return _emit_json(out, rc=rc)


def _cb_dir() -> Path:
    return Path(tempfile.gettempdir()) / "meta-pc-corp-cb"


def _root_hash(root: Path) -> str:
    return hashlib.sha256(root.resolve().as_posix().encode("utf-8")).hexdigest()[:16]


def _tool_window_file(root: Path, tool_name: str) -> Path:
    raw = f"{root.resolve().as_posix()}:{tool_name.strip().lower() or 'unknown'}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return _cb_dir() / f"{digest}.json"


def _pending_hint_file(root: Path) -> Path:
    return _cb_dir() / f"{_root_hash(root)}-pending.txt"


def _has_tool_error(payload: dict[str, Any]) -> bool:
    if payload.get("error"):
        return True
    if payload.get("is_error") is True:
        return True
    for resp_key in ("tool_response", "response"):
        resp = payload.get(resp_key)
        if isinstance(resp, dict) and (resp.get("error") or resp.get("isError") is True):
            return True
    return False


def _record_cb_failure(root: Path, tool_name: str, *, store_pending: bool) -> str | None:
    cb_dir = _cb_dir()
    cb_dir.mkdir(parents=True, exist_ok=True)
    win_file = _tool_window_file(root, tool_name)
    now = time.time()
    cutoff = now - _CB_WINDOW_SECONDS

    timestamps: list[float] = []
    if win_file.is_file():
        try:
            loaded = json.loads(win_file.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                timestamps = [
                    float(ts)
                    for ts in loaded
                    if isinstance(ts, (int, float)) and float(ts) >= cutoff
                ]
        except Exception:
            timestamps = []

    timestamps.append(now)
    timestamps = timestamps[-64:]
    try:
        win_file.write_text(json.dumps(timestamps), encoding="utf-8")
    except OSError:
        pass

    if len(timestamps) >= _CB_FAILURE_THRESHOLD:
        hint = (
            f"[Circuit Breaker] {len(timestamps)} failures for '{tool_name}' within 5 minutes. "
            "Stop blind retries and run triage-attic workflow "
            "(PROBE -> record-evidence -> promote) via scripts/triage_incident.py."
        )
        if store_pending:
            try:
                _pending_hint_file(root).write_text(hint, encoding="utf-8")
            except OSError:
                pass
        return hint
    return None


def _handle_post_tool_use(root: Path, harness: str, payload: dict[str, Any]) -> int:
    h = harness.lower()
    if not _has_tool_error(payload):
        return _emit_json({}, rc=0)

    tool_name = _extract_tool_name(payload) or "unknown-tool"
    if h == "antigravity":
        _record_cb_failure(root, tool_name, store_pending=True)
        return _emit_json({}, rc=0)

    hint = _record_cb_failure(root, tool_name, store_pending=False)
    if not hint:
        return _emit_json({}, rc=0)
    return _emit_json(_format_context_output(harness, "post-tool-use", hint), rc=0)


def _handle_post_tool_use_failure(root: Path, harness: str, payload: dict[str, Any]) -> int:
    tool_name = _extract_tool_name(payload) or "unknown-tool"
    hint = _record_cb_failure(root, tool_name, store_pending=False)
    if not hint:
        return _emit_json({}, rc=0)
    return _emit_json(_format_context_output(harness, "post-tool-use-failure", hint), rc=0)


def _handle_pre_invocation(root: Path, harness: str) -> int:
    hint_path = _pending_hint_file(root)
    if not hint_path.is_file():
        return _emit_json({}, rc=0)
    try:
        hint = hint_path.read_text(encoding="utf-8").strip()
        hint_path.unlink(missing_ok=True)
    except OSError:
        return _emit_json({}, rc=0)
    if not hint:
        return _emit_json({}, rc=0)
    return _emit_json(_format_context_output(harness, "pre-invocation", hint), rc=0)


def _handle_pre_compact(root: Path, harness: str) -> int:
    with contextlib.redirect_stdout(io.StringIO()):
        tasks = check_tasks(root)
        compact = compact_experience(root, dry_run=True)

    notes: list[str] = []
    open_probes = int(tasks.get("open_probes", 0))
    if open_probes > 0:
        notes.append(
            f"{open_probes} open PROBE item(s) in experience/tasks.md — "
            "complete triage-attic (record-evidence -> promote) and re-read .attic/index.md after compaction."
        )
    if compact.get("needs_compaction"):
        notes.append(
            "experience/*.md exceeds compaction threshold; run scripts/compact_memory.py --apply."
        )

    if not notes:
        return _emit_json({}, rc=0)
    return _emit_json(_format_context_output(harness, "pre-compact", " ".join(notes)), rc=0)


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    parser = argparse.ArgumentParser(
        prog="dispatch",
        description="Thin cross-harness hook dispatcher for meta-pc-corp.",
    )
    parser.add_argument("--harness", required=True, choices=SUPPORTED_HARNESSES)
    parser.add_argument("--event", required=True, choices=SUPPORTED_EVENTS)
    parser.add_argument("--red-policy", default="ask", choices=("ask", "force_ask", "deny"))
    parser.add_argument("--cwd", default=None, help="Workspace directory (defaults to payload cwd or process cwd)")
    args = parser.parse_args(argv)

    try:
        payload, malformed_stdin = _read_stdin_payload()
        cwd = _resolve_cwd(args.cwd, payload)
        root = _find_attic_workspace(cwd)
        if root is None:
            return _emit_json({}, rc=0)

        ev = args.event.lower()
        if ev == "session-start":
            return _handle_session_start(root, args.harness, payload)
        if ev == "pre-tool-use":
            return _handle_pre_tool_use(
                root, args.harness, payload, args.red_policy, malformed_stdin, cwd=cwd
            )
        if ev == "post-tool-use":
            return _handle_post_tool_use(root, args.harness, payload)
        if ev == "post-tool-use-failure":
            return _handle_post_tool_use_failure(root, args.harness, payload)
        if ev == "pre-invocation":
            return _handle_pre_invocation(root, args.harness)
        if ev == "pre-compact":
            return _handle_pre_compact(root, args.harness)

        return _emit_json({}, rc=0)
    except Exception as exc:
        sys.stderr.write(f"[HOOK-ERROR] {args.harness}/{args.event}: {type(exc).__name__}\n")
        if args.event.lower() == "pre-tool-use":
            out, rc = _map_pre_tool_output(
                args.harness, "deny", f"hook runtime error ({type(exc).__name__})"
            )
            return _emit_json(out, rc=rc)
        return _emit_json({}, rc=0)


if __name__ == "__main__":
    sys.exit(main())
