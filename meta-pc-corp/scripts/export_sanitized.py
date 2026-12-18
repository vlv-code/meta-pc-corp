#!/usr/bin/env python3
"""Portable-export sanitizer for artifacts and multi-source context packs.

Step 15 (backlog §5) hardening: binary content is refused explicitly (never
silently skipped, never passed through); final export verification treats
REVIEW findings as blocking and never honors PRIVACY-WAIVE markers; successful
exports are marked ``SANITIZED_PENDING_REVIEW`` — mandatory human review before
external transmission, because automated regexes cannot reliably detect
internal department names, employee surnames, or business prose.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
    )
    from scripts._privacy import (
        Finding,
        PrivacyRefusal,
        SECRET_CATEGORIES,
        classify,
        sanitize_or_refuse,
    )

    # Single-source binary sniff shared with the privacy CLI (no duplication;
    # check_privacy imports no export code, so there is no cycle).
    from scripts.check_privacy import _is_binary
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
    )
    from scripts._privacy import (
        Finding,
        PrivacyRefusal,
        SECRET_CATEGORIES,
        classify,
        sanitize_or_refuse,
    )

    # Single-source binary sniff shared with the privacy CLI (no duplication;
    # check_privacy imports no export code, so there is no cycle).
    from scripts.check_privacy import _is_binary

_SKIP_WALK_DIRS = frozenset({".git", "__pycache__"})
_TRUNC_MARKER = "\n...[truncated]\n"
_REVIEW_NOTE = (
    "Mandatory human review before external transmission: automated regexes "
    "cannot reliably detect internal department names, employee surnames, or "
    "business prose."
)
_REPORT_PATH_PLACEHOLDER = "<SANITIZED_PATH>"
_BINARY_REASON = (
    "binary content cannot be sanitized for portable export; refused "
    "(never silently skipped, never passed through)"
)
_EXPERIENCE_RELS = (
    "experience/solutions.md",
    "experience/failures.md",
    "experience/observations.md",
)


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


def _verify_post_redaction(redacted: str) -> list[Finding]:
    """Mandatory final export verification pass under portable-export.

    Fail-closed posture (Step 15, backlog §5): BLOCK *and* REVIEW findings
    refuse — for external transmission REVIEW is treated as blocking. Waiver
    markers are never honored on this path: ``classify`` does not parse them
    (the repo-internal waiver demotion lives in ``check_privacy``'s audit
    layer and is disabled for export by design; see its ``--export-verification``
    mode).
    """
    findings = classify(redacted, profile="portable-export")
    return [f for f in findings if f.severity in ("BLOCK", "REVIEW")]


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= len(_TRUNC_MARKER):
        return text[:max_chars]
    cut = max_chars - len(_TRUNC_MARKER)
    prefix = text[:cut]
    # Avoid splitting a <PLACEHOLDER> token across the truncation boundary.
    last_open = prefix.rfind("<")
    last_close = prefix.rfind(">")
    if last_open > last_close:
        prefix = prefix[:last_open]
    return prefix.rstrip() + _TRUNC_MARKER


def export_artifact(
    root: Path,
    source_relpath: str,
    *,
    out_path: Path | None = None,
) -> dict[str, object]:
    """Redact a single artifact under portable-export and optionally write out_path."""
    root_res = Path(root).resolve()
    try:
        rel = normalize_relpath(source_relpath, root_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid source path: {exc}"}

    src_path = root_res / rel
    if not src_path.is_file():
        return {"status": "ERROR", "source": rel, "reason": f"source file not found: {rel}"}

    # Explicit binary refusal (Step 15, backlog §5): binary content fails closed,
    # never silently skipped and never passed through.
    # F2 (guardian h-fdefd3705ccc): OS exception text can embed absolute local
    # paths, so library-level reasons are scrubbed through the same root
    # scrubbing applied to emitted reports; the named relative source and
    # rc != 0 semantics are preserved.
    try:
        raw_bytes = src_path.read_bytes()
    except OSError as exc:
        return {
            "status": "ERROR",
            "source": rel,
            "reason": _scrub_root(f"cannot read source: {exc}", root_res),
        }
    if _is_binary(raw_bytes):
        return {"status": "REFUSED_BINARY", "source": rel, "reason": _BINARY_REASON}
    try:
        raw_text = raw_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        return {
            "status": "ERROR",
            "source": rel,
            "reason": _scrub_root(f"cannot decode source as UTF-8: {exc}", root_res),
        }

    try:
        redacted, findings = sanitize_or_refuse(raw_text, profile="portable-export")
    except PrivacyRefusal as exc:
        return {
            "status": "REFUSED_SECRET",
            "source": rel,
            "findings": _serialize_findings(exc.findings),
            "reason": str(exc),
        }

    residual_blocks = _verify_post_redaction(redacted)
    if residual_blocks:
        return {
            "status": "REFUSED_RESIDUAL_LEAK",
            "source": rel,
            "findings": _serialize_findings(residual_blocks),
            "reason": (
                "residual BLOCK/REVIEW finding detected after redaction "
                "(final export verification treats REVIEW as blocking)"
            ),
        }

    if out_path is not None:
        atomic_write_text(Path(out_path), redacted)

    return {
        "status": "EXPORTED",
        "review_status": "SANITIZED_PENDING_REVIEW",
        "review_required": True,
        "review_note": _REVIEW_NOTE,
        "source": rel,
        "redactions": len(findings),
        "content": redacted,
        "out_path": str(out_path) if out_path is not None else None,
    }


def _walk_md_candidates(
    directory: Path,
    root_res: Path,
    *,
    allow_readme_recipe: bool,
    binary_rels: list[str] | None = None,
) -> list[str]:
    if not directory.is_dir():
        return []
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
        for name in sorted(filenames):
            if Path(name).suffix.lower() != ".md":
                continue
            full = Path(dirpath) / name
            if name.lower() == "readme.md":
                if not allow_readme_recipe:
                    continue
                try:
                    readme_bytes = full.read_bytes()
                except OSError:
                    continue
                if _is_binary(readme_bytes):
                    # A binary README can never be a source recipe; when recipes
                    # are eligible here it would be a candidate -> refuse it
                    # explicitly instead of silently skipping (Step 15, §5).
                    if binary_rels is not None:
                        binary_rels.append(normalize_relpath(full, root_res))
                    continue
                try:
                    meta, _ = parse_frontmatter(readme_bytes.decode("utf-8"))
                except (OSError, UnicodeDecodeError):
                    continue
                if str(meta.get("kind", "")).strip() != "source-recipe":
                    continue
            found.append(normalize_relpath(full, root_res))
    found.sort()
    return found


def _collect_query_candidates(
    root_res: Path, query: str
) -> tuple[list[tuple[str, str]], list[str]]:
    """Score query candidates; returns ``(pages, binary_rels)``.

    Binary files encountered among the candidates are COLLECTED for explicit
    refusal (Step 15, backlog §5: never silently skipped) instead of being
    skipped by the read-error handler.
    """
    tokens = [tok.lower() for tok in re.findall(r"\S+", query) if tok.strip()]
    if not tokens:
        return [], []

    binary_rels: list[str] = []
    candidate_rels: list[str] = []
    candidate_rels.extend(
        _walk_md_candidates(
            root_res / "knowledge", root_res, allow_readme_recipe=True, binary_rels=binary_rels
        )
    )
    if (root_res / "tools" / "catalog.md").is_file():
        candidate_rels.append("tools/catalog.md")
    for exp_rel in _EXPERIENCE_RELS:
        if (root_res / exp_rel).is_file():
            candidate_rels.append(exp_rel)
    candidate_rels.extend(
        _walk_md_candidates(
            root_res / "workflows", root_res, allow_readme_recipe=False, binary_rels=binary_rels
        )
    )

    scored: list[tuple[int, int, str, str]] = []
    for rel in candidate_rels:
        path = root_res / rel
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if _is_binary(data):
            binary_rels.append(rel)
            continue
        try:
            text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            binary_rels.append(rel)
            continue
        low = text.lower()
        distinct_hits = sum(1 for tok in tokens if tok in low)
        if distinct_hits == 0:
            continue
        total_hits = sum(low.count(tok) for tok in tokens)
        scored.append((distinct_hits, total_hits, rel, text))

    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [(rel, text) for _, _, rel, text in scored], binary_rels


def export_context_pack(
    root: Path,
    *,
    relpaths: list[str] | None = None,
    query: str | None = None,
    max_chars: int = 8000,
    out_path: Path | None = None,
) -> dict[str, object]:
    """Assemble and portable-export a bounded multi-source context pack."""
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise ValueError(f"max_chars must be a positive integer, got {max_chars!r}")

    root_res = Path(root).resolve()
    pages: list[tuple[str, str]] = []

    if relpaths:
        seen: set[str] = set()
        for raw in relpaths:
            try:
                rel = normalize_relpath(raw, root_res)
            except ValueError as exc:
                return {"status": "REFUSED_PATH", "reason": f"invalid source path: {exc}"}
            if rel in seen:
                continue
            seen.add(rel)
            src = root_res / rel
            if not src.is_file():
                return {"status": "ERROR", "source": rel, "reason": f"source file not found: {rel}"}
            # F2 (guardian h-fdefd3705ccc): scrub OS exception text through the
            # same root scrubbing applied to emitted reports (see export_artifact).
            try:
                data = src.read_bytes()
            except OSError as exc:
                return {
                    "status": "ERROR",
                    "source": rel,
                    "reason": _scrub_root(f"cannot read source: {exc}", root_res),
                }
            if _is_binary(data):
                return {"status": "REFUSED_BINARY", "source": rel, "reason": _BINARY_REASON}
            try:
                text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            except UnicodeDecodeError as exc:
                return {
                    "status": "ERROR",
                    "source": rel,
                    "reason": _scrub_root(f"cannot decode source: {exc}", root_res),
                }
            pages.append((rel, text))
    elif query and query.strip():
        pages, binary_rels = _collect_query_candidates(root_res, query)
        if binary_rels:
            # Fail closed before assembly: any binary among the candidates
            # refuses the pack, named (Step 15, backlog §5).
            return {
                "status": "REFUSED_BINARY",
                "source": binary_rels[0],
                "binary_sources": binary_rels,
                "reason": _BINARY_REASON,
            }
    else:
        return {"status": "EMPTY", "sources": [], "content": ""}

    if not pages:
        return {"status": "EMPTY", "sources": [], "content": ""}

    # Fail closed if ANY selected page contains secrets even beyond max_chars.
    for rel, text in pages:
        secret_findings = [
            f for f in classify(text, profile="portable-export") if f.category in SECRET_CATEGORIES
        ]
        if secret_findings:
            return {
                "status": "REFUSED_SECRET",
                "source": rel,
                "findings": _serialize_findings(secret_findings),
                "reason": "secret finding(s) present in selected source; export refused",
            }

    sections = [f"## Source: {rel}\n\n{text.strip()}\n" for rel, text in pages]
    combined = "\n".join(sections)

    try:
        redacted_full, findings = sanitize_or_refuse(combined, profile="portable-export")
    except PrivacyRefusal as exc:
        return {
            "status": "REFUSED_SECRET",
            "findings": _serialize_findings(exc.findings),
            "reason": str(exc),
        }

    redacted = _truncate_text(redacted_full, max_chars)

    residual_blocks = _verify_post_redaction(redacted)
    if residual_blocks:
        return {
            "status": "REFUSED_RESIDUAL_LEAK",
            "findings": _serialize_findings(residual_blocks),
            "reason": (
                "residual BLOCK/REVIEW finding detected after redaction "
                "(final export verification treats REVIEW as blocking)"
            ),
        }

    if out_path is not None:
        atomic_write_text(Path(out_path), redacted)

    return {
        "status": "EXPORTED",
        "review_status": "SANITIZED_PENDING_REVIEW",
        "review_required": True,
        "review_note": _REVIEW_NOTE,
        "sources": [rel for rel, _ in pages],
        "redactions": len(findings),
        "content": redacted,
        "out_path": str(out_path) if out_path is not None else None,
    }


def _sanitize_report_path(raw: str) -> str:
    """Absolute local paths never appear verbatim in export reports (backlog §5).

    Report hygiene: the CLI report layer replaces absolute paths (which can
    carry LOCAL_USER_PATH-class data) with a fixed placeholder. Workspace-
    relative paths carry no local-environment information and stay as-is.
    """
    if raw and Path(raw).is_absolute():
        return _REPORT_PATH_PLACEHOLDER
    return raw


def _scrub_root(message: str, root: Path) -> str:
    """Replace every spelling of ``root`` with the report path placeholder.

    Windows quirk: ``str(OSError)`` renders the filename through ``repr`` and
    doubles backslashes, so the plain ``str(root)`` form never matches inside
    exception text; the escaped variant must be scrubbed too (F2).
    """
    root_res = Path(root)
    variants = {
        str(root_res),
        root_res.as_posix(),
        str(root_res).replace("\\", "\\\\"),
        root_res.as_posix().replace("\\", "\\\\"),
    }
    for variant in variants:
        if variant:
            message = message.replace(variant, _REPORT_PATH_PLACEHOLDER)
    return message


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[EXPORT-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="export_sanitized",
        description="Portable-export sanitizer for artifacts and context packs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_art = sub.add_parser("artifact", help="Export a single sanitized artifact")
    p_art.add_argument("--root", default=None, help="Attic workspace root")
    p_art.add_argument("--path", required=True, help="Relative path inside workspace")
    p_art.add_argument("--out", default=None, help="Optional output file path")
    p_art.add_argument("--json", action="store_true", help="Emit JSON output")

    p_pack = sub.add_parser("context-pack", help="Export a sanitized multi-source context pack")
    p_pack.add_argument("--root", default=None, help="Attic workspace root")
    p_pack.add_argument("--files", action="append", default=None, help="Comma-separated relpaths")
    p_pack.add_argument("--query", default=None, help="Case-insensitive search query")
    p_pack.add_argument("--max-chars", type=int, default=8000, help="Maximum output length (default: 8000)")
    p_pack.add_argument("--out", default=None, help="Optional output file path")
    p_pack.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit_error(
            f"root directory does not exist: {_sanitize_report_path(str(root))}",
            as_json=args.json,
            rc=2,
        )

    out_path = Path(args.out) if args.out else None

    try:
        if args.command == "artifact":
            result = export_artifact(root, args.path, out_path=out_path)
        else:
            relpaths: list[str] | None = None
            if args.files:
                parsed: list[str] = []
                for chunk in args.files:
                    for part in chunk.split(","):
                        cleaned = part.strip()
                        if cleaned:
                            parsed.append(cleaned)
                relpaths = parsed or None
            result = export_context_pack(
                root,
                relpaths=relpaths,
                query=args.query,
                max_chars=args.max_chars,
                out_path=out_path,
            )
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error(_scrub_root(str(exc), root), as_json=args.json, rc=2)

    status = str(result.get("status", "ERROR"))
    if status == "EXPORTED":
        rc = 0
    elif status.startswith("REFUSED_") or status == "EMPTY":
        rc = 1
    else:
        rc = 2

    # Report hygiene (backlog §5): the emitted report never carries raw absolute
    # local paths; the library result keeps the caller-provided value untouched.
    report = dict(result)
    raw_out = report.get("out_path")
    if isinstance(raw_out, str) and raw_out:
        report["out_path"] = _sanitize_report_path(raw_out)

    if args.json:
        print(json.dumps({**report, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        if rc == 0:
            if out_path is not None:
                print(
                    f"[EXPORT] status=EXPORTED review_status={report.get('review_status')} "
                    f"out={report.get('out_path')} redactions={report.get('redactions', 0)}"
                )
            else:
                print(str(result.get("content", "")))
        else:
            msg = result.get("reason") or status
            sys.stderr.write(f"[EXPORT-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
