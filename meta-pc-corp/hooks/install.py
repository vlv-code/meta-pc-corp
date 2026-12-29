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
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
if str(_FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(_FRAMEWORK_ROOT))

from scripts._common import atomic_write_text  # noqa: E402
from scripts._delivery import (  # noqa: E402
    detect_installed_adapters,
    expected_opencode_client_plugin_text,
    extract_opencode_plugin_settings,
    has_opencode_v2_contract,
    render_opencode_client_plugin,
    survey_hook_migration,
    trust_status,
)
from scripts._diag import installation_view  # noqa: E402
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
    "opencode",
)
DEDUP_ALL_HARNESSES = (
    "claude-code",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
    "opencode",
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


def _dispatch_script_path(target_root: Path | None = None) -> Path:
    """Resolve the dispatcher path, preferring the attic's autonomous local runtime (W3 #4)."""
    if target_root is not None:
        local_dispatch = (Path(target_root).resolve() / ".attic" / "hooks" / "dispatch.py").resolve()
        if local_dispatch.is_file():
            return local_dispatch
    return (Path(__file__).resolve().parent / "dispatch.py").resolve()


def _opencode_bridge_path(target_root: Path | None = None) -> Path:
    if target_root is not None:
        local_bridge = (
            Path(target_root).resolve() / ".attic" / "adapters" / "opencode" / "bridge.py"
        ).resolve()
        if local_bridge.is_file():
            return local_bridge
    return (_FRAMEWORK_ROOT / "adapters" / "opencode" / "bridge.py").resolve()


def _opencode_plugin_template(target_root: Path | None = None) -> Path:
    if target_root is not None:
        local_js = (
            Path(target_root).resolve() / ".attic" / "adapters" / "opencode" / "plugin.js"
        ).resolve()
        if local_js.is_file():
            return local_js
    return (_FRAMEWORK_ROOT / "adapters" / "opencode" / "plugin.js").resolve()


def _render_opencode_plugin(bridge_path: Path, red_policy: str, *, template_path: Path) -> str:
    return render_opencode_client_plugin(
        template_path,
        bridge_path=bridge_path,
        red_policy=red_policy,
    )


def _probe_opencode_client_loader(target_root: Path) -> tuple[str, list[str]]:
    """Run an isolated live OpenCode loader check against target_root (read-only on user profile)."""
    opencode_bin = shutil.which("opencode")
    if not opencode_bin:
        return "client_unavailable", ["opencode CLI not found on PATH for --probe-opencode-loader"]
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "home"
        home.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["HOME"] = str(home)
        env["XDG_CONFIG_HOME"] = str(home / ".config")
        env["XDG_DATA_HOME"] = str(home / ".local" / "share")
        env["XDG_CACHE_HOME"] = str(home / ".cache")
        env["XDG_STATE_HOME"] = str(home / ".local" / "state")
        try:
            proc = subprocess.run(
                [opencode_bin, "debug", "agents", "--standalone", "--log-level", "debug", "--print-logs"],
                cwd=str(target_root),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
        except Exception as exc:
            return "failed", [f"live opencode loader probe failed to execute: {exc}"]
    log_text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    load_errors = [
        line.strip()
        for line in log_text.splitlines()
        if "meta-pc-corp.js" in line
        and ("LoadError" in line or "level=ERROR" in line or "failed to load plugin" in line.lower())
    ]
    if proc.returncode != 0:
        return "failed", [f"opencode debug agents exited rc={proc.returncode}"]
    if load_errors:
        return "failed", [f"OpenCode loader rejected meta-pc-corp.js: {load_errors[0][:240]}"]
    if "meta-pc-corp.js" not in log_text:
        return "failed", ["OpenCode loader log did not report loading meta-pc-corp.js"]
    return "verified", []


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
    if h == "opencode":
        return target_root / ".opencode" / "plugins" / "meta-pc-corp.js"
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
    *,
    target_root: Path | None = None,
) -> str:
    dispatch_posix = _dispatch_script_path(target_root).as_posix()
    cmd = f'{python_bin} "{dispatch_posix}" --harness {harness} --event {event}'
    if event == "pre-tool-use" and red_policy:
        cmd += f" --red-policy {red_policy}"
    return cmd


def install_harness(target_root: Path, harness: str, *, red_policy: str = "ask") -> Path:
    """Install hooks idempotently for ``harness`` under ``target_root``."""
    h = harness.strip().lower()
    cfg_path = _config_path(target_root, h)

    if h == "opencode":
        template = _opencode_plugin_template(target_root)
        if not template.is_file():
            raise ValueError(f"OpenCode adapter template not found: {template.as_posix()}")
        bridge = _opencode_bridge_path(target_root)
        rendered = _render_opencode_plugin(bridge, red_policy, template_path=template)
        atomic_write_text(cfg_path, rendered)
        return cfg_path

    data = _load_json_object(cfg_path)

    if h in ("claude-code", "zcode"):
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        hooks["SessionStart"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("SessionStart", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "session-start", target_root=target_root), "_owner": OWNER_MARKER},
        )
        pre = _clean_hook_entries(hooks.get("PreToolUse", []))
        pre = _append_nested_hook(
            pre,
            "Edit|Write|MultiEdit",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root), "_owner": OWNER_MARKER},
        )
        hooks["PreToolUse"] = _append_nested_hook(
            pre,
            "Bash",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root), "_owner": OWNER_MARKER},
        )
        hooks["PostToolUseFailure"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PostToolUseFailure", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "post-tool-use-failure", target_root=target_root), "_owner": OWNER_MARKER},
        )
        hooks["PreCompact"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PreCompact", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "pre-compact", target_root=target_root), "_owner": OWNER_MARKER},
        )

    elif h == "antigravity":
        group = data.get(AG_GROUP_KEY)
        if not isinstance(group, dict):
            group = {}

        start = _clean_hook_entries(group.get("SessionStart", []))
        start.append({"type": "command", "command": _dispatch_cmd(h, "session-start", target_root=target_root), "_owner": OWNER_MARKER})
        group["SessionStart"] = start

        pre = _clean_hook_entries(group.get("PreToolUse", []))
        pre = _append_nested_hook(
            pre,
            "edit_file|write_file|write_to_file|replace_file_content|multi_replace_file_content",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root), "_owner": OWNER_MARKER},
        )
        group["PreToolUse"] = _append_nested_hook(
            pre,
            "run_command",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root), "_owner": OWNER_MARKER},
        )

        post = _clean_hook_entries(group.get("PostToolUse", []))
        group["PostToolUse"] = _append_nested_hook(
            post,
            "*",
            {"type": "command", "command": _dispatch_cmd(h, "post-tool-use", target_root=target_root), "_owner": OWNER_MARKER},
        )

        pre_inv = _clean_hook_entries(group.get("PreInvocation", []))
        pre_inv.append({"type": "command", "command": _dispatch_cmd(h, "pre-invocation", target_root=target_root), "_owner": OWNER_MARKER})
        group["PreInvocation"] = pre_inv

        data[AG_GROUP_KEY] = group

    elif h == "codex":
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        hooks["SessionStart"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("SessionStart", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "session-start", target_root=target_root), "_owner": OWNER_MARKER},
        )
        pre = _clean_hook_entries(hooks.get("PreToolUse", []))
        pre = _append_nested_hook(
            pre,
            "apply_patch|Write|Edit",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root), "_owner": OWNER_MARKER},
        )
        hooks["PreToolUse"] = _append_nested_hook(
            pre,
            "Bash",
            {"type": "command", "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root), "_owner": OWNER_MARKER},
        )
        hooks["PostToolUseFailure"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PostToolUseFailure", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "post-tool-use-failure", target_root=target_root), "_owner": OWNER_MARKER},
        )
        hooks["PreCompact"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("PreCompact", [])),
            None,
            {"type": "command", "command": _dispatch_cmd(h, "pre-compact", target_root=target_root), "_owner": OWNER_MARKER},
        )

    elif h == "gemini":
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        hooks["SessionStart"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("SessionStart", [])),
            "startup",
            {"name": f"{OWNER_MARKER}-session-start", "type": "command", "command": _dispatch_cmd(h, "session-start", target_root=target_root)},
        )
        hooks["BeforeTool"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("BeforeTool", [])),
            "*",
            {
                "name": f"{OWNER_MARKER}-boundary-gate",
                "type": "command",
                "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root),
            },
        )
        hooks["AfterTool"] = _append_nested_hook(
            _clean_hook_entries(hooks.get("AfterTool", [])),
            "*",
            {"name": f"{OWNER_MARKER}-after-tool", "type": "command", "command": _dispatch_cmd(h, "post-tool-use", target_root=target_root)},
        )

    elif h == "cursor":
        data.setdefault("version", 1)
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"'hooks' in {cfg_path} must be a JSON object")

        start = _clean_hook_entries(hooks.get("sessionStart", []))
        start.append({"command": _dispatch_cmd(h, "session-start", target_root=target_root), "_owner": OWNER_MARKER})
        hooks["sessionStart"] = start

        pre = _clean_hook_entries(hooks.get("preToolUse", []))
        pre.append(
            {
                "matcher": "Write|Edit|StrReplace|Shell",
                "command": _dispatch_cmd(h, "pre-tool-use", red_policy, target_root=target_root),
                "failClosed": True,
                "_owner": OWNER_MARKER,
            }
        )
        hooks["preToolUse"] = pre

        post = _clean_hook_entries(hooks.get("postToolUse", []))
        post.append({"command": _dispatch_cmd(h, "post-tool-use", target_root=target_root), "_owner": OWNER_MARKER})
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
                "bash": _dispatch_cmd(h, "session-start", python_bin="python3", target_root=target_root),
                "powershell": _dispatch_cmd(h, "session-start", python_bin="python", target_root=target_root),
                "_owner": OWNER_MARKER,
            }
        )
        hooks["sessionStart"] = start

        pre = _clean_hook_entries(hooks.get("preToolUse", []))
        pre.append(
            {
                "type": "command",
                "bash": _dispatch_cmd(h, "pre-tool-use", red_policy, python_bin="python3", target_root=target_root),
                "powershell": _dispatch_cmd(h, "pre-tool-use", red_policy, python_bin="python", target_root=target_root),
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

    if h == "opencode":
        try:
            text = cfg_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return {"harness": h, "config": cfg_path.as_posix(), "action": "preserved_unreadable"}
        if f"_owner: {OWNER_MARKER}" not in text:
            return {"harness": h, "config": cfg_path.as_posix(), "action": "preserved_foreign"}
        cfg_path.unlink(missing_ok=True)
        return {"harness": h, "config": cfg_path.as_posix(), "action": "deleted"}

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
    if h in ("claude-code", "zcode"):
        # v1.4 A14 Phase-2 (C6, audit L48): the structured permissionDecision
        # contract requires exit 0 — deny rides the JSON (rc=2 would send the
        # harness to an empty stderr and make it ignore the decision).
        if effective_policy == "deny":
            return 0, "deny"
        return 0, "ask"
    if h == "copilot":
        # The copilot branch keeps its audited exit code (H24 territory —
        # C6 does not touch it; dispatch.py copilot deny remains rc=2).
        if effective_policy == "deny":
            return 2, "deny"
        return 0, "ask"
    if h in ("gemini", "opencode"):
        return 0, ("deny" if effective_policy == "deny" else "ask")
    if h == "codex":
        return 2, "block"
    return 2, "deny"  # cursor


# ---------------------------------------------------------------------------
# O2/D4 (packet h-ca29ae0db7af, operator-adjudicated VERBATIM): verify
# config-shape depth (G1-C+B-lite), liveness honest FAIL (G2-B), and identity
# disclosure (G3-A+D-lite). Parse-only discipline: stored command text is
# tokenized and compared against the installer grammar — NEVER executed.
#
# claude-code and zcode share one settings surface AND one protocol family
# (parity at _extract_decision_from_probe), so stored-identity matching on the
# shared surface accepts either family member: `install --harness all`
# populates it under the canonical claude-code identity (zcode is deduped),
# and `verify --harness all` checks zcode against that same file.
# ---------------------------------------------------------------------------

SHARED_IDENTITY_FAMILY = ("claude-code", "zcode")
CANONICAL_SHARED_IDENTITY = "claude-code"

# Expected --event sets per harness, mirroring install_harness() exactly —
# a stored event outside the set is drift (version-replacement residue).
_EXPECTED_EVENTS: dict[str, tuple[str, ...]] = {
    "claude-code": ("session-start", "pre-tool-use", "post-tool-use-failure", "pre-compact"),
    "zcode": ("session-start", "pre-tool-use", "post-tool-use-failure", "pre-compact"),
    "antigravity": ("session-start", "pre-tool-use", "post-tool-use", "pre-invocation"),
    "codex": ("session-start", "pre-tool-use", "post-tool-use-failure", "pre-compact"),
    "gemini": ("session-start", "pre-tool-use", "post-tool-use"),
    "cursor": ("session-start", "pre-tool-use", "post-tool-use"),
    "copilot": ("session-start", "pre-tool-use"),
}

_STORED_COMMAND_KEYS = ("command", "bash", "powershell")
_KNOWN_FLAGS = ("--harness", "--event", "--red-policy")
_REINSTALL_HINT = "re-install (idempotent, rewrites at current location)"


def _stored_owned_commands(data: Any) -> list[tuple[str, str]]:
    """Collect (command-key, text) of every OWNED hook entry — parse-only."""
    found: list[tuple[str, str]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if _is_our_hook(node):
                for key in _STORED_COMMAND_KEYS:
                    value = node.get(key)
                    if isinstance(value, str):
                        found.append((key, value))
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return found


def _analyze_stored_shape(data: Any, harness: str) -> tuple[bool, list[str], list[str]]:
    """G1-C+B-lite + G2-B: parse-only shape/liveness analysis of OWNED entries.

    Returns (ok, errors, stored_identities). The stored command text is
    tokenized and compared against the installer grammar
    ``BIN "PATH" --harness H --event E [--red-policy P]`` — the text is NEVER
    executed (treatment: «не исполнять произвольный текст из конфигурации»).
    Whole-string equality is deliberately avoided (legit variation:
    python/python3/sys.executable naming, path casing, copilot bash/powershell
    dual keys). A dangling stored dispatch path FAILs naming the path with the
    re-install remediation — verify itself stays READ-ONLY (never repairs).
    The red-policy expectation uses the adjudicated _extract_cli_red_policy
    reference applied to OWNED command text ONLY, so foreign hook text sharing
    the config can never pollute the expectation.
    """
    errors: list[str] = []
    identities: list[str] = []
    commands = _stored_owned_commands(data)
    allowed_harnesses = (
        SHARED_IDENTITY_FAMILY if harness in SHARED_IDENTITY_FAMILY else (harness,)
    )
    expected_events = _EXPECTED_EVENTS.get(harness, ())
    pre_policies: list[tuple[str, str]] = []

    for key, text in commands:
        label = f"stored entry ({key})"
        try:
            tokens = shlex.split(text, posix=False)
        except ValueError as exc:
            errors.append(f"{label}: unparseable command text: {exc}")
            continue
        if len(tokens) < 2:
            errors.append(f"{label}: no dispatch-path token after the interpreter word")
            continue
        path_token = tokens[1].strip("\"'")
        try:
            alive = Path(path_token).is_file()
        except OSError:
            alive = False
        if not alive:
            # G2-B liveness — the moved-path / cache-dir-move class (Fact 1/2).
            errors.append(f"dangling stored dispatch path '{path_token}' — {_REINSTALL_HINT}")
        flags: dict[str, str] = {}
        i = 2
        while i < len(tokens):
            tok = tokens[i]
            if tok not in _KNOWN_FLAGS:
                errors.append(
                    f"{label}: unexpected token '{tok}' — stored text must stay"
                    " within the installer grammar"
                )
                break
            if i + 1 >= len(tokens):
                errors.append(f"{label}: flag {tok} without a value")
                break
            if tok in flags:
                errors.append(f"{label}: duplicate flag {tok}")
            flags[tok] = tokens[i + 1]
            i += 2

        stored_harness = flags.get("--harness")
        if stored_harness is None:
            errors.append(f"{label}: missing --harness")
        else:
            identities.append(stored_harness)
            if stored_harness not in allowed_harnesses:
                errors.append(
                    f"stored --harness '{stored_harness}' drifted — expected one of"
                    f" {list(allowed_harnesses)} for harness '{harness}'"
                )

        stored_event = flags.get("--event")
        if stored_event is None:
            errors.append(f"{label}: missing --event")
        elif stored_event not in expected_events:
            errors.append(
                f"stored --event '{stored_event}' drifted — expected one of"
                f" {list(expected_events)} for harness '{harness}'"
            )

        stored_rp = flags.get("--red-policy")
        if stored_event == "pre-tool-use":
            if stored_rp is None:
                errors.append(f"{label}: pre-tool-use entry is missing --red-policy")
            elif stored_rp not in RED_POLICIES:
                errors.append(f"stored --red-policy '{stored_rp}' is not a known policy")
            else:
                pre_policies.append((label, stored_rp))
        elif stored_rp is not None:
            errors.append(
                f"{label}: --red-policy on a non pre-tool-use entry —"
                " installer grammar violation"
            )

    owned_text = "\n".join(text for _, text in commands)
    expected_rp = _extract_cli_red_policy(owned_text)
    for label, rp in pre_policies:
        if rp != expected_rp:
            errors.append(
                f"{label}: stored --red-policy '{rp}' drifted — installer text"
                f" scan expects '{expected_rp}'"
            )

    return (not errors), errors, identities


def _stored_dispatch_paths(data: Any) -> list[str]:
    """Parse-only extraction of the stored dispatch path tokens from OWNED
    entries (installer grammar: BIN "PATH" ...). NEVER executed — the same
    treatment as _analyze_stored_shape (audit §6: verify never runs commands
    extracted from user configs)."""
    paths: list[str] = []
    for _key, text in _stored_owned_commands(data):
        try:
            tokens = shlex.split(text, posix=False)
        except ValueError:
            continue
        if len(tokens) >= 2:
            paths.append(tokens[1].strip("\"'"))
    return paths


def _runtime_alignment(target_root: Path, stored_paths: list[str]) -> dict[str, Any]:
    """A44-W1 (F3.2 blind spot): the CONFIGURED dispatch vs the runtime
    verify actually PROBES. _dispatch_script_path prefers the book-local
    runtime; when a stored entry points at a different copy (even an
    existing one), the probes validated a DIFFERENT file than the client
    executes — an honest mismatch, never full readiness. Read-only.
    OpenCode is exempt: its rendered plugin pins the bridge path and the
    client_copy_current check already covers drift there."""
    verified = _dispatch_script_path(target_root).resolve()
    misaligned = sorted({p for p in stored_paths if Path(p).resolve() != verified})
    return {
        "verified_local": verified.as_posix(),
        "configured": sorted(set(stored_paths)),
        "misaligned": misaligned,
        "aligned": not misaligned,
    }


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
    identity_info: dict[str, Any] | None = None,
    client_loader_verified: str = "not_checked",
    trust_info: dict[str, Any] | None = None,
    target_root: Path | None = None,
    alignment: dict[str, Any] | None = None,
    migration: dict[str, Any] | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "harness": h,
        "ok": all(checks.values()),
        "config": cfg_path.as_posix(),
        "probe_workspace": "target" if has_attic else "tempdir",
        "client_loader_verified": client_loader_verified,
        "checks": checks,
        "errors": errors,
    }
    if migration is not None:
        # A45-W4 (report §6): ADDITIVE migration marker — an ACTIVE external
        # binding with the canonical local runtime present is NEEDS-MIGRATION,
        # never full readiness; syntax/trust/path-consistency/client-readiness
        # stay the separate keys above (NOT_CHECKED honesty kept).
        result["migration"] = migration
    if trust_info is not None:
        # A32 P0-1: additive trust surfacing — verify is a configuration-sanity
        # check, NOT a security perimeter, so a MISSING trust entry does not
        # fail the gate; the OVERALL field discloses the integration state
        # (plugin.js silently noops for untrusted attics: guard INACTIVE).
        result["trust"] = trust_info
        # A44-W1 (F3.2, audit §6): OVERALL is SEPARATE from trust status —
        # PASS only when the functional checks pass AND the book is trusted
        # AND the configured dispatch aligns with the verified local runtime.
        # ok=false is incompatible with nested overall=PASS; the A32 contract
        # holds (missing trust -> ACTION_REQUIRED even when ok=true).
        overall_ok = (
            all(checks.values())
            and bool(trust_info.get("registered"))
            and bool((alignment or {}).get("aligned", True))
        )
        result["overall"] = "PASS" if overall_ok else "ACTION_REQUIRED"
    if alignment is not None:
        # A44-W1 (F3.2): additive honest disclosure of which runtime the
        # probes actually validated vs what the client config stores.
        result["runtime_alignment"] = alignment
    if target_root is not None:
        # A37 W3: unified installation view (ADDITIVE key). Verify's own probes
        # supply hooks / model_access / runtime_compatibility evidence only;
        # endpoint_access is not probed here -> the builder reports it honestly
        # as NOT_CHECKED (never a silent OK).
        probed: dict[str, dict[str, Any]] = {}
        if checks:
            failed_checks = sum(1 for v in checks.values() if v is not True)
            if failed_checks == 0:
                probed["hooks"] = {
                    "status": "OK",
                    "evidence": f"{len(checks)} verify checks passed (config-shape + live dry-run probes)",
                }
            else:
                probed["hooks"] = {
                    "status": "ACTION_REQUIRED",
                    "evidence": f"{failed_checks} of {len(checks)} verify checks failed",
                }
        if "access_policy" in checks:
            if checks["access_policy"]:
                probed["model_access"] = {
                    "status": "OK",
                    "evidence": "probe identity local/attic-verify allowed under the deployed access policy (preflight + probes ran)",
                }
            else:
                probed["model_access"] = {
                    "status": "ACTION_REQUIRED",
                    "evidence": "access-policy preflight failed — live probes were not run",
                }
        syntax_ok = bool(checks.get("syntax"))
        v2_ok = bool(checks.get("v2_api", True))
        if syntax_ok or "v2_api" in checks:
            bits: list[str] = []
            bits.append("dispatch+bridge compile OK" if syntax_ok else "runtime adapter compile failed")
            if h == "opencode":
                bits.append(
                    "OpenCode V2 contract present"
                    if checks.get("v2_api")
                    else "legacy V1 export detected"
                )
            probed["runtime_compatibility"] = {
                "status": "OK" if syntax_ok and v2_ok else "ACTION_REQUIRED",
                "evidence": "; ".join(bits),
            }
        result["installation_view"] = installation_view(target_root, probed=probed)
    if identity_info is not None:
        # O2/D4 G3: additive identity-disclosure payload (absent when the
        # config was missing/unparseable — nothing was analyzed).
        result["identity"] = identity_info
    return result


def verify_harness(
    target_root: Path,
    harness: str,
    *,
    probe_client_loader: bool = False,
) -> dict[str, object]:
    """Verify syntax, installed config shape/marker, and 5 live dry-run probes for ``harness``.

    Profile-awareness (Step 21): a preflight parses the DEPLOYED access policy and
    checks probe legitimacy under it — a malformed policy, or an allowlist that
    excludes ``_PROBE_MODEL``, fails verify closed with an honest message instead
    of letting access denies masquerade as hook failures. Probes then run under
    the declared probe identity so the boundary verdicts surface as intended.
    Verify is a configuration sanity check for cooperative agents, not a security
    perimeter.

    O2/D4 (packet h-ca29ae0db7af): the ``config`` check gained parse-only
    config-shape depth (G1-C+B-lite) — every OWNED entry's stored dispatch path
    must EXIST and its stored ``--harness``/``--event``/``--red-policy`` args
    must match the installer grammar for the installed harness; stored command
    text is NEVER executed. A dangling path (moved installation, cache-dir
    move, version replacement) FAILs honestly naming the path — remediation is
    the idempotent re-install; verify itself stays READ-ONLY (never repairs).
    The probe layer is KEPT as the functional fallback: the config-shape layer
    asserts stored truth, the probes prove the dispatch+policy stack works.

    Identity disclosure (G3-A+D-lite): the additive ``identity`` check + result
    payload reports which stored ``--harness`` identity/identities the config
    actually carries. claude-code and zcode share ``.claude/settings.json``;
    under ``install --harness all`` the canonical shared identity is
    claude-code (zcode is deduped — no double execution). The stored
    ``--harness`` string drives the runtime allowed-client evaluation
    (dispatch → evaluate_session_access against ``allowed_harnesses``), so an
    operator-customized allowlist must cover the identity family actually
    installed — the shipped template default allows both claude-code and
    zcode. This family documentation lives here and in the init-attic skill
    (NOT in policies/access.md — Red Zone).
    """
    h = harness.strip().lower()
    dispatch_path = _dispatch_script_path(target_root)
    checks: dict[str, bool] = {}
    errors: list[str] = []
    trust_info = trust_status(target_root)

    # A45-W4 (report §6): the migration marker is computed ONCE (read-only
    # survey, parse-only) and attached to every _verify_result return path
    # below. An ACTIVE external binding with the canonical local runtime
    # present is NEEDS-MIGRATION — never full readiness while another file
    # was probed; live-client checks keep their NOT_CHECKED honesty.
    migration_info: dict[str, Any] | None = None
    try:
        _surv = survey_hook_migration(Path(target_root))
        if h == "opencode":
            _ad = _surv.get("adapters") or {}
            _dup = _ad.get("duplicate_verdict") == "DUPLICATE"
            migration_info = {
                "needed": _dup,
                "state": "duplicate_adapters" if _dup else "adapter_scope",
                "restore_first": False,
                "reason": (
                    "local+global client copies duplicated — quarantine runs ONLY via the separate consent mechanism"
                    if _dup
                    else "no managed adapter duplication; the global adapter stays book-independent"
                ),
                "command": (
                    f"python scripts/update_attic.py apply --target {Path(target_root).resolve().as_posix()} --migrate-adapters --confirm-write --json"
                    if _dup
                    else None
                ),
            }
        else:
            _h = (_surv.get("harnesses") or {}).get(h) or {}
            _state = _h.get("state")
            _needed = _state in ("old_package_binding", "missing_path", "mixed_config")
            if _needed:
                _reason = f"stored hook records: {_state}"
                if _h.get("restore_first"):
                    _reason += (
                        " — book-local runtime missing/uncompilable: canonical restore"
                        " first, never rebind to an unverified file"
                    )
                elif _h.get("operator_decision"):
                    _reason += " — ambiguous config left to the operator"
                else:
                    _reason += (
                        " — active external binding while the canonical local runtime"
                        " is present; run migrate-hooks"
                    )
            else:
                _reason = f"stored hook records: {_state or 'unknown'}"
            migration_info = {
                "needed": bool(_needed),
                "state": _state,
                "restore_first": bool(_h.get("restore_first")),
                "reason": _reason,
                "command": (
                    f"python hooks/install.py migrate-hooks --target "
                    f"{Path(target_root).resolve().as_posix()} --dry-run --json"
                ),
            }
    except (OSError, ValueError, SyntaxError, ImportError):
        # The marker is additive — a survey failure must never break verify;
        # honesty over silence: the marker says it is unavailable.
        migration_info = {
            "needed": None,
            "state": "unknown",
            "reason": "migration survey unavailable",
            "command": None,
        }

    try:
        py_compile.compile(str(dispatch_path), doraise=True)
        if h == "opencode":
            bridge_path = _opencode_bridge_path(target_root)
            if not bridge_path.is_file():
                raise py_compile.PyCompileError(FileNotFoundError, FileNotFoundError(str(bridge_path)), str(bridge_path))
            py_compile.compile(str(bridge_path), doraise=True)
        checks["syntax"] = True
    except py_compile.PyCompileError as exc:
        checks["syntax"] = False
        errors.append(f"syntax error in runtime adapter: {exc}")

    cfg_path = _config_path(target_root, h)
    cli_policy = "ask"
    identity_info: dict[str, Any] | None = None
    client_loader_verified = "not_checked"
    stored_paths: list[str] = []
    if not cfg_path.is_file():
        checks["config"] = False
        errors.append(f"missing config file: {cfg_path}")
    elif h == "opencode":
        try:
            text = cfg_path.read_text(encoding="utf-8").replace("\r\n", "\n")
            marker_ok = f"_owner: {OWNER_MARKER}" in text and "harness: opencode" in text
            if not marker_ok:
                checks["config"] = False
                errors.append(f"marker '{OWNER_MARKER}' / 'harness: opencode' absent from {cfg_path}")
            else:
                settings = extract_opencode_plugin_settings(text)
                cli_policy = str(settings["red_policy"])
                stored_bridge = str(settings["bridge_path"])
                local_bridge = target_root / ".attic" / "adapters" / "opencode" / "bridge.py"
                bridge_ok = (bool(stored_bridge) and Path(stored_bridge).is_file()) or local_bridge.is_file()
                v2_ok = has_opencode_v2_contract(text)
                checks["v2_api"] = v2_ok
                if not v2_ok:
                    errors.append(
                        f"OpenCode adapter {cfg_path} uses legacy V1 export instead of V2 setup(ctx) — {_REINSTALL_HINT}"
                    )
                template = _opencode_plugin_template(target_root)
                copy_current = True
                if template.is_file():
                    expected_text = expected_opencode_client_plugin_text(
                        target_root,
                        template,
                        existing_text=text,
                        fallback_bridge=_opencode_bridge_path(target_root),
                    )
                    copy_current = text == expected_text
                checks["client_copy_current"] = copy_current
                if not copy_current:
                    errors.append(
                        f"installed client copy {cfg_path} is out of date with {template.as_posix()} — "
                        "run update_attic.py or hooks/install.py install --harness opencode"
                    )
                if not bridge_ok:
                    errors.append(
                        f"dangling stored bridge path '{stored_bridge}' — {_REINSTALL_HINT}"
                    )
                checks["config"] = bool(bridge_ok and v2_ok and copy_current)
                checks["identity"] = True
                identity_info = {
                    "shared_surface": False,
                    "stored_identities": ["opencode"],
                    "carried_identity": "opencode",
                    "canonical_shared_identity": None,
                    "api_version": 2 if v2_ok else 1,
                }
                if probe_client_loader:
                    client_loader_verified, loader_errs = _probe_opencode_client_loader(target_root)
                    checks["client_loader"] = client_loader_verified == "verified"
                    errors.extend(loader_errs)
        except Exception as exc:
            checks["config"] = False
            errors.append(f"unreadable OpenCode plugin in {cfg_path}: {exc}")
    else:
        try:
            text = cfg_path.read_text(encoding="utf-8")
            data = json.loads(text)
            stored_paths = _stored_dispatch_paths(data)
            if OWNER_MARKER not in text:
                checks["config"] = False
                errors.append(f"marker '{OWNER_MARKER}' absent from {cfg_path}")
            else:
                cli_policy = _extract_cli_red_policy(text)
                # O2/D4 G1-C+B-lite + G2-B: parse-only config-shape depth —
                # stored dispatch paths must EXIST and stored args must match
                # the installer grammar; a dangling path FAILs honestly with
                # the re-install remediation (verify never repairs).
                shape_ok, shape_errors, stored_identities = _analyze_stored_shape(data, h)
                errors.extend(shape_errors)
                checks["config"] = shape_ok
                # O2/D4 G3-A+D-lite: additive identity disclosure — which
                # --harness identity/identities the config actually carries
                # (registration-side truth). Never touches the evaluation
                # logic; MIXED identities FAIL (double-execution surface).
                identities = sorted(set(stored_identities))
                checks["identity"] = len(identities) <= 1
                identity_info = {
                    "shared_surface": h in SHARED_IDENTITY_FAMILY,
                    "stored_identities": identities,
                    "carried_identity": identities[0] if len(identities) == 1 else None,
                    "canonical_shared_identity": (
                        CANONICAL_SHARED_IDENTITY if h in SHARED_IDENTITY_FAMILY else None
                    ),
                }
                if len(identities) > 1:
                    errors.append(
                        f"shared settings surface carries MIXED stored harness"
                        f" identities {identities} — double-execution risk; keep"
                        f" ONE identity ({_REINSTALL_HINT})"
                    )
        except Exception as exc:
            checks["config"] = False
            errors.append(f"invalid config JSON in {cfg_path}: {exc}")

    # A44-W1 (F3.2): configured-vs-verified runtime alignment. The probes run
    # _dispatch_script_path (book-local preferred); a config pointing
    # elsewhere validates a DIFFERENT file than the client executes. Disclosed
    # honestly and downgrading OVERALL — never ok: the functional checks may
    # all pass while the integration is still not fully ready.
    alignment: dict[str, Any] | None = None
    if h != "opencode":
        alignment = _runtime_alignment(target_root, stored_paths)
        if not alignment["aligned"]:
            errors.append(
                "configured dispatch path(s) "
                f"{alignment['misaligned']} differ from the verified local runtime "
                f"'{alignment['verified_local']}' — verify probes the local runtime; "
                "re-install (idempotent) to rebind the client config"
            )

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
            return _verify_result(h, cfg_path, has_attic, checks, errors, identity_info, client_loader_verified, trust_info, target_root, alignment=alignment, migration=migration_info)
        access_probe = evaluate_session_access(policy, harness=h, model=_PROBE_MODEL)
        if str(access_probe.get("decision")) != "allow":
            checks["access_policy"] = False
            errors.append(
                f"probe identity '{_PROBE_MODEL}' is not allowed for harness '{h}' "
                f"by the deployed access policy: {access_probe.get('reason')}"
                " — verify fails closed; live probes were not run"
            )
            return _verify_result(h, cfg_path, has_attic, checks, errors, identity_info, client_loader_verified, trust_info, target_root, alignment=alignment, migration=migration_info)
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
        # v1.4 A14 Phase-2 (C6, audit L48): the structured-permissionDecision
        # harnesses (antigravity/gemini/claude-code/zcode) ride rc=0 — the
        # decision JSON IS the contract; the decision-alongside-rc-2 harnesses
        # (copilot/cursor/codex — H24 territory, C6 untouched) keep 2.
        exp_rc5 = 0 if h in ("antigravity", "gemini", "claude-code", "zcode", "opencode") else 2
        exp_dec5 = "block" if h == "codex" else "deny"
        rc5, d5, err5 = _run_probe(dispatch_path, h, "pre-tool-use", bash_payload, probe_root)
        dec5 = _extract_decision_from_probe(h, d5 or {})
        checks["bash_git_push_block"] = rc5 == exp_rc5 and dec5 == exp_dec5
        if not checks["bash_git_push_block"]:
            errors.append(f"bash git push expected (rc={exp_rc5}, {exp_dec5!r}), got (rc={rc5}, {dec5!r}) {err5}")

    return _verify_result(h, cfg_path, has_attic, checks, errors, identity_info, client_loader_verified, trust_info, target_root, alignment=alignment, migration=migration_info)


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _global_opencode_plugin_path(config_dir: Path | None = None) -> Path:
    if config_dir is not None:
        return Path(config_dir).resolve() / "plugins" / "meta-pc-corp.js"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return (base / "opencode" / "plugins" / "meta-pc-corp.js").resolve()


def install_global_adapter(
    harness: str, *, config_dir: Path | None = None, red_policy: str = "ask"
) -> dict[str, object]:
    """Install the trust-gated global adapter for ``harness`` without touching any workspace (W1 #6)."""
    h = harness.strip().lower()
    if h != "opencode":
        raise ValueError(f"global adapter install is only defined for 'opencode', got {harness!r}")
    dest = _global_opencode_plugin_path(config_dir)
    if dest.is_file():
        existing = dest.read_text(encoding="utf-8")
        if f"_owner: {OWNER_MARKER}" not in existing:
            raise ValueError(f"refusing to overwrite foreign file without {OWNER_MARKER} marker: {dest}")
    template = _opencode_plugin_template(None)
    bridge = _opencode_bridge_path(None)
    rendered = _render_opencode_plugin(bridge, red_policy, template_path=template)
    atomic_write_text(dest, rendered)
    return {
        "status": "OK",
        "harness": h,
        "plugin_path": dest.as_posix(),
        "bridge_path": bridge.as_posix(),
        "trust_gated": True,
        "rc": 0,
    }


def uninstall_global_adapter(
    harness: str, *, config_dir: Path | None = None
) -> dict[str, object]:
    """Remove ONLY the meta-pc-corp global adapter, preserving user settings and foreign plugins (T18)."""
    h = harness.strip().lower()
    if h != "opencode":
        raise ValueError(f"global adapter uninstall is only defined for 'opencode', got {harness!r}")
    dest = _global_opencode_plugin_path(config_dir)
    if not dest.is_file():
        return {"status": "OK", "harness": h, "plugin_path": dest.as_posix(), "action": "absent", "rc": 0}
    text = dest.read_text(encoding="utf-8")
    if f"_owner: {OWNER_MARKER}" not in text:
        return {"status": "OK", "harness": h, "plugin_path": dest.as_posix(), "action": "preserved_foreign", "rc": 0}
    dest.unlink(missing_ok=True)
    return {"status": "OK", "harness": h, "plugin_path": dest.as_posix(), "action": "deleted", "rc": 0}


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Byte-exact atomic write (the rollback path): sibling temp + os.replace.

    Mirrors ``atomic_write_text``'s atomicity WITHOUT newline normalization —
    a restored config must equal its ORIGINAL BYTES exactly (report §6:
    «сохранить оригиналы ... атомарно обновить ... при ошибке восстановить
    уже затронутые конфиги»); the same helper shape already exists in
    apply_changes.py / curate_inbox.py.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(str(tmp_path), str(target))
    except BaseException:
        try:
            os.unlink(str(tmp_path))
        except OSError:
            pass
        raise


def _rewrite_owned_paths(data: Any, local_posix: str) -> int:
    """A45-W4: rebind OWNED command path tokens to the verified book-local runtime.

    Parse-only tokenization of the installer grammar (``BIN "PATH" --harness H
    --event E [--red-policy P]``); the stored text is NEVER executed. Only the
    dispatch path token inside managed records is replaced — interpreter
    words, flags, events, order, settings and every foreign entry stay
    byte-identical. Returns the number of rewrites.
    """
    count = 0

    def walk(node: Any) -> None:
        nonlocal count
        if isinstance(node, dict):
            if node.get("_owner") == OWNER_MARKER:
                for key in ("command", "bash", "powershell"):
                    text = node.get(key)
                    if isinstance(text, str):
                        try:
                            tokens = shlex.split(text, posix=False)
                        except ValueError:
                            continue
                        if len(tokens) >= 2:
                            path_token = tokens[1].strip("\"'")
                            if path_token and path_token != local_posix:
                                node[key] = text.replace(path_token, local_posix)
                                count += 1
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return count


def _migration_next_step(
    survey: dict[str, Any], *, duplicate: bool, target: Path
) -> str | None:
    """ONE applicable next step (restore-first > adapter duplication > survey)."""
    if any(
        h.get("restore_first") for h in (survey.get("harnesses") or {}).values()
    ):
        return (
            "book-local runtime missing or uncompilable — canonical restore first: "
            f"python .attic/scripts/repair_attic.py --target {target.as_posix()}, then "
            "re-install hooks idempotently (hooks/install.py install --target "
            f"{target.as_posix()} --harness <harness>); never rebind to an unverified file"
        )
    if duplicate:
        return (
            "adapter duplication detected — quarantine runs ONLY via the SEPARATE "
            "consent mechanism: python scripts/update_attic.py apply --target "
            f"{target.as_posix()} --migrate-adapters (its own confirmation; "
            "migrate-hooks never runs both under one implicit permission)"
        )
    return survey.get("next_step")


def migrate_hooks(
    target_root: Path,
    *,
    apply: bool = False,
    client_config_dir: Path | None = None,
) -> dict[str, object]:
    """A45-W4 (report §6): safe dry-run + confirmable migration of MANAGED hook records.

    Default (``apply=False``) is REPORT-ONLY — nothing changes. ``apply=True``
    is the separate explicit approval: the originals of every affected config
    are saved FIRST under ``.attic/runtime/`` (excluded from Git and Hive),
    the OWNED records are re-pointed at the verified book-local runtime with
    an atomic write per config, the result is verified by a fresh survey, and
    any error restores the already-affected configs (``ROLLED_BACK``).
    Foreign hooks, order, settings, interpreter and red_policy are preserved;
    missing clients are never installed; restore-first and ambiguous configs
    are never rebound. The local+global adapter duplication stays the SEPARATE
    consent-gated mechanism (``update_attic.py apply --migrate-adapters``) —
    never run under this migration's implicit permission. The whole config
    text is never printed (paths, counters and classifications only).
    """
    target_res = Path(target_root).resolve()
    if not (target_res / ".attic").is_dir():
        return {
            "status": "ERROR",
            "reason": f"target is not an attic workspace: {target_res}",
            "rc": 2,
        }
    survey = survey_hook_migration(target_res, client_config_dir=client_config_dir)
    if not apply:
        return {
            "status": "OK",
            "dry_run": True,
            "applied": False,
            "changed_configs": [],
            "backup_dir": None,
            "records": [],
            "records_total": 0,
            "restored": False,
            "skipped": [],
            "survey": survey,
            "next_step": survey.get("next_step"),
            "rc": 0,
        }

    harnesses: dict[str, Any] = survey.get("harnesses") or {}
    local_dispatch = target_res / ".attic" / "hooks" / "dispatch.py"
    local_posix = local_dispatch.resolve().as_posix()
    planned: dict[str, dict[str, Any]] = {}
    skipped: list[dict[str, Any]] = []
    for hname in sorted(harnesses):
        h = harnesses[hname]
        cfg = h.get("config")
        if not cfg or h.get("state") == "client_absent":
            continue
        if h.get("restore_first"):
            skipped.append({
                "harness": hname,
                "config": cfg,
                "reason": (
                    "book-local runtime missing or uncompilable — canonical restore"
                    " first; never rebind to an unverified file"
                ),
            })
            continue
        if h.get("operator_decision") or h.get("state") == "mixed_config":
            skipped.append({
                "harness": hname,
                "config": cfg,
                "reason": (
                    "ambiguous managed records (conflicting targets or unparseable"
                    " grammar) — left to the operator"
                ),
            })
            continue
        if h.get("state") not in ("old_package_binding", "missing_path"):
            continue
        cfg_key = Path(cfg).resolve().as_posix()
        plan = planned.setdefault(cfg_key, {"config": cfg, "records": {}})
        for rec in h.get("managed_records") or []:
            if rec.get("parseable") and rec.get("path") and rec["path"] != local_posix:
                plan["records"][rec["path"]] = {
                    "identity": rec.get("identity"),
                    "event": rec.get("event"),
                    "new_path": local_posix,
                }
    planned = {k: v for k, v in planned.items() if v["records"]}

    adapters = survey.get("adapters") or {}
    duplicate = adapters.get("duplicate_verdict") == "DUPLICATE"

    if not planned:
        return {
            "status": "OK",
            "dry_run": False,
            "applied": True,
            "changed_configs": [],
            "backup_dir": None,
            "records": [],
            "records_total": 0,
            "restored": False,
            "skipped": skipped,
            "survey": survey,
            "next_step": _migration_next_step(survey, duplicate=duplicate, target=target_res),
            "rc": 0,
        }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = target_res / ".attic" / "runtime" / f"hook-migration-backup-{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    written: list[tuple[Path, bytes]] = []
    records_out: list[dict[str, Any]] = []
    changed: list[str] = []
    try:
        for cfg_posix in sorted(planned):
            plan = planned[cfg_posix]
            cfg = Path(cfg_posix)
            original_bytes = cfg.read_bytes()
            rel = cfg.relative_to(target_res).as_posix()
            backup_name = rel.lstrip(".").replace("/", "-").replace(".", "-")
            # Originals saved FIRST, BYTE-EXACT (backups live under
            # .attic/runtime/ — gitignored and outside the Hive export
            # surface; the config may hold private settings).
            (backup_dir / backup_name).write_bytes(original_bytes)
            data = json.loads(original_bytes.decode("utf-8"))
            rewrites = _rewrite_owned_paths(data, local_posix)
            atomic_write_text(cfg, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            written.append((cfg, original_bytes))
            changed.append(cfg.as_posix())
            for old_path, rec in sorted(plan["records"].items()):
                records_out.append({
                    "config": cfg.as_posix(),
                    "identity": rec["identity"],
                    "event": rec["event"],
                    "old_path": old_path,
                    "new_path": rec["new_path"],
                    "rewritten": rewrites > 0,
                })
    except OSError as exc:
        restored = False
        for wcfg, wbytes in written:
            try:
                _atomic_write_bytes(wcfg, wbytes)
                restored = True
            except OSError:
                pass
        return {
            "status": "ROLLED_BACK",
            "dry_run": False,
            "applied": False,
            "restored": restored,
            "changed_configs": [],
            "backup_dir": backup_dir.as_posix(),
            "records": [],
            "records_total": 0,
            "skipped": skipped,
            "survey": survey,
            "reason": (
                f"migration failed mid-apply: {exc}"
                + (
                    "; affected configs restored from the saved originals"
                    if restored
                    else "; RESTORE FAILED — operator intervention required, originals preserved in the backup dir"
                )
            ),
            "next_step": None,
            "rc": 1,
        }

    after = survey_hook_migration(target_res, client_config_dir=client_config_dir)
    remaining_rebindable = any(
        h.get("state") in ("old_package_binding", "missing_path")
        and not h.get("restore_first")
        and not h.get("operator_decision")
        for h in (after.get("harnesses") or {}).values()
    )
    return {
        "status": "OK",
        "dry_run": False,
        "applied": True,
        "changed_configs": changed,
        "backup_dir": backup_dir.as_posix(),
        "records": records_out,
        "records_total": len(records_out),
        "restored": False,
        "skipped": skipped,
        "verified": not remaining_rebindable,
        "survey": survey,
        "next_step": _migration_next_step(after, duplicate=duplicate, target=target_res),
        "rc": 0,
    }


def _print_migration_human(res: dict[str, Any]) -> None:
    mode = (
        "DRY-RUN (report-only)"
        if res.get("dry_run")
        else ("APPLIED" if res.get("applied") else str(res.get("status")))
    )
    print(
        f"[MIGRATE-HOOKS] mode={mode} status={res.get('status')} "
        f"records={res.get('records_total', 0)}"
    )
    for cfg in res.get("changed_configs") or []:
        print(f"  - changed: {cfg}")
    for item in res.get("skipped") or []:
        print(f"  ! skipped {item.get('harness')}: {item.get('reason')}")
    if res.get("backup_dir"):
        print(f"  backups: {res['backup_dir']}")
    if res.get("next_step"):
        print(f"  next: {res['next_step']}")
    if res.get("reason"):
        sys.stderr.write(f"[MIGRATE-HOOKS-{res.get('status')}] {res['reason']}\n")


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
    p_ver = sub.add_parser("verify", help="Verify installed hooks and run dry-run probes")
    _add_common(p_ver)
    p_ver.add_argument(
        "--probe-opencode-loader",
        action="store_true",
        help="Run an isolated live `opencode debug agents` loader check for OpenCode (never modifies user profile)",
    )
    _add_common(sub.add_parser("uninstall", help="Uninstall meta-pc-corp hooks"))

    p_ig = sub.add_parser("install-global", help="Install global trust-gated adapter (OpenCode)")
    p_ig.add_argument("--harness", required=True, choices=["opencode"])
    p_ig.add_argument("--config-dir", default=None, help="Override OpenCode config directory")
    p_ig.add_argument("--red-policy", default="ask", choices=RED_POLICIES)
    p_ig.add_argument("--json", action="store_true", help="Emit JSON output")

    p_ug = sub.add_parser("uninstall-global", help="Uninstall global adapter without touching foreign files")
    p_ug.add_argument("--harness", required=True, choices=["opencode"])
    p_ug.add_argument("--config-dir", default=None, help="Override OpenCode config directory")
    p_ug.add_argument("--json", action="store_true", help="Emit JSON output")

    p_dt = sub.add_parser("detect", help="Read-only detection of already-installed local and global adapters")
    p_dt.add_argument("--target", default=None, help="Optional target workspace directory to inspect")
    p_dt.add_argument("--config-dir", default=None, help="Override OpenCode config directory")
    p_dt.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mig = sub.add_parser(
        "migrate-hooks",
        help="Safe dry-run + confirmable migration of managed hook records (A45-W4)",
    )
    p_mig.add_argument("--target", required=True, help="Attic workspace root")
    p_mig.add_argument(
        "--dry-run",
        action="store_true",
        help="Report-only (the default behavior; nothing changes)",
    )
    p_mig.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Separate explicit approval: rebind managed records to the verified"
            " book-local runtime (originals saved under .attic/runtime/, excluded"
            " from Git and Hive; affected configs restored on error)"
        ),
    )
    p_mig.add_argument(
        "--client-config-dir",
        default=None,
        help="Override the OpenCode global config dir (read-only survey scope)",
    )
    p_mig.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)

    if args.command == "detect":
        res = detect_installed_adapters(
            Path(args.target) if args.target else None,
            client_config_dir=Path(args.config_dir) if args.config_dir else None,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            found = res["detected_harnesses"] or ["none"]
            print(
                f"[DETECT] supported={','.join(res['supported_harnesses'])} "
                f"detected={','.join(found)} active_opencode={res['active_opencode']}"
            )
            for item in res["detected_adapters"]:
                print(
                    f"  - {item['harness']} ({item['scope']}) managed={item['managed_by_meta_pc_corp']} "
                    f"path={item['path']}"
                )
            for mismatch in res["identity_mismatches"]:
                print(f"  ! mismatch: {mismatch}")
        return 0

    if args.command == "migrate-hooks":
        if args.dry_run and args.apply:
            res: dict[str, Any] = {
                "status": "ERROR",
                "reason": "--dry-run and --apply are mutually exclusive (one plan, one approval semantics)",
                "rc": 2,
            }
        else:
            res = migrate_hooks(
                Path(args.target),
                apply=bool(args.apply),
                client_config_dir=Path(args.client_config_dir) if args.client_config_dir else None,
            )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            _print_migration_human(res)
        return int(res.get("rc", 0))

    if args.command == "install-global":
        try:
            res = install_global_adapter(
                args.harness,
                config_dir=Path(args.config_dir) if args.config_dir else None,
                red_policy=args.red_policy,
            )
        except (OSError, ValueError) as exc:
            if args.json:
                print(json.dumps({"status": "ERROR", "error": str(exc), "rc": 2}, indent=2))
            else:
                sys.stderr.write(f"[INSTALL-GLOBAL-ERROR] {exc}\n")
            return 2
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"[OK] Installed global {OWNER_MARKER} adapter for {args.harness} -> {res['plugin_path']}")
        return 0

    if args.command == "uninstall-global":
        try:
            res = uninstall_global_adapter(
                args.harness,
                config_dir=Path(args.config_dir) if args.config_dir else None,
            )
        except (OSError, ValueError) as exc:
            if args.json:
                print(json.dumps({"status": "ERROR", "error": str(exc), "rc": 2}, indent=2))
            else:
                sys.stderr.write(f"[UNINSTALL-GLOBAL-ERROR] {exc}\n")
            return 2
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"[OK] {args.harness} global adapter: {res['action']} ({res['plugin_path']})")
        return 0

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
    probe_oc = bool(getattr(args, "probe_opencode_loader", False))
    results = {
        h: verify_harness(target_root, h, probe_client_loader=(probe_oc and h == "opencode"))
        for h in targets
    }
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
