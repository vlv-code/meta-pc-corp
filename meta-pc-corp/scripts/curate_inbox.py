#!/usr/bin/env python3
"""Inbox triage, draft syntax/privacy validation, promotion, and archival CLI."""
from __future__ import annotations

import argparse
import ast
import datetime
import json
import os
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
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, classify, sanitize_or_refuse
    from scripts._realstate import non_empty_text
    from scripts._toolcards import canonical_sha256_text, card_rel_for
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index, collect_book_state
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, classify, sanitize_or_refuse
    from scripts._realstate import non_empty_text
    from scripts._toolcards import canonical_sha256_text, card_rel_for
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index, collect_book_state

_BINARY_SNIFF_BYTES = 8192
_SKIP_WALK_DIRS = frozenset({".git", "__pycache__"})
_IGNORED_FILENAMES = frozenset({"readme.md", ".gitkeep"})
_STRUCTURAL_ROOT_READMES = frozenset({"inbox/readme.md", "tools/drafts/readme.md"})


def _is_structural_ignored(rel: str) -> bool:
    """Protect structural root READMEs and .gitkeep, while allowing nested README.md files."""
    norm = rel.replace("\\", "/").lower()
    if Path(norm).name == ".gitkeep":
        return True
    return norm in _STRUCTURAL_ROOT_READMES
_NEWLINES_RE = re.compile(r"[\r\n]+")
_COMMENT_META_RE = re.compile(r"^\s*#\s*([A-Za-z0-9_-]+)\s*:\s*(.*)$")
_STATUS_DRAFT_LINE_RE = re.compile(r"^(\s*#\s*status\s*:\s*)draft\b(.*)$", re.IGNORECASE)
_FM_STATUS_DRAFT_RE = re.compile(r"^(\s*status\s*:\s*)draft\b(.*)$", re.IGNORECASE)

_CANONICAL_CATALOG_HEADER = (
    "# Verified Tools Catalog\n\n"
    "Only reviewed, verified scripts and utilities belong here. "
    "Experimental work belongs in `tools/drafts/`.\n\n"
    "| Name | Path | Purpose | Safety | Status |\n"
    "| --- | --- | --- | --- | --- |\n"
)


def _is_binary(data: bytes) -> bool:
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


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


def _walk_curate_files(directory: Path, root: Path) -> list[tuple[Path, str]]:
    if not directory.is_dir():
        return []
    found: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            rel = normalize_relpath(full, root)
            if _is_structural_ignored(rel):
                continue
            found.append((full, rel))
    found.sort(key=lambda pair: pair[1])
    return found


def _check_draft_metadata(text: str) -> bool:
    meta, _ = parse_frontmatter(text)
    if meta:
        status_val = meta.get("status")
        purpose_val = meta.get("purpose")
        if (
            isinstance(status_val, str)
            and status_val.strip().lower() == "draft"
            and isinstance(purpose_val, str)
            and bool(purpose_val.strip())
        ):
            return True

    has_status_draft = False
    has_purpose = False
    checked = 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if checked >= 30:
            break
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("#"):
            break
        checked += 1
        if stripped.startswith("#!"):
            continue
        m = _COMMENT_META_RE.match(line)
        if not m:
            continue
        key = m.group(1).strip().lower()
        val = m.group(2).strip()
        if key == "status" and val.lower() == "draft":
            has_status_draft = True
        elif key == "purpose" and val:
            has_purpose = True
    return has_status_draft and has_purpose


def _update_draft_status_to_verified(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    # Update YAML frontmatter status if present
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                break
            m_fm = _FM_STATUS_DRAFT_RE.match(lines[idx])
            if m_fm:
                lines[idx] = f"{m_fm.group(1)}verified{m_fm.group(2)}"
                return "\n".join(lines)

    # Otherwise update leading `# status: draft` comment lines
    for idx, line in enumerate(lines[:30]):
        stripped = line.strip()
        if not stripped or stripped.startswith("#!"):
            continue
        if not stripped.startswith("#"):
            break
        m = _STATUS_DRAFT_LINE_RE.match(line)
        if m:
            lines[idx] = f"{m.group(1)}verified{m.group(2)}"
    return "\n".join(lines)


def _clean_cell(value: str) -> str:
    collapsed = _NEWLINES_RE.sub(" ", value.strip()).strip()
    return collapsed.replace("|", r"\|")


def _write_curate_report(root: Path, action: str, payload: dict[str, object]) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    candidate_rel = f"{ATTIC_DIR}/reports/curate-{stamp}.json"
    candidate = root / candidate_rel
    seq = 2
    while candidate.exists():
        candidate_rel = f"{ATTIC_DIR}/reports/curate-{stamp}-{seq}.json"
        candidate = root / candidate_rel
        seq += 1

    body = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "curate",
        "action": action,
        "generated_at": utc_now_iso(),
        **payload,
    }
    atomic_write_text(candidate, json.dumps(body, indent=2, ensure_ascii=False) + "\n")
    return candidate_rel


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


def scan_inbox_and_drafts(root: Path) -> dict[str, object]:
    """Scan inbox/** and tools/drafts/** for syntax, metadata, privacy, and stale recipes."""
    root_res = Path(root).resolve()

    inbox_entries: list[dict[str, object]] = []
    for path, rel in _walk_curate_files(root_res / "inbox", root_res):
        data = path.read_bytes()
        is_bin = _is_binary(data)
        if is_bin:
            findings_list: list[Finding] = []
        else:
            text = data.decode("utf-8")
            findings_list = classify(text, profile="corp-attic")
        blocks = sum(1 for f in findings_list if f.severity == "BLOCK")
        reviews = sum(1 for f in findings_list if f.severity == "REVIEW")
        inbox_entries.append(
            {
                "path": rel,
                "size_bytes": len(data),
                "is_binary": is_bin,
                "privacy_blocks": blocks,
                "privacy_reviews": reviews,
                "findings": _serialize_findings(findings_list),
            }
        )

    draft_entries: list[dict[str, object]] = []
    for path, rel in _walk_curate_files(root_res / "tools" / "drafts", root_res):
        data = path.read_bytes()
        is_bin = _is_binary(data)
        syntax_ok = False
        syntax_error: str | None = None
        has_metadata = False
        findings_list = []

        if is_bin:
            syntax_error = "binary or non-UTF-8 file"
        else:
            text = data.decode("utf-8")
            findings_list = classify(text, profile="corp-attic")
            has_metadata = _check_draft_metadata(text)
            if path.suffix.lower() == ".py":
                try:
                    ast.parse(text)
                    syntax_ok = True
                except (SyntaxError, ValueError) as exc:
                    lineno = getattr(exc, "lineno", None)
                    msg = getattr(exc, "msg", None) or str(exc)
                    syntax_error = f"line {lineno}: {msg}" if lineno else str(msg)
            else:
                if text.strip():
                    syntax_ok = True
                else:
                    syntax_error = "empty script file"

        blocks = sum(1 for f in findings_list if f.severity == "BLOCK")
        reviews = sum(1 for f in findings_list if f.severity == "REVIEW")
        draft_entries.append(
            {
                "path": rel,
                "size_bytes": len(data),
                "is_binary": is_bin,
                "syntax_ok": syntax_ok,
                "syntax_error": syntax_error,
                "has_metadata": has_metadata,
                "privacy_blocks": blocks,
                "privacy_reviews": reviews,
                "findings": _serialize_findings(findings_list),
                "ready_for_promotion": bool(syntax_ok and blocks == 0),
            }
        )

    state = collect_book_state(root_res)
    return {
        "status": "OK",
        "inbox": inbox_entries,
        "drafts": draft_entries,
        "stale_recipes": list(state.get("stale_recipes", [])),  # type: ignore[arg-type]
        # Backlog §6: card-integrity surfacing on the curation read path
        # (computed once by collect_book_state).
        "unverified_tools": list(state.get("unverified_tools", [])),  # type: ignore[arg-type]
        "invalid_tool_cards": list(state.get("invalid_tool_cards", [])),  # type: ignore[arg-type]
    }


def _validate_target_filename(name: str) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return "target_name must be a non-empty filename"
    cleaned = name.strip()
    if (
        "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or cleaned in (".", "..")
        or ".." in Path(cleaned).parts
        or Path(cleaned).name != cleaned
        or cleaned.lower() in _IGNORED_FILENAMES
    ):
        return f"invalid target filename: {name!r}"
    return None


@workspace_lock
def promote_draft(
    root: Path,
    draft_relpath: str,
    *,
    target_name: str,
    purpose: str,
    safety: str = "read-only",
    write_log: dict[str, object] | None = None,
    confirm: bool = False,
) -> dict[str, object]:
    """Validate, privacy-check, promote a draft into tools/scripts/, and update catalog.

    ``write_log`` (v1.2 §B / s2): a Write-Policy authorization fragment merged
    into the report payload AND the returned report for honest visibility.
    ``confirm`` (s4 library enforcement, Assignment 4): the Write-Policy gate
    now lives INSIDE the library (fail-closed) — a bare call under an active
    deny policy is REFUSED before any mutation; the CLI keeps gate-before-lock
    and passes confirm through. When the caller supplies no fragment, the
    library computes it from its own gate, so an authorized bare call still
    carries it (an inactive-policy workspace stays byte-identical).
    """
    root_res = Path(root).resolve()
    # s4 (library enforcement, Assignment 4): Write-Policy gate INSIDE the library
    # mutator (fail-closed); general scope; the CLI keeps gate-before-lock and
    # passes confirm through.
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    if write_log is None:
        write_log = write_log_fragment(auth)

    try:
        src_rel = normalize_relpath(draft_relpath, root_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid draft path: {exc}"}

    if not src_rel.startswith("tools/drafts/") or _is_structural_ignored(src_rel):
        return {
            "status": "REFUSED_PATH",
            "source": src_rel,
            "reason": "draft must be inside tools/drafts/",
        }

    src_path = root_res / src_rel
    if not src_path.is_file():
        return {
            "status": "REFUSED_PATH",
            "source": src_rel,
            "reason": f"draft file does not exist: {src_rel}",
        }

    name_err = _validate_target_filename(target_name)
    if name_err:
        return {"status": "REFUSED_PATH", "source": src_rel, "reason": name_err}

    clean_name = target_name.strip()
    dest_rel = f"tools/scripts/{clean_name}"
    dest_path = root_res / dest_rel
    if dest_path.exists():
        return {
            "status": "REFUSED_EXISTS",
            "source": src_rel,
            "destination": dest_rel,
            "reason": f"destination already exists: {dest_rel}",
        }

    if not isinstance(purpose, str) or not purpose.strip():
        raise ValueError("purpose must be a non-empty string")
    if not isinstance(safety, str) or not safety.strip():
        raise ValueError("safety must be a non-empty string")

    raw_bytes = src_path.read_bytes()
    if _is_binary(raw_bytes):
        return {
            "status": "REFUSED_SYNTAX",
            "source": src_rel,
            "reason": "draft is binary or non-UTF-8",
        }
    raw_text = raw_bytes.decode("utf-8")

    is_python = src_path.suffix.lower() == ".py" or dest_path.suffix.lower() == ".py"
    if is_python:
        try:
            ast.parse(raw_text)
        except (SyntaxError, ValueError) as exc:
            lineno = getattr(exc, "lineno", None)
            msg = getattr(exc, "msg") or str(exc)
            detail = f"line {lineno}: {msg}" if lineno is not None else msg
            return {
                "status": "REFUSED_SYNTAX",
                "source": src_rel,
                "reason": f"Python syntax check failed: {detail}",
            }
        if not non_empty_text(raw_text):
            # D2/R2 (adjudicated H3, seed 1): the empty guard covers the
            # PYTHON branch — an empty module is valid syntax but NEVER
            # usable (the former elif hole; whitespace-only counts as empty).
            return {
                "status": "REFUSED_SYNTAX",
                "source": src_rel,
                "reason": "draft script is empty",
            }
    elif not raw_text.strip():
        return {
            "status": "REFUSED_SYNTAX",
            "source": src_rel,
            "reason": "draft script is empty",
        }

    new_text = _update_draft_status_to_verified(raw_text)
    if new_text and not new_text.endswith("\n"):
        new_text += "\n"

    try:
        sanitize_or_refuse(new_text, profile="corp-attic")
    except PrivacyRefusal as exc:
        return {
            "status": "REFUSED_PRIVACY",
            "source": src_rel,
            "findings": _serialize_findings(exc.findings),
            "reason": str(exc),
        }

    stem_clean = _clean_cell(Path(clean_name).stem)
    purpose_clean = _clean_cell(purpose)
    safety_clean = _clean_cell(safety)
    if not (stem_clean and purpose_clean and safety_clean):
        raise ValueError("catalog fields must remain non-empty after normalization")

    row_str = f"| {stem_clean} | `{dest_rel}` | {purpose_clean} | {safety_clean} | verified |"

    catalog_path = root_res / "tools" / "catalog.md"
    if catalog_path.is_file():
        existing_cat = catalog_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        base_cat = existing_cat.rstrip("\n")
        new_catalog = f"{base_cat}\n{row_str}\n" if base_cat.strip() else f"{_CANONICAL_CATALOG_HEADER}{row_str}\n"
    else:
        new_catalog = f"{_CANONICAL_CATALOG_HEADER}{row_str}\n"

    # Backlog §6: the promotion also stores the tool lifecycle card with the
    # canonical sha256 baseline of the promoted bytes (schema + policy:
    # scripts/_toolcards.py).
    card_rel = card_rel_for(dest_rel)
    card = {
        "name": Path(clean_name).stem,
        "version": "1.0.0",
        "platform": "any",
        "status": "verified",
        "safety": safety.strip(),
        "requires": [],
        "tags": [],
        "purpose": purpose.strip(),
        "last_verified": today_iso(),
        "successful_runs": 0,
        "failed_runs": 0,
        "sha256": canonical_sha256_text(new_text),
    }
    card_text = json.dumps(card, indent=2, ensure_ascii=False) + "\n"

    # Post-normalization privacy check on formatted catalog row, card & document BEFORE any write
    try:
        sanitize_or_refuse(row_str, profile="corp-attic")
        sanitize_or_refuse(new_catalog, profile="corp-attic")
        sanitize_or_refuse(card_text, profile="corp-attic")
    except PrivacyRefusal as exc:
        return {
            "status": "REFUSED_PRIVACY",
            "source": src_rel,
            "findings": _serialize_findings(exc.findings),
            "reason": str(exc),
        }

    atomic_write_text(dest_path, new_text)
    atomic_write_text(catalog_path, new_catalog)
    atomic_write_text(root_res / card_rel, card_text)
    src_path.unlink()

    build_index(root_res, write=True)
    report_rel = _write_curate_report(
        root_res,
        "promote",
        {
            "source": src_rel,
            "destination": dest_rel,
            "catalog_updated": True,
            "card": card_rel,
            **(write_log or {}),
        },
    )

    return {
        "status": "PROMOTED",
        "source": src_rel,
        "destination": dest_rel,
        "catalog_updated": True,
        "card": card_rel,
        "report_path": report_rel,
        **(write_log or {}),
    }


@workspace_lock
def archive_item(root: Path, relpath: str, *, confirm: bool = False) -> dict[str, object]:
    """Non-destructively move an inbox or draft file into archive/inbox/."""
    # s4 family, A16 expansion (wave 6, operator ruling (a)): the Write-Policy
    # gate is enforced HERE, fail-closed — a bare call refuses before any path
    # resolution, read, or mutation (the CLI keeps its own gate and passes
    # confirm through; the promote_draft branch is the in-module precedent).
    root_res = Path(root).resolve()
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    try:
        src_rel = normalize_relpath(relpath, root_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid archive path: {exc}"}

    in_inbox = src_rel.startswith("inbox/")
    in_drafts = src_rel.startswith("tools/drafts/")
    if not (in_inbox or in_drafts) or _is_structural_ignored(src_rel):
        return {
            "status": "REFUSED_PATH",
            "source": src_rel,
            "reason": "archive source must be inside inbox/ or tools/drafts/",
        }

    src_path = root_res / src_rel
    if not src_path.is_file():
        return {
            "status": "REFUSED_PATH",
            "source": src_rel,
            "reason": f"archive source does not exist: {src_rel}",
        }

    day_prefix = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    stem = src_path.stem
    suffix = src_path.suffix
    dest_rel = f"archive/inbox/{day_prefix}-{src_path.name}"
    dest_path = root_res / dest_rel
    counter = 2
    while dest_path.exists():
        dest_rel = f"archive/inbox/{day_prefix}-{stem}-{counter}{suffix}"
        dest_path = root_res / dest_rel
        counter += 1

    raw_bytes = src_path.read_bytes()
    if _is_binary(raw_bytes):
        _atomic_write_bytes(dest_path, raw_bytes)
    else:
        text = raw_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        atomic_write_text(dest_path, text)
    src_path.unlink()

    build_index(root_res, write=True)
    report_rel = _write_curate_report(
        root_res,
        "archive",
        {"source": src_rel, "destination": dest_rel},
    )
    return {
        "status": "ARCHIVED",
        "source": src_rel,
        "destination": dest_rel,
        "report_path": report_rel,
        **_fragment,
    }


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[CURATE-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="curate_inbox",
        description="Inbox/draft scanner, promoter, and archiver for meta-pc-corp.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan inbox/ and tools/drafts/")
    p_scan.add_argument("--root", default=None, help="Attic workspace root")
    p_scan.add_argument("--json", action="store_true", help="Emit JSON output")

    p_promote = sub.add_parser("promote", help="Promote a draft from tools/drafts/ to tools/scripts/")
    p_promote.add_argument("--root", default=None, help="Attic workspace root")
    p_promote.add_argument("--draft", required=True, help="Relative path under tools/drafts/")
    p_promote.add_argument("--name", required=True, help="Target filename under tools/scripts/")
    p_promote.add_argument("--purpose", required=True, help="Catalog purpose description")
    p_promote.add_argument("--safety", default="read-only", help="Safety classification (default: read-only)")
    p_promote.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this promotion under `Write Policy: deny`; logged in the result "
        "and the report.",
    )
    p_promote.add_argument("--json", action="store_true", help="Emit JSON output")

    p_archive = sub.add_parser("archive", help="Archive an inbox/ or tools/drafts/ file")
    p_archive.add_argument("--root", default=None, help="Attic workspace root")
    p_archive.add_argument("--path", required=True, help="Relative path under inbox/ or tools/drafts/")
    p_archive.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this archive move under `Write Policy: deny`; logged in the result.",
    )
    p_archive.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit_error(f"root directory does not exist: {root}", as_json=args.json, rc=2)

    try:
        if args.command == "scan":
            result = scan_inbox_and_drafts(root)
        elif args.command == "promote":
            # v1.2 §B (s2): Write-Policy gate BEFORE any mutation (activation:
            # engages when policies/work.md exists); the refusal flows through
            # the standard REFUSED_* rc mapping and names the authorization path.
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                result = promote_draft(
                    root,
                    args.draft,
                    target_name=args.name,
                    purpose=args.purpose,
                    safety=args.safety,
                    write_log=write_log_fragment(auth),
                    confirm=bool(args.confirm_write),
                )
                result.update(write_log_fragment(auth))
        else:
            # A16 expansion (wave 6): same two-layer shape as the promote
            # branch — CLI gate BEFORE any mutation, confirm passes through,
            # the library now enforces the same gate fail-closed.
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                archive_log = write_log_fragment(auth)
                result = archive_item(root, args.path, confirm=bool(args.confirm_write))
                result.update(archive_log)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)

    status = str(result.get("status", "ERROR"))
    if status in ("OK", "PROMOTED", "ARCHIVED"):
        rc = 0
    elif status.startswith("REFUSED_"):
        rc = 1
    else:
        rc = 2

    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        if rc == 0:
            print(f"[CURATE] status={status}")
        else:
            sys.stderr.write(f"[CURATE-{status}] {result.get('reason', status)}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
