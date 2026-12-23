#!/usr/bin/env python3
"""Portable-export sanitizer for artifacts and multi-source context packs.

Step 15 (backlog §5) hardening: binary content is refused explicitly (never
silently skipped, never passed through); final export verification treats
REVIEW findings as blocking and never honors PRIVACY-WAIVE markers; successful
exports are marked ``SANITIZED_PENDING_REVIEW`` — mandatory human review before
external transmission, because automated regexes cannot reliably detect
internal department names, employee surnames, or business prose.

v1.3 E1 (backlog §A2) export protection: (1) an output-vs-ALL-inputs guard —
the resolved output may never collide with a source (refusal, zero mutations,
no partial artifacts), and overwriting an existing foreign file requires the
explicit opt-in (``allow_overwrite`` / ``--allow-overwrite``); (2) full-response
sanitization with deterministic safe aliases — identifier-bearing workspace
paths are replaced by a pure hash alias across every field and both export
modes, extending the F2 ``_scrub_root`` discipline to path metadata.
"""
from __future__ import annotations

import argparse
import hashlib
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

    from scripts._workpolicy import authorize_write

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

    from scripts._workpolicy import authorize_write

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


# -- v1.3 E1: response aliases + output guard ---------------------------------

_ALIAS_PREFIX = "export-page-"


def _response_alias(rel: str) -> str:
    """Deterministic safe alias for identifier-bearing response paths (v1.3 E1).

    ``classify`` on the workspace-relative path detects identifier-class forms
    (email/account/token-style fragments in file names). When found, the
    ENTIRE relpath is replaced by a hash-derived alias — a pure function of the
    relpath, so the same input yields the same alias across every field and
    across artifact / context-pack (no cross-call state, no ordinal drift).
    Clean paths pass through unchanged, keeping export reports readable for
    normal pages. Extends the F2 ``_scrub_root`` discipline to path metadata
    (backlog §A2 treatment item 2).
    """
    if not classify(rel, profile="portable-export"):
        return rel
    digest = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:12]
    suffix = Path(rel).suffix
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,6}", suffix):
        suffix = ""
    return f"{_ALIAS_PREFIX}{digest}{suffix}"


def _guard_output(
    out_path: Path,
    input_paths: list[Path],
    *,
    allow_overwrite: bool,
) -> dict[str, object] | None:
    """E1 output guard — runs BEFORE any write; every path here is zero-mutation.

    (1) Collision: the resolved output equals (or is hardlinked to) ANY input —
    refusing to overwrite a source page with its own sanitized copy (§A2 item
    1: out==in must refuse, never overwrite the original).
    (2) Foreign existing: the output already exists and is not an input —
    overwriting requires the explicit opt-in (``allow_overwrite`` /
    ``--allow-overwrite``); default refusal with zero writes.
    """
    out_res = Path(out_path)
    out_resolved = out_res.resolve()
    for inp in input_paths:
        if out_resolved == inp.resolve():
            return {
                "status": "REFUSED_OUTPUT_COLLISION",
                "reason": "output path resolves to one of the export inputs — refusing "
                "to overwrite a source page with its own sanitized copy (v1.3 E1)",
            }
        if out_res.is_file() and inp.is_file():
            try:
                if os.path.samefile(out_res, inp):
                    return {
                        "status": "REFUSED_OUTPUT_COLLISION",
                        "reason": "output path is hardlinked to one of the export inputs — "
                        "refusing to overwrite a source page with its own sanitized copy (v1.3 E1)",
                    }
            except OSError:
                pass
    if out_res.exists() and not allow_overwrite:
        return {
            "status": "REFUSED_OVERWRITE",
            "reason": "output file already exists and is not an export input — overwriting "
            "an existing file requires the explicit opt-in (--allow-overwrite / "
            "allow_overwrite=True); refusing with zero writes (v1.3 E1)",
        }
    return None


def export_artifact(
    root: Path,
    source_relpath: str,
    *,
    out_path: Path | None = None,
    allow_overwrite: bool = False,
    confirm: bool = False,
) -> dict[str, object]:
    """Redact a single artifact under portable-export and optionally write out_path.

    v1.3 E1: ``out_path`` is guarded against collision with the source and
    against overwriting an existing foreign file (explicit opt-in
    ``allow_overwrite``); the response carries deterministic safe aliases for
    identifier-bearing paths.
    """
    root_res = Path(root).resolve()
    # A16 (wave 6, operator ruling (a)) — per-surface binding decision: the
    # directive gate is CONDITIONAL on the in-workspace output class. An
    # in-ws out_path would create workspace content under deny (the
    # demonstrated bypass) -> authorize_write FIRST (JC-5 ordering: before
    # any read or mutation). EXTERNAL out_path targets stay convention-sound
    # (explicit operator argument; the workspace stays read-only during
    # export; the E1 collision guard is unchanged). The CLI calls the library
    # in-process, so the library entry is the single enforcement point.
    if out_path is not None:
        out_gate = Path(out_path).resolve()
        if out_gate == root_res or root_res in out_gate.parents:
            auth = authorize_write(root_res, confirm=confirm, scope="general")
            if not auth["allowed"]:
                return dict(auth["refusal"])

    try:
        rel = normalize_relpath(source_relpath, root_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": _refused_path_reason(exc)}

    src_path = root_res / rel
    if not src_path.is_file():
        aliased_src = _response_alias(rel)
        return {
            "status": "ERROR",
            "source": aliased_src,
            "reason": f"source file not found: {aliased_src}",
        }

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
            "source": _response_alias(rel),
            "reason": _scrubbed_source_reason("cannot read source", exc, rel, root_res),
        }
    if _is_binary(raw_bytes):
        return {
            "status": "REFUSED_BINARY",
            "source": _response_alias(rel),
            "reason": _BINARY_REASON,
        }
    try:
        raw_text = raw_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        return {
            "status": "ERROR",
            "source": _response_alias(rel),
            "reason": _scrubbed_source_reason("cannot decode source as UTF-8", exc, rel, root_res),
        }

    try:
        redacted, findings = sanitize_or_refuse(raw_text, profile="portable-export")
    except PrivacyRefusal as exc:
        return {
            "status": "REFUSED_SECRET",
            "source": _response_alias(rel),
            "findings": _serialize_findings(exc.findings),
            "reason": str(exc),
        }

    residual_blocks = _verify_post_redaction(redacted)
    if residual_blocks:
        return {
            "status": "REFUSED_RESIDUAL_LEAK",
            "source": _response_alias(rel),
            "findings": _serialize_findings(residual_blocks),
            "reason": (
                "residual BLOCK/REVIEW finding detected after redaction "
                "(final export verification treats REVIEW as blocking)"
            ),
        }

    if out_path is not None:
        guard = _guard_output(Path(out_path), [src_path], allow_overwrite=allow_overwrite)
        if guard is not None:
            return {**guard, "source": _response_alias(rel)}
        atomic_write_text(Path(out_path), redacted)

    return {
        "status": "EXPORTED",
        "review_status": "SANITIZED_PENDING_REVIEW",
        "review_required": True,
        "review_note": _REVIEW_NOTE,
        "source": _response_alias(rel),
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
    allow_overwrite: bool = False,
    confirm: bool = False,
) -> dict[str, object]:
    """Assemble and portable-export a bounded multi-source context pack.

    v1.3 E1: ``out_path`` is guarded against collision with ANY selected page
    and against overwriting an existing foreign file (explicit opt-in
    ``allow_overwrite``); every response field carries deterministic safe
    aliases for identifier-bearing paths.
    """
    # A16 (wave 6): the in-workspace output class is directive-gated (mirror
    # of the export_artifact block — per-surface binding decision); external
    # targets stay convention-sound. The gate fires before any argument
    # validation, read, or mutation (JC-5 ordering).
    if out_path is not None:
        root_gate = Path(root).resolve()
        out_gate = Path(out_path).resolve()
        if out_gate == root_gate or root_gate in out_gate.parents:
            auth = authorize_write(root_gate, confirm=confirm, scope="general")
            if not auth["allowed"]:
                return dict(auth["refusal"])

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
                return {"status": "REFUSED_PATH", "reason": _refused_path_reason(exc)}
            if rel in seen:
                continue
            seen.add(rel)
            src = root_res / rel
            if not src.is_file():
                aliased_src = _response_alias(rel)
                return {
                    "status": "ERROR",
                    "source": aliased_src,
                    "reason": f"source file not found: {aliased_src}",
                }
            # F2 (guardian h-fdefd3705ccc): scrub OS exception text through the
            # same root scrubbing applied to emitted reports (see export_artifact).
            # Bug 4 (h-31050a5808cf): the emitted source is ALIASED and the
            # exception-text residue alias-substitutes the rel spellings.
            try:
                data = src.read_bytes()
            except OSError as exc:
                return {
                    "status": "ERROR",
                    "source": _response_alias(rel),
                    "reason": _scrubbed_source_reason("cannot read source", exc, rel, root_res),
                }
            if _is_binary(data):
                return {
                    "status": "REFUSED_BINARY",
                    "source": _response_alias(rel),
                    "reason": _BINARY_REASON,
                }
            try:
                text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            except UnicodeDecodeError as exc:
                return {
                    "status": "ERROR",
                    "source": _response_alias(rel),
                    "reason": _scrubbed_source_reason("cannot decode source", exc, rel, root_res),
                }
            pages.append((rel, text))
    elif query and query.strip():
        pages, binary_rels = _collect_query_candidates(root_res, query)
        if binary_rels:
            # Fail closed before assembly: any binary among the candidates
            # refuses the pack, named (Step 15, backlog §5).
            return {
                "status": "REFUSED_BINARY",
                "source": _response_alias(binary_rels[0]),
                "binary_sources": [_response_alias(r) for r in binary_rels],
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
                "source": _response_alias(rel),
                "findings": _serialize_findings(secret_findings),
                "reason": "secret finding(s) present in selected source; export refused",
            }

    sections = [
        f"## Source: {_response_alias(rel)}\n\n{text.strip()}\n" for rel, text in pages
    ]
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
        guard = _guard_output(
            Path(out_path),
            [root_res / rel for rel, _ in pages],
            allow_overwrite=allow_overwrite,
        )
        if guard is not None:
            return {**guard, "sources": [_response_alias(rel) for rel, _ in pages]}
        atomic_write_text(Path(out_path), redacted)

    return {
        "status": "EXPORTED",
        "review_status": "SANITIZED_PENDING_REVIEW",
        "review_required": True,
        "review_note": _REVIEW_NOTE,
        "sources": [_response_alias(rel) for rel, _ in pages],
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


def _scrubbed_source_reason(prefix: str, exc: BaseException, rel: str, root_res: Path) -> str:
    """F2 root-scrub + Bug 4 aliasing of an emitted read/decode reason.

    OS exception text can carry the source path itself; after the root is
    replaced, every spelling of ``rel`` is routed through the response
    alias — an identifier-class filename must not survive as a
    root-scrubbed residue (h-31050a5808cf). Clean paths alias-pass-through:
    the substitution is skipped entirely, keeping the F2 text byte-identical.
    """
    text = _scrub_root(f"{prefix}: {exc}", root_res)
    alias = _response_alias(rel)
    if alias != rel:
        for variant in (rel.replace("/", "\\\\"), rel.replace("/", "\\"), rel):
            if variant:
                text = text.replace(variant, alias)
    return text


def _refused_path_reason(exc: ValueError) -> str:
    """REFUSED_PATH reason WITHOUT echoing the exception text.

    Bug 4 audit (h-31050a5808cf, same-class extension): ``Path.relative_to``'s
    ValueError embeds the resolved ABSOLUTE path (LOCAL_USER_PATH class);
    export responses never carry it (backlog §5 report hygiene). The NUL
    rejection is our own static text — it stays diagnosable.
    """
    if "NUL byte" in str(exc):
        return "invalid source path: path contains NUL byte"
    return (
        "invalid source path: traversal or malformed input "
        "(exception text withheld from export responses)"
    )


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
    p_art.add_argument(
        "--allow-overwrite",
        action="store_true",
        help="Explicit opt-in (v1.3 E1) for overwriting an EXISTING output file that "
        "is not an export input; default is refusal with zero writes. An output "
        "colliding with a source is ALWAYS refused (never overwritable).",
    )
    p_art.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for an in-workspace export target under `Write Policy: deny`.",
    )
    p_art.add_argument("--json", action="store_true", help="Emit JSON output")

    p_pack = sub.add_parser("context-pack", help="Export a sanitized multi-source context pack")
    p_pack.add_argument("--root", default=None, help="Attic workspace root")
    p_pack.add_argument("--files", action="append", default=None, help="Comma-separated relpaths")
    p_pack.add_argument("--query", default=None, help="Case-insensitive search query")
    p_pack.add_argument("--max-chars", type=int, default=8000, help="Maximum output length (default: 8000)")
    p_pack.add_argument("--out", default=None, help="Optional output file path")
    p_pack.add_argument(
        "--allow-overwrite",
        action="store_true",
        help="Explicit opt-in (v1.3 E1) for overwriting an EXISTING output file that "
        "is not an export input; default is refusal with zero writes. An output "
        "colliding with a selected page is ALWAYS refused (never overwritable).",
    )
    p_pack.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for an in-workspace export target under `Write Policy: deny`.",
    )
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
            result = export_artifact(
                root, args.path, out_path=out_path, allow_overwrite=bool(args.allow_overwrite),
                confirm=bool(args.confirm_write),
            )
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
                allow_overwrite=bool(args.allow_overwrite),
                confirm=bool(args.confirm_write),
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
    # v1.3 E1: a RELATIVE out path carrying identifier-class forms (file-name
    # fragments classify() flags) is placeholder-ed exactly like an absolute one.
    report = dict(result)
    raw_out = report.get("out_path")
    if isinstance(raw_out, str) and raw_out:
        sanitized_out = _sanitize_report_path(raw_out)
        if sanitized_out != _REPORT_PATH_PLACEHOLDER and classify(
            raw_out, profile="portable-export"
        ):
            sanitized_out = _REPORT_PATH_PLACEHOLDER
        report["out_path"] = sanitized_out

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
