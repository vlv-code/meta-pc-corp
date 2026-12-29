#!/usr/bin/env python3
"""Unified transactional batch mutator for attic content (W2 / W3 / W4 / W7).

Implements the single operator-approved lifecycle across working knowledge,
workflows, tool bundles, and inbox/draft archival under ``Write Policy: deny``:

    plan -> preview -> approval -> apply (--confirm-hash --confirm-write)
         -> verify (privacy + index + recall) -> rollback (full or partial)

Supported operation kinds inside a plan spec:
- ``knowledge_create``: create a new page under ``knowledge/<subpath>.md``
  (refuses ``REFUSED_EXISTS`` if already present; never silently overwrites;
  optional ``archive_source: true`` moves an ``inbox/`` source into
  ``archive/inbox/`` in the same transaction).
- ``knowledge_update``: update an existing page under ``knowledge/<subpath>.md``
  pinned by ``before_sha256`` with unified diff preview.
- ``workflow_create`` / ``workflow_update``: create/update ``workflows/<slug>.md``.
- ``tool_bundle_promote``: promote an entire multi-file tool kit from
  ``tools/drafts/<bundle>`` into ``tools/scripts/<bundle>`` or
  ``tools/utilities/<bundle>`` atomically, rejecting caches (``__pycache__``,
  ``*.pyc``), backups (``*.bak*``), unscanned binaries, syntax errors, and
  privacy violations, while registering a canonical ``.meta.json`` card and
  ``tools/catalog.md`` entry.
- ``archive_item``: archive a file from ``inbox/`` or ``tools/drafts/`` into
  ``archive/inbox/``.

Security & boundary invariants:
- Strictly confined to working Yellow/Green content zones (``knowledge/``,
  ``workflows/``, ``tools/scripts/``, ``tools/utilities/``, ``tools/catalog.md``,
  ``tools/drafts/``, ``inbox/``, ``archive/inbox/``). Red Zone and Black Zone
  paths (``AGENTS.md``, ``policies/**``, ``.gitignore``, ``.attic/**``) are
  unconditionally refused (use ``tune_attic.py`` or ``manage_policy.py``).
- Write Policy enforced fail-closed inside the library (per-call ``--confirm-write``).
- Every write is gated by ``corp-attic`` privacy (``sanitize_or_refuse``) BEFORE
  any file touches disk.
- Atomic snapshot journal under ``.attic/reports/changes-<stamp>.json`` with
  automatic mid-batch rollback and explicit full or partial ``rollback``
  (revocation of mistakenly imported bundles or subsets).

Zero external dependencies: Python 3.10+ stdlib only.
"""
from __future__ import annotations

import argparse
import ast
import datetime
import difflib
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._realstate import non_empty_text
    from scripts._toolcards import canonical_sha256_text, card_rel_for
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
    from scripts.check_boundaries import classify_path, parse_boundaries
    from scripts.check_privacy import classify_unverified_artifact
    from scripts.curate_inbox import (
        _CANONICAL_CATALOG_HEADER,
        _clean_cell,
        _is_binary,
        _is_structural_ignored,
        _update_draft_status_to_verified,
    )
    from scripts.recall import recall_workspace
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._realstate import non_empty_text
    from scripts._toolcards import canonical_sha256_text, card_rel_for
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
    from scripts.check_boundaries import classify_path, parse_boundaries
    from scripts.check_privacy import classify_unverified_artifact
    from scripts.curate_inbox import (
        _CANONICAL_CATALOG_HEADER,
        _clean_cell,
        _is_binary,
        _is_structural_ignored,
        _update_draft_status_to_verified,
    )
    from scripts.recall import recall_workspace

SUPPORTED_OP_KINDS = frozenset(
    {
        "knowledge_create",
        "knowledge_update",
        "workflow_create",
        "workflow_update",
        "tool_bundle_promote",
        "archive_item",
    }
)
_ALLOWED_DEST_PREFIXES = (
    "knowledge/",
    "workflows/",
    "tools/scripts/",
    "tools/utilities/",
    "tools/drafts/",
    "inbox/",
    "archive/inbox/",
)
_EXACT_ALLOWED_DESTS = frozenset({"tools/catalog.md"})
_SCRIPT_SUFFIXES = frozenset({".py", ".ps1", ".sh", ".bash", ".js", ".mjs", ".bat", ".cmd"})


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))


def _norm_text(text: str) -> str:
    out = text.replace("\r\n", "\n").replace("\r", "\n")
    if out and not out.endswith("\n"):
        out += "\n"
    return out


def _serialize_findings(findings: list[Finding]) -> list[dict[str, object]]:
    return [
        {
            "category": f.category,
            "severity": f.severity,
            "line": f.line,
            "column": f.column,
            "digest8": f.digest8,
            "action": f.action,
        }
        for f in findings
    ]


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(str(tmp_path), str(target))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _plan_hash(plan_body: dict[str, Any]) -> str:
    stripped = {k: v for k, v in plan_body.items() if k != "plan_hash"}
    canonical = json.dumps(stripped, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_working_content_path(rel: str, root_res: Path) -> tuple[bool, str | None]:
    """Allow ONLY Yellow/Green working content paths — NEVER Red/Black zones."""
    norm = rel.replace("\\", "/")
    if norm not in _EXACT_ALLOWED_DESTS and not any(norm.startswith(p) for p in _ALLOWED_DEST_PREFIXES):
        return False, f"path {norm!r} is outside allowed content zones (use tune_attic/manage_policy for Red Zone)"
    boundaries_path = root_res / "policies" / "boundaries.md"
    if boundaries_path.is_file():
        spec = parse_boundaries(boundaries_path)
        if spec.policy_error:
            return False, f"boundaries policy error: {spec.policy_error}"
        zone = classify_path(norm, spec)
        if zone in ("red", "black"):
            return False, f"path {norm!r} lies in {zone} zone and cannot be edited by apply_changes.py"
    return True, None


def _validate_markdown_frontmatter(text: str) -> str | None:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                return None
        return "unclosed YAML frontmatter block (missing closing '---')"
    return None


def _load_content_from_op(root_res: Path, op: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Return ``(content_text, source_rel_or_None, error_or_None)``."""
    raw_content = op.get("content")
    raw_source = op.get("source")
    if raw_content is not None and raw_source is not None:
        return None, None, "operation must specify either 'content' or 'source', not both"
    if isinstance(raw_content, str):
        if not raw_content.strip():
            return None, None, "operation content must be non-empty"
        return _norm_text(raw_content), None, None
    if isinstance(raw_source, str) and raw_source.strip():
        try:
            src_rel = normalize_relpath(raw_source, root_res)
        except ValueError as exc:
            return None, None, f"invalid source path {raw_source!r}: {exc}"
        src_path = root_res / src_rel
        if not src_path.is_file():
            return None, src_rel, f"source file does not exist: {src_rel}"
        raw_bytes = src_path.read_bytes()
        if _is_binary(raw_bytes):
            return None, src_rel, f"source file is binary or non-UTF-8: {src_rel}"
        text = _norm_text(raw_bytes.decode("utf-8"))
        if not text.strip():
            return None, src_rel, f"source file is empty: {src_rel}"
        return text, src_rel, None
    return None, None, "operation must specify non-empty 'content' or 'source'"


def _allocate_archive_dest(root_res: Path, src_rel: str, reserved: set[str]) -> str:
    day_prefix = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    src_p = Path(src_rel)
    stem = src_p.stem
    suffix = src_p.suffix
    dest_rel = f"archive/inbox/{day_prefix}-{src_p.name}"
    counter = 2
    while (root_res / dest_rel).exists() or dest_rel in reserved:
        dest_rel = f"archive/inbox/{day_prefix}-{stem}-{counter}{suffix}"
        counter += 1
    reserved.add(dest_rel)
    return dest_rel


def _choose_bundle_entrypoint(rel_files: list[str], explicit: str | None) -> str | None:
    if explicit:
        cleaned = explicit.replace("\\", "/").lstrip("/")
        if cleaned in rel_files:
            return cleaned
        return None
    # Prefer top-level script (.py/.ps1/.sh) first, then any script, then first file
    top_scripts = [r for r in rel_files if "/" not in r and Path(r).suffix.lower() in _SCRIPT_SUFFIXES]
    if top_scripts:
        return top_scripts[0]
    any_scripts = [r for r in rel_files if Path(r).suffix.lower() in _SCRIPT_SUFFIXES]
    if any_scripts:
        return any_scripts[0]
    return rel_files[0] if rel_files else None


def _build_preview_summary(counts: dict[str, int], *, overwrites_existing: bool, archives_sources: int) -> str:
    lines: list[str] = []
    if counts["knowledge_create"]:
        lines.append(f"New knowledge pages: {counts['knowledge_create']}")
    if counts["knowledge_update"]:
        lines.append(f"Updated knowledge pages: {counts['knowledge_update']}")
    if counts["workflow_create"] or counts["workflow_update"]:
        lines.append(
            f"Workflows: +{counts['workflow_create']} new, ~{counts['workflow_update']} updated"
        )
    if counts["tool_bundle_promote"]:
        lines.append(
            f"Promoted tool bundles: {counts['tool_bundle_promote']} ({counts['bundle_files']} file(s))"
        )
    if counts["archive_item"] or archives_sources:
        lines.append(f"Archived inbox/draft items: {counts['archive_item'] + archives_sources}")
    lines.append(
        "Existing pages are NOT overwritten."
        if not overwrites_existing
        else "Explicit updates are pinned to before_sha256 with full snapshot rollback."
    )
    lines.append("Apply this approved plan with --confirm-hash <plan_hash> --confirm-write.")
    return "\n".join(lines)


def plan_changes(root: Path, operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Read-only planner validating every operation, privacy gate, artifact hygiene,
    boundaries, and computing deterministic ``plan_hash`` and human preview."""
    root_res = Path(root).resolve()
    if not root_res.is_dir():
        return {"status": "ERROR", "reason": f"workspace root does not exist: {root_res}", "rc": 2}
    if not isinstance(operations, list) or not operations:
        return {"status": "ERROR", "reason": "operations must be a non-empty list", "rc": 2}

    planned_writes: list[dict[str, Any]] = []
    planned_deletes: list[dict[str, Any]] = []
    diffs: dict[str, str] = {}
    expected_before: dict[str, str | None] = {}
    reserved_writes: set[str] = set()
    reserved_archives: set[str] = set()
    advisories: list[str] = []
    counts = {
        "knowledge_create": 0,
        "knowledge_update": 0,
        "workflow_create": 0,
        "workflow_update": 0,
        "tool_bundle_promote": 0,
        "bundle_files": 0,
        "archive_item": 0,
    }
    archived_sources = 0
    overwrites_existing = False
    recall_hints: list[str] = []

    # Track virtual catalog text if multiple bundles update tools/catalog.md in one plan
    catalog_rel = "tools/catalog.md"
    catalog_path = root_res / catalog_rel
    virtual_catalog: str | None = (
        catalog_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        if catalog_path.is_file()
        else None
    )
    catalog_orig_sha: str | None = _sha256_text(virtual_catalog) if virtual_catalog is not None else None
    catalog_modified = False

    def _record_before(rel: str) -> str | None:
        if rel in expected_before:
            return expected_before[rel]
        p = root_res / rel
        if p.is_file():
            h = _sha256_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
            expected_before[rel] = h
            return h
        expected_before[rel] = None
        return None

    for op_idx, op in enumerate(operations):
        if not isinstance(op, dict):
            return {"status": "ERROR", "reason": f"operation #{op_idx} must be a JSON object", "rc": 2}
        kind = str(op.get("kind") or "").strip().lower()
        if kind not in SUPPORTED_OP_KINDS:
            return {
                "status": "ERROR",
                "reason": f"unsupported operation kind {kind!r} (valid: {sorted(SUPPORTED_OP_KINDS)})",
                "rc": 2,
            }

        if kind in ("knowledge_create", "knowledge_update", "workflow_create", "workflow_update"):
            is_knowledge = kind.startswith("knowledge_")
            is_create = kind.endswith("_create")
            prefix = "knowledge/" if is_knowledge else "workflows/"
            raw_dest = str(op.get("dest") or "").strip()
            if not raw_dest:
                return {"status": "REFUSED_PATH", "reason": f"operation #{op_idx} ({kind}) missing 'dest'", "rc": 1}
            try:
                dest_rel = normalize_relpath(raw_dest, root_res)
            except ValueError as exc:
                return {"status": "REFUSED_PATH", "reason": f"invalid dest path {raw_dest!r}: {exc}", "rc": 1}
            if not dest_rel.startswith(prefix) or not dest_rel.lower().endswith(".md"):
                return {
                    "status": "REFUSED_PATH",
                    "path": dest_rel,
                    "reason": f"{kind} destination must be a .md file under {prefix}",
                    "rc": 1,
                }
            if is_create and Path(dest_rel).name.lower() == "readme.md":
                return {
                    "status": "REFUSED_PATH",
                    "path": dest_rel,
                    "reason": "cannot create structural README.md via knowledge/workflow create",
                    "rc": 1,
                }
            ok_zone, zone_err = _is_working_content_path(dest_rel, root_res)
            if not ok_zone:
                return {"status": "REFUSED_BOUNDARY", "path": dest_rel, "reason": zone_err, "rc": 1}
            if dest_rel in reserved_writes:
                return {"status": "REFUSED_DUPLICATE", "path": dest_rel, "reason": f"duplicate target in plan: {dest_rel}", "rc": 1}

            dest_path = root_res / dest_rel
            if is_create and dest_path.exists():
                return {
                    "status": "REFUSED_EXISTS",
                    "path": dest_rel,
                    "reason": f"target already exists (use {kind.replace('_create', '_update')} to edit): {dest_rel}",
                    "rc": 1,
                }
            if not is_create and not dest_path.is_file():
                return {
                    "status": "REFUSED_MISSING",
                    "path": dest_rel,
                    "reason": f"target does not exist for update: {dest_rel}",
                    "rc": 1,
                }

            text, src_rel, load_err = _load_content_from_op(root_res, op)
            if load_err or text is None:
                return {"status": "REFUSED_INPUT", "path": dest_rel, "reason": load_err, "rc": 1}

            fm_err = _validate_markdown_frontmatter(text)
            if fm_err:
                return {"status": "REFUSED_SYNTAX", "path": dest_rel, "reason": fm_err, "rc": 1}

            try:
                sanitize_or_refuse(text, profile="corp-attic")
            except PrivacyRefusal as exc:
                return {
                    "status": "REFUSED_PRIVACY",
                    "path": dest_rel,
                    "findings": _serialize_findings(exc.findings),
                    "reason": str(exc),
                    "rc": 1,
                }

            before_sha = _record_before(dest_rel)
            if not is_create:
                overwrites_existing = True
                old_text = dest_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
                diffs[dest_rel] = "".join(
                    difflib.unified_diff(
                        old_text.splitlines(keepends=True),
                        text.splitlines(keepends=True),
                        fromfile=f"a/{dest_rel}",
                        tofile=f"b/{dest_rel}",
                    )
                )

            reserved_writes.add(dest_rel)
            planned_writes.append(
                {
                    "path": dest_rel,
                    "op_kind": kind,
                    "existed": before_sha is not None,
                    "before_sha256": before_sha,
                    "after_sha256": _sha256_text(text),
                    "content": text,
                }
            )
            counts[kind] += 1
            stem_hint = Path(dest_rel).stem
            if stem_hint and stem_hint not in recall_hints:
                recall_hints.append(stem_hint)

            if op.get("archive_source") and src_rel is not None:
                if not (src_rel.startswith("inbox/") or src_rel.startswith("tools/drafts/")) or _is_structural_ignored(src_rel):
                    return {
                        "status": "REFUSED_PATH",
                        "path": src_rel,
                        "reason": f"archive_source allowed only for inbox/ or tools/drafts/ files: {src_rel}",
                        "rc": 1,
                    }
                arch_rel = _allocate_archive_dest(root_res, src_rel, reserved_archives)
                src_sha = _record_before(src_rel)
                _record_before(arch_rel)
                reserved_writes.add(arch_rel)
                planned_writes.append(
                    {
                        "path": arch_rel,
                        "op_kind": "archive_item",
                        "existed": False,
                        "before_sha256": None,
                        "after_sha256": _sha256_text(text),
                        "content": text,
                        "archived_from": src_rel,
                    }
                )
                planned_deletes.append(
                    {
                        "path": src_rel,
                        "op_kind": "archive_item",
                        "before_sha256": src_sha,
                        "archived_to": arch_rel,
                    }
                )
                archived_sources += 1

        elif kind == "archive_item":
            raw_src = str(op.get("source") or op.get("path") or "").strip()
            if not raw_src:
                return {"status": "REFUSED_PATH", "reason": f"operation #{op_idx} (archive_item) missing 'source'", "rc": 1}
            try:
                src_rel = normalize_relpath(raw_src, root_res)
            except ValueError as exc:
                return {"status": "REFUSED_PATH", "reason": f"invalid archive source {raw_src!r}: {exc}", "rc": 1}
            if not (src_rel.startswith("inbox/") or src_rel.startswith("tools/drafts/")) or _is_structural_ignored(src_rel):
                return {
                    "status": "REFUSED_PATH",
                    "path": src_rel,
                    "reason": "archive_item source must be inside inbox/ or tools/drafts/ (root README protected)",
                    "rc": 1,
                }
            src_path = root_res / src_rel
            if not src_path.is_file():
                return {"status": "REFUSED_MISSING", "path": src_rel, "reason": f"archive source not found: {src_rel}", "rc": 1}
            raw_bytes = src_path.read_bytes()
            if _is_binary(raw_bytes):
                return {
                    "status": "REFUSED_BINARY",
                    "path": src_rel,
                    "reason": f"cannot archive binary file via text change plan: {src_rel}",
                    "rc": 1,
                }
            text = _norm_text(raw_bytes.decode("utf-8"))
            arch_rel = _allocate_archive_dest(root_res, src_rel, reserved_archives)
            src_sha = _record_before(src_rel)
            _record_before(arch_rel)
            reserved_writes.add(arch_rel)
            planned_writes.append(
                {
                    "path": arch_rel,
                    "op_kind": "archive_item",
                    "existed": False,
                    "before_sha256": None,
                    "after_sha256": _sha256_text(text),
                    "content": text,
                    "archived_from": src_rel,
                }
            )
            planned_deletes.append(
                {
                    "path": src_rel,
                    "op_kind": "archive_item",
                    "before_sha256": src_sha,
                    "archived_to": arch_rel,
                }
            )
            counts["archive_item"] += 1

        elif kind == "tool_bundle_promote":
            raw_draft_dir = str(op.get("draft_dir") or "").strip()
            raw_dest_dir = str(op.get("dest_dir") or "").strip()
            purpose = str(op.get("purpose") or "").strip()
            safety = str(op.get("safety") or "read-only").strip()
            if not raw_draft_dir or not raw_dest_dir:
                return {
                    "status": "REFUSED_PATH",
                    "reason": f"operation #{op_idx} (tool_bundle_promote) requires draft_dir and dest_dir",
                    "rc": 1,
                }
            if not purpose:
                return {"status": "REFUSED_INPUT", "reason": "tool_bundle_promote requires non-empty purpose", "rc": 1}
            try:
                draft_dir_rel = normalize_relpath(raw_draft_dir, root_res)
                dest_dir_rel = normalize_relpath(raw_dest_dir, root_res)
            except ValueError as exc:
                return {"status": "REFUSED_PATH", "reason": f"invalid bundle path: {exc}", "rc": 1}
            if not draft_dir_rel.startswith("tools/drafts/") or draft_dir_rel == "tools/drafts":
                return {
                    "status": "REFUSED_PATH",
                    "path": draft_dir_rel,
                    "reason": "draft_dir must be a subdirectory inside tools/drafts/",
                    "rc": 1,
                }
            if not (
                dest_dir_rel.startswith("tools/scripts/") or dest_dir_rel.startswith("tools/utilities/")
            ) or dest_dir_rel in ("tools/scripts", "tools/utilities"):
                return {
                    "status": "REFUSED_PATH",
                    "path": dest_dir_rel,
                    "reason": "dest_dir must be a subdirectory inside tools/scripts/ or tools/utilities/",
                    "rc": 1,
                }
            draft_dir_path = root_res / draft_dir_rel
            dest_dir_path = root_res / dest_dir_rel
            if not draft_dir_path.is_dir():
                return {
                    "status": "REFUSED_MISSING",
                    "path": draft_dir_rel,
                    "reason": f"draft_dir does not exist: {draft_dir_rel}",
                    "rc": 1,
                }
            if dest_dir_path.exists():
                return {
                    "status": "REFUSED_EXISTS",
                    "path": dest_dir_rel,
                    "reason": f"bundle destination already exists: {dest_dir_rel}",
                    "rc": 1,
                }

            # Walk EVERY file in draft_dir (including __pycache__) to enforce zero unverified artifacts!
            unverified: list[dict[str, str]] = []
            bundle_rel_files: list[str] = []
            bundle_texts: dict[str, str] = {}
            for dirpath, dirnames, filenames in os.walk(draft_dir_path):
                dirnames[:] = sorted(d for d in dirnames if d != ".git")
                for fname in sorted(filenames):
                    full = Path(dirpath) / fname
                    rel_in_ws = normalize_relpath(full, root_res)
                    rel_in_bundle = normalize_relpath(full, draft_dir_path)
                    art = classify_unverified_artifact(rel_in_ws)
                    if art is not None:
                        unverified.append({"file": rel_in_ws, "category": art[0], "reason": art[1]})
                        continue
                    raw_b = full.read_bytes()
                    if _is_binary(raw_b):
                        unverified.append(
                            {
                                "file": rel_in_ws,
                                "category": "BINARY_UNSCANNED",
                                "reason": "binary file inside draft bundle cannot be promoted without explicit exclusion",
                            }
                        )
                        continue
                    text = _norm_text(raw_b.decode("utf-8"))
                    if full.suffix.lower() == ".py":
                        try:
                            ast.parse(text)
                        except (SyntaxError, ValueError) as exc:
                            lineno = getattr(exc, "lineno", None)
                            msg = getattr(exc, "msg", None) or str(exc)
                            detail = f"line {lineno}: {msg}" if lineno else str(msg)
                            return {
                                "status": "REFUSED_SYNTAX",
                                "path": rel_in_ws,
                                "reason": f"Python syntax check failed in {rel_in_ws}: {detail}",
                                "rc": 1,
                            }
                        if not non_empty_text(text):
                            return {
                                "status": "REFUSED_SYNTAX",
                                "path": rel_in_ws,
                                "reason": f"empty Python file in bundle: {rel_in_ws}",
                                "rc": 1,
                            }
                    updated = _update_draft_status_to_verified(text)
                    updated = _norm_text(updated)
                    try:
                        sanitize_or_refuse(updated, profile="corp-attic")
                    except PrivacyRefusal as exc:
                        return {
                            "status": "REFUSED_PRIVACY",
                            "path": rel_in_ws,
                            "findings": _serialize_findings(exc.findings),
                            "reason": str(exc),
                            "rc": 1,
                        }
                    bundle_rel_files.append(rel_in_bundle)
                    bundle_texts[rel_in_bundle] = updated

            if unverified:
                return {
                    "status": "REFUSED_UNVERIFIED_ARTIFACTS",
                    "path": draft_dir_rel,
                    "unverified_artifacts": unverified,
                    "reason": (
                        f"draft bundle {draft_dir_rel} contains {len(unverified)} unverified artifact(s) "
                        "(caches, backups, or binaries) — clean or exclude them before promotion"
                    ),
                    "rc": 1,
                }
            if not bundle_rel_files:
                return {
                    "status": "REFUSED_INPUT",
                    "path": draft_dir_rel,
                    "reason": f"draft bundle {draft_dir_rel} contains no promotable files",
                    "rc": 1,
                }

            explicit_ep = op.get("entrypoint")
            chosen_ep = _choose_bundle_entrypoint(
                bundle_rel_files,
                str(explicit_ep).strip() if isinstance(explicit_ep, str) and explicit_ep.strip() else None,
            )
            if chosen_ep is None:
                return {
                    "status": "REFUSED_INPUT",
                    "path": draft_dir_rel,
                    "reason": f"specified entrypoint {explicit_ep!r} not found inside {draft_dir_rel}",
                    "rc": 1,
                }

            bundle_name = str(op.get("bundle_name") or Path(dest_dir_rel).name).strip()
            ep_dest_rel = f"{dest_dir_rel}/{chosen_ep}"
            card_rel = card_rel_for(ep_dest_rel)
            for rel_in_bundle in bundle_rel_files:
                dest_file_rel = f"{dest_dir_rel}/{rel_in_bundle}"
                ok_zone, zone_err = _is_working_content_path(dest_file_rel, root_res)
                if not ok_zone:
                    return {"status": "REFUSED_BOUNDARY", "path": dest_file_rel, "reason": zone_err, "rc": 1}
                if dest_file_rel in reserved_writes:
                    return {"status": "REFUSED_DUPLICATE", "path": dest_file_rel, "reason": f"duplicate target: {dest_file_rel}", "rc": 1}
                _record_before(dest_file_rel)
                reserved_writes.add(dest_file_rel)
                f_text = bundle_texts[rel_in_bundle]
                planned_writes.append(
                    {
                        "path": dest_file_rel,
                        "op_kind": "tool_bundle_promote",
                        "bundle": dest_dir_rel,
                        "existed": False,
                        "before_sha256": None,
                        "after_sha256": _sha256_text(f_text),
                        "content": f_text,
                    }
                )

            card = {
                "name": bundle_name,
                "version": "1.0.0",
                "platform": "any",
                "status": "verified",
                "safety": safety,
                "requires": [],
                "tags": ["bundle", bundle_name],
                "purpose": purpose,
                "last_verified": today_iso(),
                "successful_runs": 0,
                "failed_runs": 0,
                "sha256": canonical_sha256_text(bundle_texts[chosen_ep]),
            }
            card_text = json.dumps(card, indent=2, ensure_ascii=False) + "\n"
            row_str = (
                f"| {_clean_cell(bundle_name)} | `{ep_dest_rel}` | {_clean_cell(purpose)} "
                f"| {_clean_cell(safety)} | verified |"
            )
            base_cat = (virtual_catalog or "").rstrip("\n")
            next_catalog = (
                f"{base_cat}\n{row_str}\n"
                if base_cat.strip()
                else f"{_CANONICAL_CATALOG_HEADER}{row_str}\n"
            )
            try:
                sanitize_or_refuse(card_text, profile="corp-attic")
                sanitize_or_refuse(next_catalog, profile="corp-attic")
            except PrivacyRefusal as exc:
                return {
                    "status": "REFUSED_PRIVACY",
                    "path": dest_dir_rel,
                    "findings": _serialize_findings(exc.findings),
                    "reason": str(exc),
                    "rc": 1,
                }

            _record_before(card_rel)
            reserved_writes.add(card_rel)
            planned_writes.append(
                {
                    "path": card_rel,
                    "op_kind": "tool_bundle_promote",
                    "bundle": dest_dir_rel,
                    "existed": False,
                    "before_sha256": None,
                    "after_sha256": _sha256_text(card_text),
                    "content": card_text,
                }
            )
            virtual_catalog = next_catalog
            catalog_modified = True
            counts["tool_bundle_promote"] += 1
            counts["bundle_files"] += len(bundle_rel_files)
            if bundle_name not in recall_hints:
                recall_hints.append(bundle_name)

    if catalog_modified and virtual_catalog is not None:
        expected_before[catalog_rel] = catalog_orig_sha
        planned_writes.append(
            {
                "path": catalog_rel,
                "op_kind": "catalog_update",
                "existed": catalog_orig_sha is not None,
                "before_sha256": catalog_orig_sha,
                "after_sha256": _sha256_text(virtual_catalog),
                "content": virtual_catalog,
            }
        )

    # A44-W1: advisory route consumption — the planner NAMES the canonical
    # route per planned content class (helper for choice; never a grant,
    # never exempting plan verification). Best-effort: a routing failure
    # must never break planning.
    try:
        from scripts._write_routes import decide_write_route

        route_map: dict[str, str] = {}
        for w in planned_writes:
            dest_w = str(w.get("path") or "")
            if not dest_w:
                continue
            r = decide_write_route(root_res, action="write", paths=[dest_w])
            for t in r.get("targets", []):
                route_map.setdefault(str(t.get("operation")), str(t.get("route")))
        if route_map:
            advisories.append(
                "canonical write routes (advisory; plan verification unchanged): "
                + "; ".join(f"{op} -> {route}" for op, route in sorted(route_map.items()))
            )
    except Exception:
        pass  # advisory-only: planning integrity never depends on routing

    plan_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "plan_type": "apply_changes",
        "generated_at": utc_now_iso(),
        "root": root_res.as_posix(),
        "counts": counts,
        "overwrites_existing": overwrites_existing,
        "expected_before": expected_before,
        "writes": planned_writes,
        "deletes": planned_deletes,
        "recall_hints": recall_hints,
        "advisories": advisories,
    }
    p_hash = _plan_hash(plan_payload)
    plan_payload["plan_hash"] = p_hash
    preview_text = _build_preview_summary(
        counts,
        overwrites_existing=overwrites_existing,
        archives_sources=archived_sources,
    )
    return {
        "status": "PLANNED",
        "plan_hash": p_hash,
        "counts": counts,
        "overwrites_existing": overwrites_existing,
        "target_paths": [w["path"] for w in planned_writes],
        "removed_paths": [d["path"] for d in planned_deletes],
        "diffs": diffs,
        "preview_summary": preview_text,
        "plan": plan_payload,
        "rc": 0,
    }


def _rollback_partial_apply(
    root_res: Path,
    snapshot_dir: Path,
    applied_entries: list[dict[str, Any]],
) -> None:
    for entry in reversed(applied_entries):
        rel = str(entry["path"])
        dest = root_res / rel
        if entry.get("existed"):
            snap = snapshot_dir / str(entry["snapshot_file"])
            if snap.is_file():
                raw = snap.read_bytes()
                try:
                    atomic_write_text(dest, raw.decode("utf-8").replace("\r\n", "\n"))
                except UnicodeDecodeError:
                    _atomic_write_bytes(dest, raw)
        else:
            if dest.is_file():
                dest.unlink()
            _prune_empty_parents(dest.parent, root_res)


def _prune_empty_parents(directory: Path, stop_root: Path) -> None:
    cur = directory
    protected = {
        stop_root / "knowledge",
        stop_root / "workflows",
        stop_root / "tools",
        stop_root / "tools" / "scripts",
        stop_root / "tools" / "utilities",
        stop_root / "tools" / "drafts",
        stop_root / "inbox",
        stop_root / "archive",
        stop_root / "archive" / "inbox",
    }
    while cur != stop_root and cur not in protected:
        try:
            cur.relative_to(stop_root)
        except ValueError:
            break
        try:
            if cur.is_dir() and not any(cur.iterdir()):
                cur.rmdir()
                cur = cur.parent
            else:
                break
        except OSError:
            break


_AUTO_WRITE_KINDS = frozenset({
    "knowledge_create", "knowledge_update", "workflow_create", "workflow_update",
})


def _auto_plan_classification(
    plan_data: dict[str, Any],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """A45-W3 (§5 items 4-6): classify EVERY writes/deletes element for the
    automatic branch — never trusting counts/op_kind/declared lists alone.

    Returns ``(incomplete, ineligible)``:
    - incomplete: an element missing its expected_before entry (completeness
      is verified, never assumed);
    - ineligible: elements requiring consent even under automatic mode —
      promotion/catalog operations, bare deletions (a separate deletion never
      becomes allowed via plan mechanics), and archive legs whose provenance
      is unconfirmable (archived_from ↔ archived_to pairing + content
      integrity: the archived copy must equal the source before-state).
    Auto-eligible: knowledge/workflow creates+updates; paired, provenanced,
    integrity-verified archive_item legs.
    """
    writes = plan_data.get("writes") if isinstance(plan_data.get("writes"), list) else []
    deletes = plan_data.get("deletes") if isinstance(plan_data.get("deletes"), list) else []
    expected_before = (
        plan_data.get("expected_before")
        if isinstance(plan_data.get("expected_before"), dict)
        else {}
    )

    incomplete: list[dict[str, str]] = []
    for coll, name in ((writes, "write"), (deletes, "delete")):
        for item in coll:
            if not isinstance(item, dict):
                incomplete.append({"element": name, "path": "?", "reason": "malformed element"})
                continue
            path = str(item.get("path") or "")
            if path not in expected_before:
                incomplete.append(
                    {"element": name, "path": path, "reason": "missing expected_before entry"}
                )

    # Archive pairing + content integrity (provenance confirmation).
    archive_writes: dict[str, dict[str, Any]] = {}
    for item in writes:
        if isinstance(item, dict) and item.get("op_kind") == "archive_item":
            archive_writes[str(item.get("path") or "")] = item
    archive_deletes: dict[str, dict[str, Any]] = {}
    for item in deletes:
        if isinstance(item, dict) and item.get("op_kind") == "archive_item":
            archive_deletes[str(item.get("path") or "")] = item

    ineligible: list[dict[str, str]] = []
    for item in writes:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("op_kind") or "")
        path = str(item.get("path") or "")
        if kind in _AUTO_WRITE_KINDS:
            continue
        if kind == "archive_item":
            src = str(item.get("archived_from") or "")
            delete = archive_deletes.get(src) if src else None
            if delete is None:
                ineligible.append({
                    "element": "write", "path": path,
                    "reason": "archive leg lacks confirmed provenance (archived_from paired with the delete)",
                })
                continue
            if str(delete.get("archived_to") or "") != path:
                ineligible.append({
                    "element": "write", "path": path,
                    "reason": "archive pair mismatch (archived_to does not name the archived copy)",
                })
                continue
            src_sha = str(delete.get("before_sha256") or "")
            if src_sha and _sha256_text(str(item.get("content", ""))) != src_sha:
                ineligible.append({
                    "element": "write", "path": path,
                    "reason": "archive content integrity mismatch (copy != source)",
                })
            continue
        ineligible.append({
            "element": "write", "path": path,
            "reason": f"operation '{kind}' requires consent under automatic mode",
        })
    for item in deletes:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("op_kind") or "")
        path = str(item.get("path") or "")
        archived_to = str(item.get("archived_to") or "")
        if (
            kind == "archive_item"
            and archived_to in archive_writes
            and archive_writes[archived_to].get("archived_from") == path
        ):
            continue  # paired, provenanced archival leg
        ineligible.append({
            "element": "delete", "path": path,
            "reason": "a bare deletion never becomes allowed via plan mechanics — separate decision",
        })
    return incomplete, ineligible


@workspace_lock
def apply_change_plan(
    root: Path,
    plan_data: dict[str, Any],
    *,
    confirm_hash: str,
    confirm: bool = False,
    expect_hash: str | None = None,
    verify_recall_queries: list[str] | None = None,
    write_log: dict[str, object] | None = None,
) -> dict[str, Any]:
    """Apply an operator-approved change plan atomically with journaled snapshots.

    A45-W3 (report §5 item 2): ``expect_hash`` is the AUTOMATIC-MODE
    integrity check — a name WITHOUT any human-approval claim; the parameter
    alone grants NO rights (the standing, operator-sanctioned mode choice +
    the full validation chain are the authority). Under selected manual the
    automatic branch is UNAVAILABLE (``REFUSED_MODE``). The manual path keeps
    --confirm-hash + --confirm-write unchanged; the two hash parameters are
    mutually exclusive (one plan, one approval semantics).
    """
    root_res = Path(root).resolve()
    expect = str(expect_hash or "").strip()
    if expect:
        if str(confirm_hash or "").strip():
            return {
                "status": "ERROR",
                "reason": "--expect-hash and --confirm-hash are mutually exclusive (one plan, one approval semantics)",
                "rc": 2,
            }
        # A45-W3 two-stage validation, stage 1 (early refusal kept): the mode
        # check and the maintenance-auto authorization BEFORE plan parsing —
        # a foreign CLI, input JSON, task description, or file content can
        # never reach the apply machinery without the standing mode (the gate
        # re-checks it as defense in depth).
        from scripts._workpolicy import (
            WORK_POLICY_RELPATH,
            parse_work_policy,
            resolve_maintenance_mode,
        )

        wp_spec = parse_work_policy(root_res / WORK_POLICY_RELPATH)
        mode = resolve_maintenance_mode(wp_spec)
        if mode != "automatic":
            detail = (
                f" (mode directive error: {wp_spec.mode_error})"
                if wp_spec.mode_error else ""
            )
            return {
                "status": "REFUSED_MODE",
                "maintenance_mode": mode,
                "reason": (
                    f"automatic branch unavailable: effective Maintenance Mode is '{mode}'{detail}"
                    " — --expect-hash grants no rights; use the manual approval path"
                    " (--confirm-hash + --confirm-write)"
                ),
                "rc": 1,
            }
        auth = authorize_write(root_res, confirm=False, scope="general", maintenance_auto=True)
        if not auth["allowed"]:
            return dict(auth["refusal"])
    else:
        auth = authorize_write(root_res, confirm=confirm, scope="general")
        if not auth["allowed"]:
            return dict(auth["refusal"])
    if write_log is None:
        write_log = write_log_fragment(auth)

    if not isinstance(plan_data, dict) or plan_data.get("plan_type") != "apply_changes":
        return {"status": "ERROR", "reason": "invalid change plan object", "rc": 2}

    actual_hash = _plan_hash(plan_data)
    recorded_hash = str(plan_data.get("plan_hash") or "")
    if not recorded_hash or recorded_hash != actual_hash:
        return {
            "status": "REFUSED_PLAN_HASH",
            "reason": "plan file integrity check failed (plan_hash mismatch)",
            "rc": 1,
        }
    if expect:
        if expect != actual_hash:
            return {
                "status": "REFUSED_HASH_MISMATCH",
                "expected": actual_hash,
                "reason": "--expect-hash does not match the plan integrity hash",
                "rc": 1,
            }
    elif str(confirm_hash or "").strip() != actual_hash:
        return {
            "status": "REFUSED_HASH_MISMATCH",
            "expected": actual_hash,
            "reason": "--confirm-hash does not match the approved plan_hash",
            "rc": 1,
        }

    # A45-W3 (report §5 items 4-6): classify EVERY actual effect BEFORE any
    # snapshot/write — completeness first, then auto-eligibility. The manual
    # path is untouched: the classification runs only under the automatic
    # branch (expect present, mode verified automatic above).
    if expect:
        incomplete, ineligible = _auto_plan_classification(plan_data)
        if incomplete:
            return {
                "status": "REFUSED_PLAN_INCOMPLETE",
                "incomplete": incomplete,
                "reason": (
                    "expected_before completeness check failed — every writes/deletes"
                    " element must carry its before-state entry (verified, never assumed)"
                ),
                "rc": 1,
            }
        if ineligible:
            return {
                "status": "REFUSED_MIXED_PLAN",
                "ineligible": ineligible,
                "reason": (
                    "automatic maintenance requires a fully eligible plan; the listed"
                    " elements require consent — a mixed plan is NEVER auto-applied whole"
                    " and NEVER trimmed: create a separate plan per group"
                    " (new composition -> new plan)"
                ),
                "rc": 1,
            }

    writes = plan_data.get("writes")
    deletes = plan_data.get("deletes")
    expected_before = plan_data.get("expected_before")
    if not isinstance(writes, list) or not isinstance(deletes, list) or not isinstance(expected_before, dict):
        return {"status": "ERROR", "reason": "malformed plan fields", "rc": 2}

    # Re-verify boundaries, expected_before hashes, and privacy BEFORE any snapshot/write!
    for rel_key, exp_sha in expected_before.items():
        try:
            norm_rel = normalize_relpath(str(rel_key), root_res)
        except ValueError as exc:
            return {"status": "REFUSED_PATH", "reason": f"invalid path in plan: {exc}", "rc": 1}
        ok_zone, zone_err = _is_working_content_path(norm_rel, root_res)
        if not ok_zone:
            return {"status": "REFUSED_BOUNDARY", "path": norm_rel, "reason": zone_err, "rc": 1}
        p = root_res / norm_rel
        cur_sha = _sha256_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")) if p.is_file() else None
        if cur_sha != exp_sha:
            return {
                "status": "REFUSED_STALE_PLAN",
                "path": norm_rel,
                "reason": f"target changed since plan creation: {norm_rel} — re-run plan",
                "rc": 1,
            }

    for item in writes:
        rel = normalize_relpath(str(item["path"]), root_res)
        ok_zone, zone_err = _is_working_content_path(rel, root_res)
        if not ok_zone:
            return {"status": "REFUSED_BOUNDARY", "path": rel, "reason": zone_err, "rc": 1}
        content = str(item.get("content", ""))
        if item.get("op_kind") != "archive_item":
            try:
                sanitize_or_refuse(content, profile="corp-attic")
            except PrivacyRefusal as exc:
                return {
                    "status": "REFUSED_PRIVACY",
                    "path": rel,
                    "findings": _serialize_findings(exc.findings),
                    "reason": str(exc),
                    "rc": 1,
                }

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot_rel = f"{ATTIC_DIR}/reports/change-snapshots/{stamp}"
    journal_rel = f"{ATTIC_DIR}/reports/changes-{stamp}.json"
    seq = 2
    while (root_res / snapshot_rel).exists() or (root_res / journal_rel).exists():
        suffix = f"{stamp}-{seq}"
        snapshot_rel = f"{ATTIC_DIR}/reports/change-snapshots/{suffix}"
        journal_rel = f"{ATTIC_DIR}/reports/changes-{suffix}.json"
        seq += 1

    snapshot_dir = root_res / snapshot_rel
    journal_entries: list[dict[str, Any]] = []

    # Snapshot every file touched by writes or deletes
    touched_order: list[tuple[str, str, dict[str, Any]]] = []
    for item in writes:
        rel = normalize_relpath(str(item["path"]), root_res)
        touched_order.append(("write", rel, item))
    for item in deletes:
        rel = normalize_relpath(str(item["path"]), root_res)
        touched_order.append(("delete", rel, item))

    snap_seen: set[str] = set()
    for action, rel, item in touched_order:
        dest_p = root_res / rel
        existed = dest_p.is_file()
        snap_sub: str | None = None
        if existed:
            snap_sub = f"files/{rel}"
            if rel not in snap_seen:
                _atomic_write_bytes(snapshot_dir / snap_sub, dest_p.read_bytes())
                snap_seen.add(rel)
        entry: dict[str, Any] = {
            "action": action,
            "path": rel,
            "op_kind": item.get("op_kind"),
            "existed": existed,
            "snapshot_file": snap_sub,
            "after_sha256": item.get("after_sha256") if action == "write" else None,
        }
        if item.get("bundle"):
            entry["bundle"] = item["bundle"]
        if item.get("archived_from"):
            entry["archived_from"] = item["archived_from"]
        if item.get("archived_to"):
            entry["archived_to"] = item["archived_to"]
        journal_entries.append(entry)

    journal_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "apply_changes",
        "created_at": utc_now_iso(),
        "plan_hash": actual_hash,
        "snapshot_dir": snapshot_rel,
        "counts": plan_data.get("counts", {}),
        "entries": journal_entries,
        **(write_log or {}),
    }
    atomic_write_text(
        root_res / journal_rel,
        json.dumps(journal_payload, indent=2, ensure_ascii=False) + "\n",
    )

    applied_entries: list[dict[str, Any]] = []
    index_path = root_res / ATTIC_DIR / "index.md"
    index_snap = index_path.read_bytes() if index_path.is_file() else None

    try:
        for idx, (action, rel, item) in enumerate(touched_order):
            dest_p = root_res / rel
            if action == "write":
                atomic_write_text(dest_p, str(item["content"]))
            else:
                if dest_p.is_file():
                    dest_p.unlink()
                _prune_empty_parents(dest_p.parent, root_res)
            applied_entries.append(journal_entries[idx])

        build_index(root_res, write=True)
    except Exception as exc:  # noqa: BLE001 - intentional atomic rollback
        _rollback_partial_apply(root_res, snapshot_dir, applied_entries)
        if index_snap is not None:
            try:
                _atomic_write_bytes(index_path, index_snap)
            except OSError:
                pass
        return {
            "status": "ROLLED_BACK",
            "error": str(exc),
            "journal_path": journal_rel,
            "rc": 1,
        }

    # Verify recall reachability for requested queries or newly created page stems
    queries = [q.strip() for q in (verify_recall_queries or []) if isinstance(q, str) and q.strip()]
    if not queries:
        queries = [str(q) for q in (plan_data.get("recall_hints") or []) if isinstance(q, str) and len(q) >= 2]
    recall_checks: list[dict[str, Any]] = []
    for q in queries[:12]:
        rec = recall_workspace(root_res, q)
        sections = rec.get("sections", {}) if isinstance(rec, dict) else {}
        matched_paths = [
            row.get("path")
            for rows in sections.values()
            if isinstance(rows, list)
            for row in rows
            if isinstance(row, dict) and row.get("path")
        ]
        recall_checks.append(
            {
                "query": q,
                "hits": len(matched_paths),
                "matched_paths": matched_paths[:5],
            }
        )

    return {
        "status": "APPLIED",
        "plan_hash": actual_hash,
        "journal_path": journal_rel,
        "written_paths": [e["path"] for e in journal_entries if e["action"] == "write"],
        "removed_paths": [e["path"] for e in journal_entries if e["action"] == "delete"],
        "counts": plan_data.get("counts", {}),
        "index_rebuilt": True,
        "recall_verification": recall_checks,
        **(write_log or {}),
        "rc": 0,
    }


@workspace_lock
def rollback_changes(
    root: Path,
    journal_path: Path,
    *,
    confirm: bool = False,
    only_prefixes: list[str] | None = None,
    force: bool = False,
    write_log: dict[str, object] | None = None,
) -> dict[str, Any]:
    """Roll back an entire change journal OR revoke a specific subset/bundle prefix."""
    root_res = Path(root).resolve()
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    if write_log is None:
        write_log = write_log_fragment(auth)

    j_path = Path(journal_path)
    if not j_path.is_absolute():
        j_path = root_res / j_path
    if not j_path.is_file():
        return {"status": "ERROR", "reason": f"journal not found: {j_path}", "rc": 2}
    try:
        journal = json.loads(j_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"invalid journal JSON: {exc}", "rc": 2}
    if not isinstance(journal, dict) or not isinstance(journal.get("entries"), list):
        return {"status": "ERROR", "reason": "malformed change journal", "rc": 2}

    snap_rel = str(journal.get("snapshot_dir") or "")
    try:
        norm_snap = normalize_relpath(snap_rel, root_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid snapshot_dir: {exc}", "rc": 1}
    expected_prefix = f"{ATTIC_DIR}/reports/change-snapshots/"
    if not norm_snap.startswith(expected_prefix) or len(norm_snap) <= len(expected_prefix):
        return {"status": "REFUSED_PATH", "reason": f"snapshot_dir must stay under {expected_prefix}", "rc": 1}
    snapshot_dir = (root_res / norm_snap).resolve()

    norm_prefixes = [p.replace("\\", "/").rstrip("/") for p in (only_prefixes or []) if p and p.strip()]

    def _matches_filter(entry: dict[str, Any]) -> bool:
        if not norm_prefixes:
            return True
        rel = str(entry.get("path", "")).replace("\\", "/")
        bundle = str(entry.get("bundle", "")).replace("\\", "/").rstrip("/")
        for pref in norm_prefixes:
            if rel == pref or rel.startswith(pref + "/") or (bundle and (bundle == pref or bundle.startswith(pref + "/"))):
                return True
        return False

    selected = [e for e in journal["entries"] if isinstance(e, dict) and _matches_filter(e)]
    if not selected:
        return {
            "status": "NOOP",
            "reason": "no journal entries matched the requested rollback scope",
            "restored_files": [],
            "removed_files": [],
            "rc": 0,
        }

    # Validate all paths, snapshot files, and post-apply drift before mutating disk
    validated: list[dict[str, Any]] = []
    for entry in reversed(selected):
        raw_p = entry.get("path")
        if not isinstance(raw_p, str):
            return {"status": "ERROR", "reason": "malformed entry path in journal", "rc": 2}
        try:
            rel = normalize_relpath(raw_p, root_res)
        except ValueError as exc:
            return {"status": "REFUSED_PATH", "reason": f"path traversal in journal: {exc}", "rc": 1}
        ok_zone, zone_err = _is_working_content_path(rel, root_res)
        if not ok_zone:
            return {"status": "REFUSED_BOUNDARY", "path": rel, "reason": zone_err, "rc": 1}

        existed = bool(entry.get("existed"))
        snap_file: Path | None = None
        if existed:
            s_rel = str(entry.get("snapshot_file") or "")
            if not s_rel:
                return {"status": "ERROR", "reason": f"missing snapshot_file for {rel}", "rc": 2}
            snap_file = (snapshot_dir / s_rel).resolve()
            try:
                snap_file.relative_to(snapshot_dir)
            except ValueError:
                return {"status": "REFUSED_PATH", "reason": "snapshot path traversal rejected", "rc": 1}
            if not snap_file.is_file():
                return {"status": "ERROR", "reason": f"snapshot missing: {s_rel}", "rc": 2}
        else:
            dest = root_res / rel
            after_sha = entry.get("after_sha256")
            if dest.is_file() and isinstance(after_sha, str) and not force:
                cur_sha = _sha256_bytes(dest.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
                if cur_sha != after_sha:
                    return {
                        "status": "REFUSED_MODIFIED_AFTER_APPLY",
                        "path": rel,
                        "reason": (
                            f"{rel} was modified after the journaled apply — "
                            "inspect changes or pass --force to revoke anyway"
                        ),
                        "rc": 1,
                    }
        validated.append({"path": rel, "existed": existed, "snap_file": snap_file})

    restored_files: list[str] = []
    removed_files: list[str] = []
    for item in validated:
        rel = str(item["path"])
        dest = root_res / rel
        if item["existed"]:
            snap = item["snap_file"]
            assert isinstance(snap, Path)
            raw = snap.read_bytes()
            try:
                atomic_write_text(dest, raw.decode("utf-8").replace("\r\n", "\n"))
            except UnicodeDecodeError:
                _atomic_write_bytes(dest, raw)
            restored_files.append(rel)
        else:
            if dest.is_file():
                dest.unlink()
                _prune_empty_parents(dest.parent, root_res)
                removed_files.append(rel)

    # If partial rollback revoked a tool bundle, remove its row(s) from tools/catalog.md cleanly
    if norm_prefixes:
        catalog_path = root_res / "tools" / "catalog.md"
        if catalog_path.is_file():
            cat_lines = catalog_path.read_text(encoding="utf-8").replace("\r\n", "\n").splitlines()
            filtered: list[str] = []
            cat_changed = False
            for ln in cat_lines:
                if any(f"`{pref}/" in ln or f"`{pref}`" in ln for pref in norm_prefixes):
                    cat_changed = True
                    continue
                filtered.append(ln)
            if cat_changed:
                atomic_write_text(catalog_path, "\n".join(filtered) + "\n")
                if "tools/catalog.md" not in restored_files:
                    restored_files.append("tools/catalog.md")

    build_index(root_res, write=True)
    return {
        "status": "RESTORED",
        "restored_files": restored_files,
        "removed_files": removed_files,
        "partial_scope": norm_prefixes,
        "index_rebuilt": True,
        **(write_log or {}),
        "rc": 0,
    }


def _emit(payload: dict[str, Any], *, as_json: bool) -> int:
    rc = int(payload.get("rc", 0))
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return rc
    status = str(payload.get("status", "ERROR"))
    if status == "PLANNED":
        print(f"[PLAN] plan_hash={payload['plan_hash']}")
        print(payload.get("preview_summary", ""))
    elif status in ("APPLIED", "RESTORED", "NOOP"):
        print(f"[APPLY-CHANGES] status={status} journal={payload.get('journal_path', '')}")
    else:
        sys.stderr.write(f"[APPLY-CHANGES-{status}] {payload.get('reason') or payload.get('error') or status}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        prog="apply_changes",
        description="Unified plan -> preview -> approve -> apply -> verify -> rollback engine for attic content.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan", help="Validate a JSON spec of operations and emit a hashed plan")
    p_plan.add_argument("--root", default=None, help="Attic workspace root")
    p_plan.add_argument("--spec", required=True, help="JSON file with {'operations': [...]}")
    p_plan.add_argument("--out", default=None, help="Optional output path to save the hashed plan JSON")
    p_plan.add_argument("--json", action="store_true", help="Emit JSON output")

    p_pk = sub.add_parser("plan-knowledge", help="Shortcut: plan one or more knowledge page creates/updates")
    p_pk.add_argument("--root", default=None, help="Attic workspace root")
    p_pk.add_argument(
        "--map",
        action="append",
        required=True,
        metavar="SRC=DEST",
        help="Repeatable mapping <inbox-or-draft-path>=<knowledge/...md>",
    )
    p_pk.add_argument("--update", action="store_true", help="Plan knowledge_update instead of knowledge_create")
    p_pk.add_argument("--archive-source", action="store_true", help="Archive inbox/ sources in the same transaction")
    p_pk.add_argument("--out", required=True, help="Output path for the hashed plan JSON")
    p_pk.add_argument("--json", action="store_true", help="Emit JSON output")

    p_pb = sub.add_parser("plan-bundle", help="Shortcut: plan promoting a multi-file tool bundle from tools/drafts/")
    p_pb.add_argument("--root", default=None, help="Attic workspace root")
    p_pb.add_argument("--draft-dir", required=True, help="Source directory under tools/drafts/")
    p_pb.add_argument("--dest-dir", required=True, help="Target directory under tools/scripts/ or tools/utilities/")
    p_pb.add_argument("--purpose", required=True, help="Bundle catalog purpose")
    p_pb.add_argument("--safety", default="read-only", help="Safety classification (default: read-only)")
    p_pb.add_argument("--entrypoint", default=None, help="Relative entrypoint filename inside the bundle")
    p_pb.add_argument("--bundle-name", default=None, help="Optional catalog display name")
    p_pb.add_argument("--out", required=True, help="Output path for the hashed plan JSON")
    p_pb.add_argument("--json", action="store_true", help="Emit JSON output")

    p_app = sub.add_parser("apply", help="Apply an approved hashed plan under Write Policy + workspace lock")
    p_app.add_argument("--root", default=None, help="Attic workspace root")
    p_app.add_argument("--plan", required=True, help="Path to plan JSON created by plan / plan-knowledge / plan-bundle")
    p_app.add_argument(
        "--confirm-hash",
        default=None,
        help="Approved plan_hash binding consent to this exact plan (manual approval path)",
    )
    p_app.add_argument(
        "--expect-hash",
        default=None,
        help=(
            "Automatic-mode integrity check of the plan hash (A45-W3). A NAME WITHOUT "
            "human-approval claim — it grants NO rights: the book's standing Maintenance "
            "Mode must be 'automatic'. Mutually exclusive with --confirm-hash."
        ),
    )
    p_app.add_argument("--confirm-write", action="store_true", help="Per-call Write-Policy authorization")
    p_app.add_argument(
        "--verify-recall",
        action="append",
        nargs="?",
        const="",
        default=[],
        metavar="QUERY",
        help="Optional recall verification query to run after index rebuild (repeatable; bare flag verifies plan page stems)",
    )
    p_app.add_argument("--json", action="store_true", help="Emit JSON output")

    p_rb = sub.add_parser("rollback", help="Roll back an entire journal or revoke a specific bundle/prefix")
    p_rb.add_argument("--root", default=None, help="Attic workspace root")
    p_rb.add_argument("--journal", required=True, help="Path to changes-<stamp>.json journal (target-relative or absolute)")
    p_rb.add_argument(
        "--only-prefix",
        action="append",
        default=[],
        metavar="PREFIX",
        help="Optional prefix to revoke only a subset/bundle (repeatable)",
    )
    p_rb.add_argument("--force", action="store_true", help="Revoke created files even if edited after apply")
    p_rb.add_argument("--confirm-write", action="store_true", help="Per-call Write-Policy authorization")
    p_rb.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())

    if args.command == "plan":
        try:
            raw = json.loads(Path(args.spec).read_text(encoding="utf-8"))
            ops = raw.get("operations") if isinstance(raw, dict) else raw
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _emit({"status": "ERROR", "reason": f"cannot read spec: {exc}", "rc": 2}, as_json=args.json)
        res = plan_changes(root, ops if isinstance(ops, list) else [])
        if res["status"] == "PLANNED" and args.out:
            atomic_write_text(Path(args.out), json.dumps(res["plan"], indent=2, ensure_ascii=False) + "\n")
            res["plan_path"] = Path(args.out).resolve().as_posix()
        return _emit(res, as_json=args.json)

    if args.command == "plan-knowledge":
        ops: list[dict[str, Any]] = []
        op_kind = "knowledge_update" if args.update else "knowledge_create"
        for mapping in args.map:
            if "=" not in mapping:
                return _emit({"status": "ERROR", "reason": f"invalid --map (expected SRC=DEST): {mapping!r}", "rc": 2}, as_json=args.json)
            src, dest = mapping.split("=", 1)
            ops.append(
                {
                    "kind": op_kind,
                    "source": src.strip(),
                    "dest": dest.strip(),
                    "archive_source": bool(args.archive_source),
                }
            )
        res = plan_changes(root, ops)
        if res["status"] == "PLANNED":
            atomic_write_text(Path(args.out), json.dumps(res["plan"], indent=2, ensure_ascii=False) + "\n")
            res["plan_path"] = Path(args.out).resolve().as_posix()
        return _emit(res, as_json=args.json)

    if args.command == "plan-bundle":
        op_obj: dict[str, Any] = {
            "kind": "tool_bundle_promote",
            "draft_dir": args.draft_dir,
            "dest_dir": args.dest_dir,
            "purpose": args.purpose,
            "safety": args.safety,
        }
        if args.entrypoint:
            op_obj["entrypoint"] = args.entrypoint
        if args.bundle_name:
            op_obj["bundle_name"] = args.bundle_name
        res = plan_changes(root, [op_obj])
        if res["status"] == "PLANNED":
            atomic_write_text(Path(args.out), json.dumps(res["plan"], indent=2, ensure_ascii=False) + "\n")
            res["plan_path"] = Path(args.out).resolve().as_posix()
        return _emit(res, as_json=args.json)

    if args.command == "apply":
        confirm_hash = str(args.confirm_hash or "").strip()
        expect_hash = str(args.expect_hash or "").strip()
        if confirm_hash and expect_hash:
            return _emit(
                {
                    "status": "ERROR",
                    "reason": "--expect-hash and --confirm-hash are mutually exclusive (one plan, one approval semantics)",
                    "rc": 2,
                },
                as_json=args.json,
            )
        if not confirm_hash and not expect_hash:
            return _emit(
                {
                    "status": "ERROR",
                    "reason": "one of --confirm-hash (manual approval) or --expect-hash (automatic-mode integrity check) is required",
                    "rc": 2,
                },
                as_json=args.json,
            )
        try:
            plan_raw = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _emit({"status": "ERROR", "reason": f"cannot read plan file: {exc}", "rc": 2}, as_json=args.json)
        if isinstance(plan_raw, dict) and isinstance(plan_raw.get("plan"), dict) and "plan_type" not in plan_raw:
            plan_raw = plan_raw["plan"]
        res = apply_change_plan(
            root,
            plan_raw,
            confirm_hash=confirm_hash,
            confirm=bool(args.confirm_write),
            expect_hash=expect_hash or None,
            verify_recall_queries=list(args.verify_recall or []),
        )
        return _emit(res, as_json=args.json)

    # rollback
    res = rollback_changes(
        root,
        Path(args.journal),
        confirm=bool(args.confirm_write),
        only_prefixes=list(args.only_prefix or []),
        force=bool(args.force),
    )
    return _emit(res, as_json=args.json)


if __name__ == "__main__":
    sys.exit(main())
