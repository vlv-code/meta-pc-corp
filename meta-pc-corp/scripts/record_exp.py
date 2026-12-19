#!/usr/bin/env python3
"""Atomic, privacy-gated experience recorder for meta-pc-corp."""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, atomic_write_text, find_attic_root, today_iso, workspace_lock
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR, atomic_write_text, find_attic_root, today_iso, workspace_lock
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index

KIND_TO_FILE: dict[str, str] = {
    "solution": "experience/solutions.md",
    "failure": "experience/failures.md",
    "observation": "experience/observations.md",
}

_CANONICAL_HEADERS: dict[str, str] = {
    "solution": (
        "# Verified Solutions\n\n"
        "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
        "| Date | Category | Target | Problem | Verified Solution |\n"
        "| --- | --- | --- | --- | --- |\n"
    ),
    "failure": (
        "# Failed Approaches & Lessons\n\n"
        "Record dead ends and rejected fixes via `.attic/scripts/record_exp.py --kind failure` "
        "so they are not repeated.\n\n"
        "| Date | Category | Target | Attempted Approach | Why It Failed / Lesson |\n"
        "| --- | --- | --- | --- | --- |\n"
    ),
    "observation": (
        "# Observations & Quirks\n\n"
        "Record runtime quirks, undocumented behaviors, and workarounds via "
        "`.attic/scripts/record_exp.py --kind observation`.\n\n"
        "| Date | Category | Path / Component | Issue / Quirk | Workaround / Solution |\n"
        "| --- | --- | --- | --- | --- |\n"
    ),
}

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NEWLINES_RE = re.compile(r"[\r\n]+")


def _validate_date(date_str: str | None) -> str:
    if date_str is None:
        return today_iso()
    cleaned = date_str.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise ValueError(f"date_str must be ISO YYYY-MM-DD, got {date_str!r}")
    datetime.date.fromisoformat(cleaned)
    return cleaned


def _require_non_empty(field: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _clean_cell(value: str) -> str:
    collapsed = _NEWLINES_RE.sub(" ", value.strip()).strip()
    return collapsed.replace("|", r"\|")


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


@workspace_lock
def record_entry(
    root: Path,
    *,
    kind: str,
    category: str,
    target: str,
    summary: str,
    outcome: str,
    pin: bool = False,
    date_str: str | None = None,
    refresh_index: bool = True,
) -> dict[str, object]:
    """Validate, privacy-check, and atomically append a row to an experience table."""
    if kind not in KIND_TO_FILE:
        raise ValueError(
            f"invalid kind {kind!r}; expected one of {tuple(KIND_TO_FILE.keys())}"
        )

    cat_raw = _require_non_empty("category", category)
    tgt_raw = _require_non_empty("target", target)
    sum_raw = _require_non_empty("summary", summary)
    out_raw = _require_non_empty("outcome", outcome)
    eff_date = _validate_date(date_str)

    combined_fields = "\n".join((cat_raw, tgt_raw, sum_raw, out_raw))
    sanitize_or_refuse(combined_fields, profile="corp-attic")

    cat_clean = _clean_cell(cat_raw)
    tgt_clean = _clean_cell(tgt_raw)
    sum_clean = _clean_cell(sum_raw)
    out_clean = _clean_cell(out_raw)
    if not (cat_clean and tgt_clean and sum_clean and out_clean):
        raise ValueError("experience fields must remain non-empty after whitespace normalization")

    category_cell = f"[{cat_clean}][pin]" if pin else f"[{cat_clean}]"
    row_str = f"| {eff_date} | {category_cell} | {tgt_clean} | {sum_clean} | {out_clean} |"
    _, findings = sanitize_or_refuse(row_str, profile="corp-attic")

    root_res = Path(root).resolve()
    relpath = KIND_TO_FILE[kind]
    target_path = root_res / relpath

    if target_path.is_file():
        existing = target_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        base = existing.rstrip("\n")
        new_text = f"{base}\n{row_str}\n" if base.strip() else f"{_CANONICAL_HEADERS[kind]}{row_str}\n"
    else:
        new_text = f"{_CANONICAL_HEADERS[kind]}{row_str}\n"

    atomic_write_text(target_path, new_text)

    if refresh_index and (root_res / ATTIC_DIR).is_dir():
        build_index(root_res, write=True)

    return {
        "status": "OK",
        "file": relpath,
        "row": row_str,
        "review_findings": _serialize_findings(findings),
    }


def _emit_error(status: str, message: str, *, as_json: bool, rc: int) -> int:
    if as_json:
        print(
            json.dumps(
                {"status": status, "error": message, "rc": rc},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        sys.stderr.write(f"[{status}] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="record_exp",
        description="Record a privacy-checked row into experience/*.md.",
    )
    parser.add_argument("--root", default=None, help="Attic workspace root directory")
    parser.add_argument(
        "--kind",
        required=True,
        choices=tuple(KIND_TO_FILE.keys()),
        help="Experience entry kind",
    )
    parser.add_argument("--category", required=True, help="Short category label")
    parser.add_argument("--target", required=True, help="Target component, host, or path")
    parser.add_argument("--summary", required=True, help="Problem, attempted approach, or issue")
    parser.add_argument("--outcome", required=True, help="Verified solution, lesson, or workaround")
    parser.add_argument("--pin", action="store_true", help="Pin entry to prevent compaction rotation")
    parser.add_argument("--date", default=None, help="Entry date YYYY-MM-DD (default: today UTC)")
    parser.add_argument("--no-index", action="store_true", help="Skip .attic/index.md refresh")
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this mutation under `Write Policy: deny`; logged in the result.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit_error("ERROR", f"root directory does not exist: {root}", as_json=args.json, rc=2)

    # v1.2 §B (s2): Write-Policy gate — consulted BEFORE any mutation; a deny
    # refusal names the authorization path and performs zero mutations. The
    # gate engages when policies/work.md exists (activation rule, spec §2.2).
    auth = authorize_write(root, confirm=bool(args.confirm_write))
    if not auth["allowed"]:
        refusal = auth["refusal"]
        if args.json:
            print(json.dumps({**refusal, "rc": 1}, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"[REFUSED_WRITE_POLICY] {refusal['reason']}\n")
        return 1
    write_log = write_log_fragment(auth)

    try:
        result = record_entry(
            root,
            kind=args.kind,
            category=args.category,
            target=args.target,
            summary=args.summary,
            outcome=args.outcome,
            pin=bool(args.pin),
            date_str=args.date,
            refresh_index=not args.no_index,
        )
    except PrivacyRefusal as exc:
        if args.json:
            payload: dict[str, Any] = {
                "status": "PRIVACY_REFUSAL",
                "error": str(exc),
                "findings": _serialize_findings(exc.findings),
                "rc": 1,
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"{exc}\n")
        return 1
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error("ERROR", str(exc), as_json=args.json, rc=2)

    # Write-Policy authorization log (empty fragment when the gate is
    # inactive — byte-identical results for policy-free workspaces).
    result.update(write_log)

    if args.json:
        print(json.dumps({**result, "rc": 0}, indent=2, ensure_ascii=False))
    else:
        reviews = len(result.get("review_findings", []))  # type: ignore[arg-type]
        override_note = ""
        if write_log.get("write_override"):
            override_note = f" write_override={write_log.get('write_authorization')}"
        print(
            f"[RECORD] status=OK file={result['file']} "
            f"review_findings={reviews}{override_note}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
