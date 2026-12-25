#!/usr/bin/env python3
"""Managed access-policy editor with syntax validation, preview, and rollback (W5 P1).

Replaces ad-hoc ``sed`` / manual editing of ``policies/access.md`` (which can
easily corrupt inline arrays with stray brackets or syntax errors):

- ``show``: read-only inspection of ``policies/access.md`` and its syntax health.
- ``plan``: read-only dry-run generating a structured change plan with unified
  diff, syntax & semantic re-parse verification, optional session verification,
  and a deterministic ``plan_hash``. Refuses bare wildcards (``*``) and unknown
  harnesses fail-closed.
- ``apply``: applies a verified plan under ``workspace_lock`` and Write Policy
  (per-call ``--confirm-write``), re-verifying ``before_sha256`` and
  ``plan_hash``, saving a backup snapshot in ``.attic/runtime/policy-backups/``,
  writing atomically, and rolling back automatically if post-write validation
  ever fails.
- ``rollback``: restores ``policies/access.md`` from a saved backup snapshot
  under ``workspace_lock`` and Write Policy, verifying syntax before and after.

Zero external dependencies: Python 3.10+ stdlib only.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import difflib
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
        utc_now_iso,
    )
    from scripts._delivery import SUPPORTED_ADAPTER_HARNESSES
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.check_access import (
        VALID_GIT_REMOTE_POLICIES,
        VALID_PUSH_POLICIES,
        VALID_UNKNOWN_MODEL_POLICIES,
        evaluate_session_access,
        parse_access_policy,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
        utc_now_iso,
    )
    from scripts._delivery import SUPPORTED_ADAPTER_HARNESSES
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.check_access import (
        VALID_GIT_REMOTE_POLICIES,
        VALID_PUSH_POLICIES,
        VALID_UNKNOWN_MODEL_POLICIES,
        evaluate_session_access,
        parse_access_policy,
    )

ACCESS_POLICY_RELPATH = "policies/access.md"
BACKUP_DIR_RELPATH = f"{ATTIC_DIR}/runtime/policy-backups"
KNOWN_HARNESSES = frozenset(SUPPORTED_ADAPTER_HARNESSES)
_LIST_FIELDS = (
    "allowed_harnesses",
    "allowed_models",
    "allowed_endpoints",
    "allowed_git_remotes",
)
_SAFE_UNQUOTED_RE = re.compile(r"^[A-Za-z0-9_./:*@-]+$")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _format_yaml_item(item: str) -> str:
    if _SAFE_UNQUOTED_RE.match(item) and not item.startswith(("-", "@")):
        return item
    return json.dumps(item, ensure_ascii=False)


def _format_inline_list(items: list[str]) -> str:
    return "[" + ", ".join(_format_yaml_item(x) for x in items) + "]"


def validate_access_policy_text(text: str) -> list[str]:
    """Strict syntax + semantic check of ``policies/access.md`` content.

    Catches corrupt edits such as stray brackets left by ``sed`` (e.g.
    ``allowed_models: [local/*, custom/model]]``), duplicate keys, unclosed
    frontmatter, or invalid field values.
    """
    errors: list[str] = []
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    if not lines or lines[0].strip() != "---":
        return ["missing opening '---' YAML frontmatter delimiter"]

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return ["missing closing '---' YAML frontmatter delimiter"]

    seen_keys: set[str] = set()
    for line_no, raw_line in enumerate(lines[1:end_idx], start=2):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("- "):
            continue
        if ":" not in raw_line:
            errors.append(f"line {line_no}: malformed frontmatter line (missing ':')")
            continue
        key, rest = raw_line.split(":", 1)
        key = key.strip()
        if key in seen_keys:
            errors.append(f"line {line_no}: duplicate frontmatter key {key!r}")
        seen_keys.add(key)

        val = rest.strip()
        if key in _LIST_FIELDS and val:
            if val.startswith("[") or val.endswith("]"):
                if not (val.startswith("[") and val.endswith("]")):
                    errors.append(f"line {line_no}: unbalanced brackets in {key!r}")
                else:
                    # Detect double/nested brackets like '[a, b]]' from broken sed
                    depth = 0
                    in_s = False
                    in_d = False
                    esc = False
                    for pos, ch in enumerate(val):
                        if esc:
                            esc = False
                            continue
                        if ch == "\\" and in_d:
                            esc = True
                            continue
                        if ch == "'" and not in_d:
                            in_s = not in_s
                        elif ch == '"' and not in_s:
                            in_d = not in_d
                        elif not in_s and not in_d:
                            if ch == "[":
                                depth += 1
                                if depth > 1:
                                    errors.append(
                                        f"line {line_no}: unexpected nested '[' in {key!r} (possible broken sed edit)"
                                    )
                                    break
                            elif ch == "]":
                                depth -= 1
                                if depth < 0 or (depth == 0 and pos != len(val) - 1):
                                    trailing = val[pos + 1 :].strip()
                                    if trailing and not trailing.startswith("#"):
                                        errors.append(
                                            f"line {line_no}: stray bracket or trailing token in {key!r} "
                                            "(possible broken sed edit)"
                                        )
                                        break
                    if in_s or in_d:
                        errors.append(f"line {line_no}: unclosed quote in {key!r}")
                    if depth != 0:
                        errors.append(f"line {line_no}: unbalanced brackets in {key!r}")

    # Run canonical parser via a temp file so parse_access_policy rules stay single-source
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
        tf.write(norm)
        tmp_path = Path(tf.name)
    try:
        parsed = parse_access_policy(tmp_path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

    if parsed.parse_error:
        errors.append(parsed.parse_error)
    else:
        for field_name, values in (
            ("allowed_harnesses", parsed.allowed_harnesses),
            ("allowed_models", parsed.allowed_models),
            ("allowed_endpoints", parsed.allowed_endpoints),
            ("allowed_git_remotes", parsed.allowed_git_remotes),
        ):
            for v in values:
                if "[" in v or "]" in v or "\n" in v:
                    errors.append(
                        f"field {field_name!r} contains corrupt bracket/newline token: {v!r}"
                    )
    return errors


def render_access_policy_text(
    original_text: str,
    *,
    allowed_harnesses: list[str],
    allowed_models: list[str],
    unknown_model_policy: str,
    allowed_endpoints: list[str],
    git_remote_policy: str,
    allowed_git_remotes: list[str],
    push_policy: str,
) -> str:
    """Re-render ``policies/access.md`` frontmatter cleanly while preserving markdown body & comments."""
    norm = original_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("policies/access.md has no opening YAML frontmatter")
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError("policies/access.md has no closing YAML frontmatter")

    comment_lines = [l for l in lines[1:end_idx] if l.strip().startswith("#")]
    body = "\n".join(lines[end_idx + 1 :])

    header: list[str] = ["---"]
    header.extend(comment_lines)
    header.extend(
        [
            f"allowed_harnesses: {_format_inline_list(allowed_harnesses)}",
            f"allowed_models: {_format_inline_list(allowed_models)}",
            f"unknown_model_policy: {unknown_model_policy}",
            f"allowed_endpoints: {_format_inline_list(allowed_endpoints)}",
            f"git_remote_policy: {git_remote_policy}",
            f"allowed_git_remotes: {_format_inline_list(allowed_git_remotes)}",
            f"push_policy: {push_policy}",
            "---",
        ]
    )
    rendered = "\n".join(header) + "\n" + body
    if not rendered.endswith("\n"):
        rendered += "\n"
    return rendered


def show_access_policy(root: Path) -> dict[str, Any]:
    """Read-only summary and syntax health of ``policies/access.md``."""
    root_res = Path(root).resolve()
    policy_path = root_res / ACCESS_POLICY_RELPATH
    if not policy_path.is_file():
        return {
            "status": "ERROR",
            "root": root_res.as_posix(),
            "policy_path": ACCESS_POLICY_RELPATH,
            "error": f"missing {ACCESS_POLICY_RELPATH}",
            "rc": 2,
        }
    text = policy_path.read_text(encoding="utf-8")
    syntax_errors = validate_access_policy_text(text)
    parsed = parse_access_policy(policy_path)
    return {
        "status": "OK" if not syntax_errors and parsed.parse_error is None else "INVALID_POLICY",
        "root": root_res.as_posix(),
        "policy_path": ACCESS_POLICY_RELPATH,
        "sha256": _sha256_text(text),
        "valid": not syntax_errors and parsed.parse_error is None,
        "syntax_errors": syntax_errors,
        "policy": {
            "allowed_harnesses": list(parsed.allowed_harnesses),
            "allowed_models": list(parsed.allowed_models),
            "unknown_model_policy": parsed.unknown_model_policy,
            "allowed_endpoints": list(parsed.allowed_endpoints),
            "git_remote_policy": parsed.git_remote_policy,
            "allowed_git_remotes": list(parsed.allowed_git_remotes),
            "push_policy": parsed.push_policy,
        },
        "rc": 0 if not syntax_errors and parsed.parse_error is None else 1,
    }


def _clean_token(raw: str, field_name: str) -> str:
    val = str(raw).strip()
    if not val:
        raise ValueError(f"{field_name} value cannot be empty")
    if any(ch in val for ch in ("\n", "\r", "[", "]")):
        raise ValueError(f"{field_name} value contains forbidden syntax characters: {val!r}")
    return val


def plan_access_policy_update(
    root: Path,
    *,
    add_models: list[str] | None = None,
    remove_models: list[str] | None = None,
    add_endpoints: list[str] | None = None,
    remove_endpoints: list[str] | None = None,
    add_harnesses: list[str] | None = None,
    remove_harnesses: list[str] | None = None,
    set_unknown_model_policy: str | None = None,
    verify_model: str | None = None,
    verify_harness: str | None = None,
    verify_endpoint: str | None = None,
) -> dict[str, Any]:
    """Read-only plan for updating ``policies/access.md`` with diff, syntax check, and plan hash."""
    root_res = Path(root).resolve()
    policy_path = root_res / ACCESS_POLICY_RELPATH
    if not policy_path.is_file():
        return {
            "status": "ERROR",
            "root": root_res.as_posix(),
            "error": f"missing {ACCESS_POLICY_RELPATH}",
            "rc": 2,
        }
    before_text = policy_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    before_errors = validate_access_policy_text(before_text)
    if before_errors:
        return {
            "status": "REFUSED_INVALID_POLICY",
            "root": root_res.as_posix(),
            "policy_path": ACCESS_POLICY_RELPATH,
            "syntax_errors": before_errors,
            "reason": (
                "current policies/access.md has syntax/semantic errors — "
                "refusing automatic patch until repaired or restored from backup"
            ),
            "rc": 1,
        }

    cur = parse_access_policy(policy_path)
    harnesses = list(cur.allowed_harnesses)
    models = list(cur.allowed_models)
    endpoints = list(cur.allowed_endpoints)
    ump = cur.unknown_model_policy

    # Validate & apply model changes (bare '*' always refused fail-closed)
    for raw in add_models or []:
        try:
            tok = _clean_token(raw, "model")
        except ValueError as exc:
            return {"status": "REFUSED_INVALID_VALUE", "reason": str(exc), "rc": 1}
        if tok == "*":
            return {
                "status": "REFUSED_WILDCARD",
                "reason": "bare wildcard '*' in allowed_models is refused fail-closed",
                "rc": 1,
            }
        if tok not in models:
            models.append(tok)

    for raw in remove_models or []:
        tok = str(raw).strip()
        models = [m for m in models if m != tok]

    # Validate & apply endpoint changes (bare '*' always refused fail-closed)
    for raw in add_endpoints or []:
        try:
            tok = _clean_token(raw, "endpoint")
        except ValueError as exc:
            return {"status": "REFUSED_INVALID_VALUE", "reason": str(exc), "rc": 1}
        if tok == "*":
            return {
                "status": "REFUSED_WILDCARD",
                "reason": "bare wildcard '*' in allowed_endpoints is refused fail-closed",
                "rc": 1,
            }
        if tok not in endpoints:
            endpoints.append(tok)

    for raw in remove_endpoints or []:
        tok = str(raw).strip()
        endpoints = [e for e in endpoints if e != tok]

    # Validate & apply harness changes
    for raw in add_harnesses or []:
        try:
            tok = _clean_token(raw, "harness").lower()
        except ValueError as exc:
            return {"status": "REFUSED_INVALID_VALUE", "reason": str(exc), "rc": 1}
        if tok == "*" or tok not in KNOWN_HARNESSES:
            return {
                "status": "REFUSED_UNKNOWN_HARNESS",
                "reason": (
                    f"unknown or wildcard harness {tok!r} "
                    f"(supported: {', '.join(sorted(KNOWN_HARNESSES))})"
                ),
                "rc": 1,
            }
        if tok not in harnesses:
            harnesses.append(tok)

    for raw in remove_harnesses or []:
        tok = str(raw).strip().lower()
        harnesses = [h for h in harnesses if h.strip().lower() != tok]

    if set_unknown_model_policy is not None:
        cand = set_unknown_model_policy.strip().lower()
        if cand not in VALID_UNKNOWN_MODEL_POLICIES:
            return {
                "status": "REFUSED_INVALID_VALUE",
                "reason": f"unknown_model_policy must be one of {sorted(VALID_UNKNOWN_MODEL_POLICIES)}",
                "rc": 1,
            }
        ump = cand

    if not harnesses:
        return {
            "status": "REFUSED_EMPTY_HARNESSES",
            "reason": "allowed_harnesses cannot be empty",
            "rc": 1,
        }

    after_text = render_access_policy_text(
        before_text,
        allowed_harnesses=harnesses,
        allowed_models=models,
        unknown_model_policy=ump,
        allowed_endpoints=endpoints,
        git_remote_policy=cur.git_remote_policy,
        allowed_git_remotes=list(cur.allowed_git_remotes),
        push_policy=cur.push_policy,
    )
    after_errors = validate_access_policy_text(after_text)
    if after_errors:
        return {
            "status": "ERROR",
            "reason": "rendered policies/access.md failed syntax verification",
            "syntax_errors": after_errors,
            "rc": 2,
        }

    before_sha = _sha256_text(before_text)
    after_sha = _sha256_text(after_text)

    # Optional verification of a target session against the preview policy
    verification: dict[str, Any] | None = None
    if verify_model is not None or verify_harness is not None or verify_endpoint is not None:
        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
            tf.write(after_text)
            tmp_p = Path(tf.name)
        try:
            preview_pol = parse_access_policy(tmp_p)
            ev = evaluate_session_access(
                preview_pol,
                harness=verify_harness,
                model=verify_model,
                endpoint=verify_endpoint,
            )
            verification = {
                "harness": verify_harness,
                "model": verify_model,
                "endpoint": verify_endpoint,
                "decision": ev.get("decision"),
                "reason": ev.get("reason"),
            }
        finally:
            try:
                tmp_p.unlink(missing_ok=True)
            except OSError:
                pass

    diff_lines = list(
        difflib.unified_diff(
            before_text.splitlines(keepends=True),
            after_text.splitlines(keepends=True),
            fromfile=f"a/{ACCESS_POLICY_RELPATH}",
            tofile=f"b/{ACCESS_POLICY_RELPATH}",
        )
    )
    diff_text = "".join(diff_lines)

    if before_sha == after_sha:
        return {
            "status": "NO_CHANGES",
            "schema_version": SCHEMA_VERSION,
            "root": root_res.as_posix(),
            "policy_path": ACCESS_POLICY_RELPATH,
            "before_sha256": before_sha,
            "after_sha256": after_sha,
            "diff": "",
            "verification": verification,
            "rc": 0,
        }

    plan_core = {
        "schema_version": SCHEMA_VERSION,
        "policy_path": ACCESS_POLICY_RELPATH,
        "before_sha256": before_sha,
        "after_sha256": after_sha,
        "after_content": after_text,
    }
    plan_hash = hashlib.sha256(
        json.dumps(plan_core, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return {
        "status": "PLANNED",
        "schema_version": SCHEMA_VERSION,
        "generated_at": utc_now_iso(),
        "root": root_res.as_posix(),
        "policy_path": ACCESS_POLICY_RELPATH,
        "before_sha256": before_sha,
        "after_sha256": after_sha,
        "plan_hash": plan_hash,
        "diff": diff_text,
        "preview_policy": {
            "allowed_harnesses": harnesses,
            "allowed_models": models,
            "unknown_model_policy": ump,
            "allowed_endpoints": endpoints,
            "git_remote_policy": cur.git_remote_policy,
            "allowed_git_remotes": list(cur.allowed_git_remotes),
            "push_policy": cur.push_policy,
        },
        "after_content": after_text,
        "verification": verification,
        "rc": 0,
    }


def apply_access_policy_plan(
    root: Path,
    plan: dict[str, Any],
    *,
    confirm_hash: str,
    confirm_write: bool = False,
) -> dict[str, Any]:
    """Apply a verified ``plan`` to ``policies/access.md`` atomically with backup and rollback."""
    root_res = Path(root).resolve()
    policy_path = root_res / ACCESS_POLICY_RELPATH
    if not policy_path.is_file():
        return {"status": "ERROR", "reason": f"missing {ACCESS_POLICY_RELPATH}", "rc": 2}

    auth = authorize_write(root_res, confirm=bool(confirm_write))
    if not auth["allowed"]:
        refusal = dict(auth["refusal"] or {})
        refusal["rc"] = 1
        return refusal

    after_content = plan.get("after_content")
    before_sha_expected = plan.get("before_sha256")
    after_sha_expected = plan.get("after_sha256")
    recorded_hash = plan.get("plan_hash")
    if (
        not isinstance(after_content, str)
        or not isinstance(before_sha_expected, str)
        or not isinstance(after_sha_expected, str)
        or not isinstance(recorded_hash, str)
    ):
        return {"status": "REFUSED_INVALID_PLAN", "reason": "plan is missing required fields", "rc": 1}

    plan_core = {
        "schema_version": plan.get("schema_version", SCHEMA_VERSION),
        "policy_path": ACCESS_POLICY_RELPATH,
        "before_sha256": before_sha_expected,
        "after_sha256": after_sha_expected,
        "after_content": after_content,
    }
    recomputed_hash = hashlib.sha256(
        json.dumps(plan_core, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    if recomputed_hash != recorded_hash or confirm_hash.strip() != recomputed_hash:
        return {
            "status": "REFUSED_HASH_MISMATCH",
            "reason": "plan_hash or --confirm-hash mismatch — refusing unverified Red-Zone policy edit",
            "expected_hash": recomputed_hash,
            "rc": 1,
        }

    syntax_errors = validate_access_policy_text(after_content)
    if syntax_errors or _sha256_text(after_content) != after_sha_expected:
        return {
            "status": "REFUSED_INVALID_PLAN",
            "reason": "planned policies/access.md failed syntax or hash verification",
            "syntax_errors": syntax_errors,
            "rc": 1,
        }

    with attic_lock(root_res):
        current_text = policy_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        current_sha = _sha256_text(current_text)
        if current_sha != before_sha_expected:
            return {
                "status": "REFUSED_STALE_PLAN",
                "reason": (
                    "policies/access.md changed since the plan was created — "
                    "re-run 'manage_policy.py plan' to preview fresh diff"
                ),
                "expected_before_sha256": before_sha_expected,
                "actual_before_sha256": current_sha,
                "rc": 1,
            }

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_dir = root_res / BACKUP_DIR_RELPATH
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_name = f"access-{stamp}-{recomputed_hash[:8]}.md"
        backup_path = backup_dir / backup_name
        atomic_write_text(backup_path, current_text)
        backup_rel = normalize_relpath(backup_path, root_res)

        try:
            atomic_write_text(policy_path, after_content)
            post_text = policy_path.read_text(encoding="utf-8")
            post_errors = validate_access_policy_text(post_text)
            if post_errors:
                raise ValueError("; ".join(post_errors))
        except Exception as exc:  # noqa: BLE001 — fail-closed automatic rollback
            atomic_write_text(policy_path, current_text)
            return {
                "status": "ROLLED_BACK",
                "reason": f"post-write validation failed ({exc}); restored previous policies/access.md",
                "backup_path": backup_rel,
                "rc": 1,
            }

    return {
        "status": "APPLIED",
        "root": root_res.as_posix(),
        "policy_path": ACCESS_POLICY_RELPATH,
        "backup_path": backup_rel,
        "before_sha256": before_sha_expected,
        "after_sha256": after_sha_expected,
        "plan_hash": recomputed_hash,
        "diff": plan.get("diff", ""),
        **write_log_fragment(auth),
        "rc": 0,
    }


def rollback_access_policy(
    root: Path,
    backup: Path,
    *,
    confirm_write: bool = False,
) -> dict[str, Any]:
    """Restore ``policies/access.md`` from a backup snapshot with syntax verification."""
    root_res = Path(root).resolve()
    policy_path = root_res / ACCESS_POLICY_RELPATH
    backup_path = Path(backup)
    if not backup_path.is_absolute():
        candidate = (root_res / backup_path).resolve()
        backup_path = candidate if candidate.is_file() else backup_path.resolve()
    else:
        backup_path = backup_path.resolve()

    if not backup_path.is_file():
        return {
            "status": "ERROR",
            "reason": f"backup file not found: {backup_path.as_posix()}",
            "rc": 2,
        }

    auth = authorize_write(root_res, confirm=bool(confirm_write))
    if not auth["allowed"]:
        refusal = dict(auth["refusal"] or {})
        refusal["rc"] = 1
        return refusal

    backup_text = backup_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    syntax_errors = validate_access_policy_text(backup_text)
    if syntax_errors:
        return {
            "status": "REFUSED_INVALID_BACKUP",
            "reason": "backup file fails policies/access.md syntax validation",
            "syntax_errors": syntax_errors,
            "rc": 1,
        }

    with attic_lock(root_res):
        before_sha = (
            _sha256_text(policy_path.read_text(encoding="utf-8"))
            if policy_path.is_file()
            else None
        )
        atomic_write_text(policy_path, backup_text)
        restored_sha = _sha256_text(policy_path.read_text(encoding="utf-8"))

    return {
        "status": "RESTORED",
        "root": root_res.as_posix(),
        "policy_path": ACCESS_POLICY_RELPATH,
        "backup_path": backup_path.as_posix(),
        "before_sha256": before_sha,
        "restored_sha256": restored_sha,
        **write_log_fragment(auth),
        "rc": 0,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        prog="manage_policy",
        description="Safe syntax-checked manager for policies/access.md (show / plan / apply / rollback).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_show = sub.add_parser("show", help="Inspect policies/access.md and validate syntax (read-only)")
    p_show.add_argument("--root", default=".", help="Attic workspace root (default: .)")
    p_show.add_argument("--json", action="store_true", help="Emit JSON output")

    p_plan = sub.add_parser("plan", help="Preview access policy changes and emit plan_hash (read-only)")
    p_plan.add_argument("--root", default=".", help="Attic workspace root (default: .)")
    p_plan.add_argument("--add-model", action="append", default=None, help="Add model pattern (repeatable; bare '*' refused)")
    p_plan.add_argument("--remove-model", action="append", default=None, help="Remove model pattern (repeatable)")
    p_plan.add_argument("--add-endpoint", action="append", default=None, help="Add endpoint pattern (repeatable; bare '*' refused)")
    p_plan.add_argument("--remove-endpoint", action="append", default=None, help="Remove endpoint pattern (repeatable)")
    p_plan.add_argument("--add-harness", action="append", default=None, help="Add supported harness (repeatable)")
    p_plan.add_argument("--remove-harness", action="append", default=None, help="Remove harness (repeatable)")
    p_plan.add_argument("--set-unknown-model-policy", default=None, choices=("warn", "deny"))
    p_plan.add_argument("--verify-model", default=None, help="Check a model against the planned policy")
    p_plan.add_argument("--verify-harness", default=None, help="Check a harness against the planned policy")
    p_plan.add_argument("--verify-endpoint", default=None, help="Check an endpoint against the planned policy")
    p_plan.add_argument("--out", default=None, help="Write the plan JSON to this file (outside Red Zone)")
    p_plan.add_argument("--json", action="store_true", help="Emit JSON output")

    p_apply = sub.add_parser("apply", help="Apply a verified policy plan with backup and rollback")
    p_apply.add_argument("--root", default=".", help="Attic workspace root (default: .)")
    p_apply.add_argument("--plan", required=True, help="Path to plan JSON produced by 'manage_policy plan --out'")
    p_apply.add_argument("--confirm-hash", required=True, help="plan_hash printed by 'manage_policy plan'")
    p_apply.add_argument("--confirm-write", action="store_true", help="Explicit per-call Write-Policy authorization")
    p_apply.add_argument("--json", action="store_true", help="Emit JSON output")

    p_rb = sub.add_parser("rollback", help="Restore policies/access.md from a saved backup snapshot")
    p_rb.add_argument("--root", default=".", help="Attic workspace root (default: .)")
    p_rb.add_argument("--backup", required=True, help="Path to backup snapshot from 'apply'")
    p_rb.add_argument("--confirm-write", action="store_true", help="Explicit per-call Write-Policy authorization")
    p_rb.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)
    raw_root = Path(args.root).resolve()
    root = find_attic_root(raw_root) or raw_root

    if args.command == "show":
        res = show_access_policy(root)
    elif args.command == "plan":
        res = plan_access_policy_update(
            root,
            add_models=args.add_model,
            remove_models=args.remove_model,
            add_endpoints=args.add_endpoint,
            remove_endpoints=args.remove_endpoint,
            add_harnesses=args.add_harness,
            remove_harnesses=args.remove_harness,
            set_unknown_model_policy=args.set_unknown_model_policy,
            verify_model=args.verify_model,
            verify_harness=args.verify_harness,
            verify_endpoint=args.verify_endpoint,
        )
        if args.out and res.get("status") == "PLANNED":
            out_path = Path(args.out)
            if not out_path.is_absolute():
                out_path = (Path.cwd() / out_path).resolve()
            atomic_write_text(out_path, json.dumps(res, indent=2, ensure_ascii=False) + "\n")
            res["plan_path"] = out_path.as_posix()
    elif args.command == "apply":
        plan_file = Path(args.plan)
        if not plan_file.is_absolute():
            cand = (root / plan_file).resolve()
            plan_file = cand if cand.is_file() else plan_file.resolve()
        if not plan_file.is_file():
            res = {"status": "ERROR", "reason": f"plan file not found: {plan_file.as_posix()}", "rc": 2}
        else:
            try:
                plan_data = json.loads(plan_file.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                res = {"status": "REFUSED_INVALID_PLAN", "reason": f"unreadable plan JSON: {exc}", "rc": 1}
            else:
                res = apply_access_policy_plan(
                    root,
                    plan_data,
                    confirm_hash=args.confirm_hash,
                    confirm_write=bool(args.confirm_write),
                )
    else:
        res = rollback_access_policy(
            root,
            Path(args.backup),
            confirm_write=bool(args.confirm_write),
        )

    rc = int(res.get("rc", 0))
    if args.json:
        # Omit bulky after_content from stdout JSON unless written to --out
        display = {k: v for k, v in res.items() if k != "after_content"}
        print(json.dumps(display, indent=2, ensure_ascii=False))
    else:
        status = res.get("status", "UNKNOWN")
        print(f"[MANAGE-POLICY] status={status}")
        if res.get("plan_hash"):
            print(f"  plan_hash: {res['plan_hash']}")
        if res.get("backup_path"):
            print(f"  backup: {res['backup_path']}")
        if res.get("diff"):
            print(res["diff"])
        if res.get("reason") or res.get("error"):
            sys.stderr.write(f"  detail: {res.get('reason') or res.get('error')}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
