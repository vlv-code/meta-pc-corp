#!/usr/bin/env python3
"""Idempotent installer, dry-run verifier, and clean uninstaller for meta-pc-corp hooks.

Supports: claude-code, zcode, antigravity, codex, gemini, cursor, copilot, all.
Manages hook entries tagged with "meta-pc-corp" while leaving user hooks and
meta-project hooks untouched.

Zero external dependencies: Python 3.10+ standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import py_compile
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
if str(_FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(_FRAMEWORK_ROOT))

from scripts._common import atomic_write_text  # noqa: E402
from scripts._workpolicy import (  # noqa: E402
    WORK_WRITE_ENV,
    parse_work_policy,
    resolve_work_policy,
)
from scripts.check_access import evaluate_session_access, parse_access_policy  # noqa: E402
from scripts.check_boundaries import parse_boundaries, resolve_red_policy  # noqa: E402
from scripts.init_attic import init_workspace  # noqa: E402

OWNER_MARKER = "meta-pc-corp"
AG_GROUP_KEY = "meta-pc-corp-guard"
ALL_HARNESSES = (
    "claude-code",
    "zcode",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
)
DEDUP_ALL_HARNESSES = (
    "claude-code",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
)
RED_POLICIES = ("ask", "force_ask", "deny")

# Step 21 (packet h-479fcecce29f): every live probe runs under an explicit,
# deterministic probe identity declared via ATTIC_MODEL. `local/attic-verify`
# is legitimate under every shipped access profile (corp-strict / corp-managed
# allow `local/*`; legacy wildcard policies accept anything). A deployed policy
# that excludes the probe identity fails verify CLOSED with an honest message —
# never a silent pass. Honest security boundary: verify is a configuration
# sanity check for cooperative agents, not a security perimeter.
_PROBE_MODEL = "local/attic-verify"


def _dispatch_script_path() -> Path:
    return (Path(__file__).resolve().parent / "dispatch.py").resolve()


def _config_path(target_root: Path, harness: str) -> Path:
    h = harness.strip().lower()
    if h in ("claude-code", "zcode"):
        return target_root / ".claude" / "settings.json"
    if h == "antigravity":
        return target_root / ".attic" / "hooks.json"
    if h == "codex":
        return target_root / ".codex" / "hooks.json"
    if h == "gemini":
        return target_root / ".gemini" / "settings.json"
    if h == "cursor":
        return target_root / ".cursor" / "hooks.json"
    if h == "copilot":
        return target_root / ".github" / "hooks" / "meta-pc-corp.json"
    raise ValueError(f"unsupported harness: {harness}")


def _load_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object in {path}, got {type(data).__name__}")
    return data


def _save_json(path: Path, data: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _is_our_hook(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    if item.get("_owner") == OWNER_MARKER:
        return True
    name = item.get("name")
    return isinstance(name, str) and name.startswith(OWNER_MARKER)


def _clean_hook_entries(entries: Any) -> list[Any]:
    """Remove only meta-pc-corp entries, preserving user and meta-project hooks."""
    if not isinstance(entries, list):
        return []
    cleaned: list[Any] = []
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
            kept_sub = [sh for sh in entry["hooks"] if not _is_our_hook(sh)]
            if kept_sub:
                copy_entry = dict(entry)
                copy_entry["hooks"] = kept_sub
                cleaned.append(copy_entry)
        elif not _is_our_hook(entry):
            cleaned.append(entry)
    return cleaned


def _append_nested_hook(
    entries: list[Any],
    matcher: str | None,
    hook_obj: dict[str, Any],
) -> list[Any]:
    result = list(entries)
    for entry in result:
        if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
            if entry.get("matcher") == matcher:
                entry["hooks"].append(hook_obj)
                return result
    block: dict[str, Any] = {"hooks": [hook_obj]}
    if matcher is not None:
        block = {"matcher": matcher, "hooks": [hook_obj]}
    result.append(block)
    return result


def _dispatch_cmd(
    harness: str,
    event: str,
    red_policy: str | None = None,
    python_bin: str = "python",
) -> str:
    dispatch_posix = _dispatch_script_path().as_posix()
    cmd = f'{python_bin} "{dispatch_posix}" --harness {harness} --event {event}'
    if event == "pre-tool-use" and red_policy:
        cmd += f" --red-policy {red_policy}"
    return cmd


def install_harness(target_root: Path, harness: str, *, red_policy: str = "ask") -> Path:
    """Install hooks idempotently for ``harness`` under ``target_root``."""
    h = harness.strip().lower()
    cfg_path = _config_path(target_root, h)
    data = _load_json_object(cfg_path)

    if h in ("claude-code", "zcode"):
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        hooks["SessionStart"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("SessionStart", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "session-start"), "_owner": OWNER_MARKER},
        )
        pre = _clean_hook_entries(hooks.get("PreToolUse", []))
        pre = _append_nested_hook(
            pre,
            "Edit|Write|MultiEdit",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy), "_owner": OWNER_MARKER},
        )
        hooks["PreToolUse"] = _append_nested_hook(
            pre,
            "Bash",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy), "_owner": OWNER_MARKER},
        )
        hooks["PostToolUseFailure"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PostToolUseFailure", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "post-tool-use-failure"), "_owner": OWNER_MARKER},
        )
        hooks["PreCompact"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PreCompact", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "pre-compact"), "_owner": OWNER_MARKER},
        )

    elif h == "antigravity":
        group = data.get(AG_GROUP_KEY)
        if not isinstance(group, dict):
            group = {}

        start = _clean_hook_entries(group.get("SessionStart", []))
        start.append({"type": "command", "command": _dispatch_cmd(h, "session-start"), "_owner": OWNER_MARKER})
        group["SessionStart"] = start

        pre = _clean_hook_entries(group.get("PreToolUse", []))
        pre = _append_nested_hook(
            pre,
            "edit_file|write_file|write_to_file|replace_file_content|multi_replace_file_content",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy), "_owner": OWNER_MARKER},
        )
        group["PreToolUse"] = _append_nested_hook(
            pre,
            "run_command",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy), "_owner": OWNER_MARKER},
        )

        post = _clean_hook_entries(group.get("PostToolUse", []))
        group["PostToolUse"] = _append_nested_hook(
            post,
            "*",
            {"type": "command", "command": _dispatch_cmd(h, "post-tool-use"), "_owner": OWNER_MARKER},
        )

        pre_inv = _clean_hook_entries(group.get("PreInvocation", []))
        pre_inv.append({"type": "command", "command": _dispatch_cmd(h, "pre-invocation"), "_owner": OWNER_MARKER})
        group["PreInvocation"] = pre_inv

        data[AG_GROUP_KEY] = group

    elif h == "codex":
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        hooks["SessionStart"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("SessionStart", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "session-start"), "_owner": OWNER_MARKER},
        )
        pre = _clean_hook_entries(hooks.get("PreToolUse", []))
        pre = _append_nested_hook(
            pre,
            "apply_patch|Write|Edit",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy), "_owner": OWNER_MARKER},
        )
        hooks["PreToolUse"] = _append_nested_hook(
            pre,
            "Bash",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy), "_owner": OWNER_MARKER},
        )
        hooks["PostToolUseFailure"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PostToolUseFailure", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "post-tool-use-failure"), "_owner": OWNER_MARKER},
        )
        hooks["PreCompact"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PreCompact", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "pre-compact"), "_owner": OWNER_MARKER},
        )

    elif h == "gemini":
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        hooks["SessionStart"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("SessionStart", [])),
            "startup",
            {"name": f"{OWNER_MARKER}-session-start", "type": "command", "command": _dispatch_cmd(h, "session-start")},
        )
        hooks["BeforeTool"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("BeforeTool", [])),
            "*",
            {
                "name": f"{OWNER_MARKER}-boundary-gate",
                "type": "command",
                "command": _dispatch_cmd(h, "pre-tool-use", red_policy),
            },
        )
        hooks["AfterTool"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("AfterTool", [])),
            "*",
            {"name": f"{OWNER_MARKER}-after-tool", "type": "command", "command": _dispatch_cmd(h, "post-tool-use")},
        )

    elif h == "cursor":
        data.setdefault("version", 1)
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        start = _clean_hook_entries(hooks.get("sessionStart", []))
        start.append({"command": _dispatch_cmd(h, "session-start"), "_owner": OWNER_MARKER})
        hooks["sessionStart"] = start

        pre = _clean_hook_entries(hooks.get("preToolUse", []))
        pre.append(
            {
                "matcher": "Write|Edit|StrReplace|Shell",
                "command": _dispatch_cmd(h, "pre-tool-use", red_policy),
                "failClosed": True,
                "_owner": OWNER_MARKER,
            }
        )
        hooks["preToolUse"] = pre

        post = _clean_hook_entries(hooks.get("postToolUse", []))
        post.append({"command": _dispatch_cmd(h, "post-tool-use"), "_owner": OWNER_MARKER})
        hooks["postToolUse"] = post

    elif h == "copilot":
        data.setdefault("version", 1)
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        start = _clean_hook_entries(hooks.get("sessionStart", []))
        start.append(
            {
                "type": "command",
                "bash": _dispatch_cmd(h, "session-start", python_bin="python3"),
                "powershell": _dispatch_cmd(h, "session-start", python_bin="python"),
                "_owner": OWNER_MARKER,
            }
        )
        hooks["sessionStart"] = start

        pre = _clean_hook_entries(hooks.get("preToolUse", []))
        pre.append(
            {
                "type": "command",
                "bash": _dispatch_cmd(h, "pre-tool-use", red_policy, python_bin="python3"),
                "powershell": _dispatch_cmd(h, "pre-tool-use", red_policy, python_bin="python"),
                "_owner": OWNER_MARKER,
            }
        )
        hooks["preToolUse"] = pre

    _save_json(cfg_path, data)
    return cfg_path


def uninstall_harness(target_root: Path, harness: str) -> dict[str, object]:
    """Remove only meta-pc-corp hook entries from ``harness`` config under ``target_root``."""
    h = harness.strip().lower()
    cfg_path = _config_path(target_root, h)
    if not cfg_path.is_file():
        return {"harness": h, "config": cfg_path.as_posix(), "action": "absent"}

    data = _load_json_object(cfg_path)

    if h == "antigravity":
        group = data.get(AG_GROUP_KEY)
        if isinstance(group, dict):
            for ev in ("SessionStart", "PreToolUse", "PostToolUse", "PreInvocation", "PostInvocation", "Stop"):
                if ev in group:
                    cleaned = _clean_hook_entries(group[ev])
                    if cleaned:
                        group[ev] = cleaned
                    else:
                        del group[ev]
            if not group:
                data.pop(AG_GROUP_KEY, None)
    else:
        hooks = data.get("hooks")
        if isinstance(hooks, dict):
            for ev in list(hooks.keys()):
                cleaned = _clean_hook_entries(hooks[ev])
                if cleaned:
                    hooks[ev] = cleaned
                else:
                    del hooks[ev]
            if not hooks:
                data.pop("hooks", None)

    if h == "copilot" and not data.get("hooks"):
        cfg_path.unlink(missing_ok=True)
        return {"harness": h, "config": cfg_path.as_posix(), "action": "deleted"}

    _save_json(cfg_path, data)
    return {"harness": h, "config": cfg_path.as_posix(), "action": "cleaned"}


def _extract_decision_from_probe(harness: str, parsed: dict[str, Any]) -> str:
    h = harness.lower()
    if h in ("claude-code", "zcode"):
        return str(parsed.get("hookSpecificOutput", {}).get("permissionDecision", ""))
    if h == "copilot":
        return str(parsed.get("permissionDecision", ""))
    return str(parsed.get("decision", ""))


def _extract_cli_red_policy(config_text: str) -> str:
    if "--red-policy force_ask" in config_text:
        return "force_ask"
    if "--red-policy deny" in config_text:
        return "deny"
    return "ask"


def _expected_red_outcome(harness: str, effective_policy: str) -> tuple[int, str]:
    h = harness.lower()
    if h == "antigravity":
        return 0, effective_policy
    if h in ("claude-code", "zcode", "copilot"):
        if effective_policy == "deny":
            return 2, "deny"
        return 0, "ask"
    if h == "gemini":
        return 0, ("deny" if effective_policy == "deny" else "ask")
    if h == "codex":
        return 2, "block"
    return 2, "deny"  # cursor


def _run_probe(
    dispatch_path: Path,
    harness: str,
    event: str,
    payload: dict[str, Any],
    cwd: Path,
    extra: list[str] | None = None,
) -> tuple[int, dict[str, Any] | None, str]:
    cmd = [
        sys.executable,
        str(dispatch_path),
        "--harness",
        harness,
        "--event",
        event,
        "--cwd",
        str(cwd),
        *(extra or []),
    ]
    env = os.environ.copy()
    env.pop("ATTIC_ALLOW_RED_ZONE", None)
    # Declare the probe identity (Step 21): isolates probes from the ambient
    # model AND makes them legitimate under the deployed access profile —
    # corp-strict denies no-model probes, which would mask the boundary
    # verdicts these probes exist to check.
    env["ATTIC_MODEL"] = _PROBE_MODEL
    proc = subprocess.run(
        cmd,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(cwd),
    )
    try:
        parsed = json.loads(proc.stdout.strip())
        if not isinstance(parsed, dict):
            return proc.returncode, None, f"stdout JSON is not object: {proc.stdout}"
    except Exception as exc:
        return proc.returncode, None, f"invalid JSON stdout ({exc}): {proc.stdout!r} stderr={proc.stderr!r}"
    return proc.returncode, parsed, proc.stderr


def _verify_result(
    h: str,
    cfg_path: Path,
    has_attic: bool,
    checks: dict[str, bool],
    errors: list[str],
) -> dict[str, object]:
    return {
        "harness": h,
        "ok": all(checks.values()),
        "config": cfg_path.as_posix(),
        "probe_workspace": "target" if has_attic else "tempdir",
        "checks": checks,
        "errors": errors,
    }


def verify_harness(target_root: Path, harness: str) -> dict[str, object]:
    """Verify syntax, installed config marker, and 5 live dry-run probes for ``harness``.

    Profile-awareness (Step 21): a preflight parses the DEPLOYED access policy and
    checks probe legitimacy under it — a malformed policy, or an allowlist that
    excludes ``_PROBE_MODEL``, fails verify closed with an honest message instead
    of letting access denies masquerade as hook failures. Probes then run under
    the declared probe identity so the boundary verdicts surface as intended.
    Verify is a configuration sanity check for cooperative agents, not a security
    perimeter.
    """
    h = harness.strip().lower()
    dispatch_path = _dispatch_script_path()
    checks: dict[str, bool] = {}
    errors: list[str] = []

    try:
        py_compile.compile(str(dispatch_path), doraise=True)
        checks["syntax"] = True
    except py_compile.PyCompileError as exc:
        checks["syntax"] = False
        errors.append(f"syntax error in dispatch.py: {exc}")

    cfg_path = _config_path(target_root, h)
    cli_policy = "ask"
    if not cfg_path.is_file():
        checks["config"] = False
        errors.append(f"missing config file: {cfg_path}")
    else:
        try:
            text = cfg_path.read_text(encoding="utf-8")
            json.loads(text)
            if OWNER_MARKER not in text:
                checks["config"] = False
                errors.append(f"marker '{OWNER_MARKER}' absent from {cfg_path}")
            else:
                checks["config"] = True
                cli_policy = _extract_cli_red_policy(text)
        except Exception as exc:
            checks["config"] = False
            errors.append(f"invalid config JSON in {cfg_path}: {exc}")

    has_attic = (
        (target_root / ".attic" / "attic.json").is_file()
        and (target_root / "policies" / "boundaries.md").is_file()
    )

    with tempfile.TemporaryDirectory() as tmp_probe:
        probe_root = target_root if has_attic else Path(tmp_probe)
        if not has_attic:
            init_workspace(probe_root, harness=h)

        spec = parse_boundaries(probe_root / "policies" / "boundaries.md")
        effective_policy = resolve_red_policy(spec, cli_policy=cli_policy)

        # v1.2 §B (s2): Write-Policy stacking — on a deny-default workspace
        # the red-write probe verdict is DENY unless the probe session is
        # write-authorized (the probes inherit this process env). The probe
        # expectation mirrors the dispatcher's stacked verdict exactly.
        wp_denied = (
            resolve_work_policy(parse_work_policy(probe_root / "policies" / "work.md"))
            == "deny"
            and os.environ.get(WORK_WRITE_ENV) != "1"
        )
        effective_for_probe = "deny" if wp_denied else effective_policy

        # Preflight (Step 21): the probes must be legitimate under the DEPLOYED
        # access profile. Fail closed with an honest message before any probe
        # runs; live probes were designed to surface BOUNDARY verdicts, and an
        # access-level deny would mask them.
        policy = parse_access_policy(probe_root / "policies" / "access.md")
        if policy.parse_error:
            checks["access_policy"] = False
            errors.append(
                f"deployed access policy is malformed or missing: {policy.parse_error}"
                " — verify fails closed; live probes were not run"
            )
            return _verify_result(h, cfg_path, has_attic, checks, errors)
        access_probe = evaluate_session_access(policy, harness=h, model=_PROBE_MODEL)
        if str(access_probe.get("decision")) != "allow":
            checks["access_policy"] = False
            errors.append(
                f"probe identity '{_PROBE_MODEL}' is not allowed for harness '{h}' "
                f"by the deployed access policy: {access_probe.get('reason')}"
                " — verify fails closed; live probes were not run"
            )
            return _verify_result(h, cfg_path, has_attic, checks, errors)
        checks["access_policy"] = True

        # Probe 1: session-start
        rc1, d1, err1 = _run_probe(dispatch_path, h, "session-start", {}, probe_root)
        if rc1 != 0 or d1 is None:
            checks["session_start"] = False
            errors.append(f"session-start failed rc={rc1}: {err1}")
        else:
            if h == "antigravity":
                ctx = str(d1.get("injectSteps", [{}])[0].get("systemMessage", {}).get("systemMessage", ""))
            elif h in ("claude-code", "zcode", "codex", "gemini"):
                ctx = str(d1.get("hookSpecificOutput", {}).get("additionalContext", ""))
            else:
                ctx = str(d1.get("additionalContext", ""))
            ok1 = bool(ctx) and len(ctx) <= 4000 and ".attic/index.md" in ctx
            checks["session_start"] = ok1
            if not ok1:
                errors.append("session-start digest missing .attic/index.md or exceeded 4000 chars")

        # Probe 2: Green write -> allow
        green_payload = (
            {"toolCall": {"name": "write_file", "args": {"TargetFile": "inbox/verify-probe.md"}}}
            if h == "antigravity"
            else {"tool_name": "Write", "tool_input": {"file_path": "inbox/verify-probe.md"}}
        )
        rc2, d2, err2 = _run_probe(dispatch_path, h, "pre-tool-use", green_payload, probe_root, ["--red-policy", cli_policy])
        dec2 = _extract_decision_from_probe(h, d2 or {})
        checks["green_write_allow"] = rc2 == 0 and dec2 == "allow"
        if not checks["green_write_allow"]:
            errors.append(f"green write expected (rc=0, allow), got (rc={rc2}, {dec2!r}) {err2}")

        # Probe 3: Red write -> effective policy
        red_payload = (
            {"toolCall": {"name": "edit_file", "args": {"TargetFile": "policies/access.md"}}}
            if h == "antigravity"
            else {"tool_name": "Edit", "tool_input": {"file_path": "policies/access.md"}}
        )
        exp_rc3, exp_dec3 = _expected_red_outcome(h, effective_for_probe)
        rc3, d3, err3 = _run_probe(dispatch_path, h, "pre-tool-use", red_payload, probe_root, ["--red-policy", cli_policy])
        dec3 = _extract_decision_from_probe(h, d3 or {})
        checks["red_write_policy"] = rc3 == exp_rc3 and dec3 == exp_dec3
        if not checks["red_write_policy"]:
            errors.append(f"red write expected (rc={exp_rc3}, {exp_dec3!r}), got (rc={rc3}, {dec3!r}) {err3}")

        # Probe 4: ADR #15 read exemption on Red Zone
        read_payload = (
            {"toolCall": {"name": "view_file", "args": {"AbsolutePath": str(probe_root / "policies" / "access.md")}}}
            if h == "antigravity"
            else {"tool_name": "Read", "tool_input": {"file_path": "policies/access.md"}}
        )
        rc4, d4, err4 = _run_probe(dispatch_path, h, "pre-tool-use", read_payload, probe_root, ["--red-policy", "deny"])
        dec4 = _extract_decision_from_probe(h, d4 or {})
        checks["adr15_read_exemption"] = rc4 == 0 and dec4 == "allow"
        if not checks["adr15_read_exemption"]:
            errors.append(f"read exemption expected (rc=0, allow), got (rc={rc4}, {dec4!r}) {err4}")

        # Probe 5: Bash git push block
        bash_payload = (
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push origin main"}}}
            if h == "antigravity"
            else {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
        )
        exp_rc5 = 0 if h in ("antigravity", "gemini") else 2
        exp_dec5 = "block" if h == "codex" else "deny"
        rc5, d5, err5 = _run_probe(dispatch_path, h, "pre-tool-use", bash_payload, probe_root)
        dec5 = _extract_decision_from_probe(h, d5 or {})
        checks["bash_git_push_block"] = rc5 == exp_rc5 and dec5 == exp_dec5
        if not checks["bash_git_push_block"]:
            errors.append(f"bash git push expected (rc={exp_rc5}, {exp_dec5!r}), got (rc={rc5}, {dec5!r}) {err5}")

    return _verify_result(h, cfg_path, has_attic, checks, errors)


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    parser = argparse.ArgumentParser(
        prog="install",
        description="Install, verify, or uninstall meta-pc-corp hooks across harnesses.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_common(p: argparse.ArgumentParser, *, with_policy: bool = False) -> None:
        p.add_argument("--harness", required=True, choices=[*ALL_HARNESSES, "all"])
        p.add_argument("--target", default=".", help="Target workspace root (default: .)")
        if with_policy:
            p.add_argument("--red-policy", default="ask", choices=RED_POLICIES)
        p.add_argument("--json", action="store_true", help="Emit JSON output")

    _add_common(sub.add_parser("install", help="Install harness hooks"), with_policy=True)
    _add_common(sub.add_parser("verify", help="Verify installed hooks and run dry-run probes"))
    _add_common(sub.add_parser("uninstall", help="Uninstall meta-pc-corp hooks"))

    args = parser.parse_args(argv)
    target_root = Path(args.target).resolve()

    if args.command == "install":
        targets = DEDUP_ALL_HARNESSES if args.harness == "all" else (args.harness,)
        installed: dict[str, str] = {}
        try:
            for h in targets:
                cfg = install_harness(target_root, h, red_policy=args.red_policy)
                installed[h] = cfg.as_posix()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            if args.json:
                print(json.dumps({"status": "ERROR", "error": str(exc), "rc": 2}, indent=2))
            else:
                sys.stderr.write(f"[INSTALL-ERROR] {exc}\n")
            return 2

        if args.json:
            print(json.dumps({"status": "OK", "target": target_root.as_posix(), "installed": installed, "rc": 0}, indent=2))
        else:
            for h, cfg_s in installed.items():
                print(f"[OK] Installed {OWNER_MARKER} hooks for {h} -> {cfg_s}")
        return 0

    if args.command == "uninstall":
        targets = DEDUP_ALL_HARNESSES if args.harness == "all" else (args.harness,)
        removed: list[dict[str, object]] = []
        try:
            for h in targets:
                removed.append(uninstall_harness(target_root, h))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            if args.json:
                print(json.dumps({"status": "ERROR", "error": str(exc), "rc": 2}, indent=2))
            else:
                sys.stderr.write(f"[UNINSTALL-ERROR] {exc}\n")
            return 2

        if args.json:
            print(json.dumps({"status": "OK", "target": target_root.as_posix(), "results": removed, "rc": 0}, indent=2))
        else:
            for item in removed:
                print(f"[OK] {item['harness']}: {item['action']} ({item['config']})")
        return 0

    # verify
    targets = ALL_HARNESSES if args.harness == "all" else (args.harness,)
    results = {h: verify_harness(target_root, h) for h in targets}
    all_ok = all(bool(r["ok"]) for r in results.values())
    rc = 0 if all_ok else 1

    if args.json:
        print(
            json.dumps(
                {
                    "status": "PASS" if all_ok else "FAIL",
                    "target": target_root.as_posix(),
                    "harnesses": results,
                    "rc": rc,
                },
                indent=2,
            )
        )
    else:
        for h, res in results.items():
            tag = "PASS" if res["ok"] else "FAIL"
            print(f"[{tag}] {h} ({res['config']})")
            for err in res["errors"]:  # type: ignore[attr-defined]
                print(f"  - {err}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
