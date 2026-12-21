#!/usr/bin/env python3
"""Table-size checker and archival rotator for experience/*.md."""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, atomic_write_text, attic_lock, find_attic_root
    from scripts._privacy import PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR, atomic_write_text, attic_lock, find_attic_root
    from scripts._privacy import PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment

EXPERIENCE_FILES: tuple[str, ...] = (
    "experience/solutions.md",
    "experience/failures.md",
    "experience/observations.md",
)

_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")
_MONTH_STAMP_RE = re.compile(r"^\d{4}(0[1-9]|1[0-2])$")
# D2/R2 (adjudicated H6-C1, packet h-c21f0e2eb3b5): the rotated-ID pattern is
# composite-aware — the instance code (A4F0-SOL-0042) PREPENDS to the bare
# serial; group(1) is the optional code, matching the index canonical form.
_ROTATED_ID_RE = re.compile(
    r"^\|\s*(?:([0-9A-Fa-f]{4})-)?(SOL|FAIL|OBS)-(\d+)\s*\|", re.IGNORECASE
)


def _sync_index_after_rotation(root_res: Path, pending_writes: list) -> None:
    """Adjudicated P4: rotated rows moved live -> archive; keep the regenerable
    ID lookup index in sync so explicit-ID queries stay O(1) across archive.

    The index is a disposable cache (`.attic/runtime/`, gitignored Green): a
    missing or unreadable index is a NO-OP here — recall repairs it on miss,
    and the books remain the single source of truth. Entries not present in
    the index are never fabricated.
    """
    if not (root_res / ATTIC_DIR).is_dir():
        return
    try:
        from scripts.record_exp import INDEX_RELPATH, _load_index, _save_index
    except ImportError:
        return
    if not (root_res / INDEX_RELPATH).is_file():
        return
    try:
        entries = _load_index(root_res)
        updated = 0
        for archive_path, _arch_new, _src_path, _src_new, moved_ids in pending_writes:
            arch_rel = archive_path.relative_to(root_res).as_posix()
            for id_canonical in moved_ids:
                if entries.get(id_canonical):
                    entries[id_canonical] = arch_rel
                    updated += 1
        if updated:
            _save_index(root_res, entries)
    except (OSError, ValueError):
        pass  # disposable cache — never fail the rotation over it


def _split_row_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return False
    cells = _split_row_cells(stripped)
    return bool(cells) and all(_SEP_CELL_RE.match(cell) for cell in cells)


def _parse_experience_table(text: str) -> tuple[list[str], list[str], list[str]]:
    """Split markdown text into (header_lines, data_rows, trailing_lines)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    sep_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx - 1].strip().startswith("|") and _is_separator_line(lines[idx]):
            sep_idx = idx
            break

    if sep_idx is None:
        return lines, [], []

    header_lines = lines[: sep_idx + 1]
    data_rows: list[str] = []
    trailing_lines: list[str] = []
    in_table = True
    for line in lines[sep_idx + 1 :]:
        stripped = line.strip()
        if in_table and stripped.startswith("|"):
            data_rows.append(line.rstrip())
        elif not stripped:
            continue
        else:
            in_table = False
            trailing_lines.append(line.rstrip())
    return header_lines, data_rows, trailing_lines


def _validate_thresholds(max_rows: int, keep_rows: int) -> None:
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
        raise ValueError(f"max_rows must be an integer >= 1, got {max_rows!r}")
    if (
        isinstance(keep_rows, bool)
        or not isinstance(keep_rows, int)
        or keep_rows < 0
        or keep_rows > max_rows
    ):
        raise ValueError(
            f"keep_rows must be an integer in [0, {max_rows}], got {keep_rows!r}"
        )


def _resolve_month_stamp(month_stamp: str | None) -> str:
    if month_stamp is None:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m")
    cleaned = month_stamp.strip()
    if not _MONTH_STAMP_RE.match(cleaned):
        raise ValueError(f"month_stamp must be YYYYMM, got {month_stamp!r}")
    return cleaned


def compact_experience(
    root: Path,
    *,
    max_rows: int = 30,
    keep_rows: int = 15,
    dry_run: bool = True,
    month_stamp: str | None = None,
    confirm: bool = False,
) -> dict[str, object]:
    """Inspect and optionally rotate oldest unpinned experience rows to archive/experience/.

    Read-only (``dry_run=True``) path never locks. The apply path serializes
    its read-rotate-write critical section under ``attic_lock`` when the root
    is an initialized attic (``.attic/`` present).

    s4 (library enforcement, Assignment 4): the MUTATING path (apply on an
    initialized attic) is gated INSIDE the library, fail-closed — a bare
    ``dry_run=False`` call refuses under ``Write Policy: deny``; the dry-run
    and uninitialized-root paths are read-only and stay open (the CLI keeps
    its own gate-before-lock and passes confirm through).
    """
    _validate_thresholds(max_rows, keep_rows)
    stamp = _resolve_month_stamp(month_stamp)
    root_res = Path(root).resolve()
    if dry_run or not (root_res / ATTIC_DIR).is_dir():
        return _compact_pass(root_res, stamp, max_rows, keep_rows, dry_run=dry_run)
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    with attic_lock(root_res):
        result = _compact_pass(root_res, stamp, max_rows, keep_rows, dry_run=False)
        result.update(write_log_fragment(auth))
        return result


def _compact_pass(
    root_res: Path,
    stamp: str,
    max_rows: int,
    keep_rows: int,
    *,
    dry_run: bool,
) -> dict[str, object]:
    files_report: dict[str, dict[str, object]] = {}
    pending_writes: list[tuple[Path, str, Path, str, list[str]]] = []
    total_rotated = 0

    for relpath in EXPERIENCE_FILES:
        src_path = root_res / relpath
        if not src_path.is_file():
            continue

        raw_text = src_path.read_text(encoding="utf-8")
        header_lines, data_rows, trailing_lines = _parse_experience_table(raw_text)

        pinned_indices: list[int] = []
        unpinned_indices: list[int] = []
        for idx, row in enumerate(data_rows):
            if "[pin]" in row.lower():
                pinned_indices.append(idx)
            else:
                unpinned_indices.append(idx)

        rotate_count = (
            len(unpinned_indices) - keep_rows if len(unpinned_indices) > max_rows else 0
        )
        archive_rel: str | None = None

        if rotate_count > 0:
            archive_rel = f"archive/experience/{src_path.stem}_{stamp}.md"
            rotate_set = set(unpinned_indices[:rotate_count])
            rotated_rows = [row for idx, row in enumerate(data_rows) if idx in rotate_set]
            kept_rows = [row for idx, row in enumerate(data_rows) if idx not in rotate_set]
            total_rotated += rotate_count

            if not dry_run:
                archive_path = root_res / archive_rel
                if archive_path.is_file():
                    arch_existing = (
                        archive_path.read_text(encoding="utf-8")
                        .replace("\r\n", "\n")
                        .replace("\r", "\n")
                        .rstrip("\n")
                    )
                    if arch_existing.strip():
                        arch_new = arch_existing + "\n" + "\n".join(rotated_rows) + "\n"
                    else:
                        arch_new = "\n".join(header_lines + rotated_rows) + "\n"
                else:
                    arch_new = "\n".join(header_lines + rotated_rows) + "\n"

                src_new_lines = header_lines + kept_rows
                if trailing_lines:
                    src_new_lines.extend(["", *trailing_lines])
                src_new = "\n".join(src_new_lines).rstrip("\n") + "\n"

                sanitize_or_refuse(arch_new, profile="corp-attic")
                sanitize_or_refuse(src_new, profile="corp-attic")
                # P5 write-once invariant: rows move VERBATIM (whole-line
                # units — no renumbering); the ID cells travel with them.
                # Collect the moved IDs for the disposable lookup index.
                moved_ids: list[str] = []
                for row in rotated_rows:
                    m_id = _ROTATED_ID_RE.match(row)
                    if m_id:
                        # D2/R2 (H6-C1): carry the instance code — the index
                        # canonical keys are code-carrying, so composite rows
                        # repoint to the archive exactly like bare rows.
                        code = (m_id.group(1) or "").upper()
                        typ = m_id.group(2).upper()
                        serial = int(m_id.group(3))
                        moved_ids.append(
                            f"{code}-{typ}-{serial:04d}" if code else f"{typ}-{serial:04d}"
                        )
                pending_writes.append((archive_path, arch_new, src_path, src_new, moved_ids))

        files_report[relpath] = {
            "total_rows": len(data_rows),
            "pinned_rows": len(pinned_indices),
            "unpinned_rows": len(unpinned_indices),
            "rotate_count": rotate_count,
            "archive_path": archive_rel,
        }

    if not dry_run and pending_writes:
        for archive_path, arch_new, src_path, src_new, _moved_ids in pending_writes:
            atomic_write_text(archive_path, arch_new)
            atomic_write_text(src_path, src_new)
        _sync_index_after_rotation(root_res, pending_writes)

    needs_compaction = total_rotated > 0
    if not needs_compaction:
        status = "CLEAN"
    elif dry_run:
        status = "DRY_RUN"
    else:
        status = "COMPACTED"

    return {
        "status": status,
        "needs_compaction": needs_compaction,
        "total_rotated": total_rotated,
        "files": files_report,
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
        prog="compact_memory",
        description="Inspect or compact experience/*.md tables into archive/experience/.",
    )
    parser.add_argument("--root", default=None, help="Attic workspace root directory")
    parser.add_argument("--max-rows", type=int, default=30, help="Unpinned row threshold (default: 30)")
    parser.add_argument("--keep-rows", type=int, default=15, help="Unpinned rows to keep (default: 15)")
    parser.add_argument("--dry-run", action="store_true", help="Report planned rotation without writing")
    parser.add_argument("--apply", action="store_true", help="Rotate excess unpinned rows to archive")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run check; exit 1 if any table exceeds max-rows",
    )
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for the --apply rotation under `Write Policy: deny`; logged in the "
        "result.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.apply and args.dry_run:
        return _emit_error(
            "ERROR",
            "--dry-run and --apply cannot be used together",
            as_json=args.json,
            rc=2,
        )
    if args.apply and args.check:
        return _emit_error(
            "ERROR",
            "--check and --apply cannot be used together",
            as_json=args.json,
            rc=2,
        )

    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit_error("ERROR", f"root directory does not exist: {root}", as_json=args.json, rc=2)

    # v1.2 §B (s2): Write-Policy gate — only the MUTATING call (--apply) is
    # gated; dry-run/--check are read-only surfaces and stay open under deny
    # (there is nothing to refuse). Activation: engages when work.md exists.
    write_log: dict[str, object] = {}
    if args.apply:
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
        result = compact_experience(
            root,
            max_rows=args.max_rows,
            keep_rows=args.keep_rows,
            dry_run=not args.apply,
            confirm=bool(args.confirm_write),
        )
    except PrivacyRefusal as exc:
        if args.json:
            payload: dict[str, Any] = {
                "status": "PRIVACY_REFUSAL",
                "error": str(exc),
                "rc": 1,
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"{exc}\n")
        return 1
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error("ERROR", str(exc), as_json=args.json, rc=2)

    # Write-Policy authorization log (empty when the gate is inactive —
    # byte-identical results for policy-free workspaces).
    result.update(write_log)

    rc = 1 if (args.check and result["needs_compaction"]) else 0
    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        print(
            f"[COMPACT] status={result['status']} "
            f"needs_compaction={result['needs_compaction']} "
            f"total_rotated={result['total_rotated']}"
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
