#!/usr/bin/env python3
"""
Context Rot Shield & Memory Compactor.
Zero-dependency utility (pure Python 3.10+ standard library).
Rotates oversized observation tables and archived tasks into .agents/project_knowledge/archive/.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import re
import sys
from typing import List, Optional, Tuple

try:  # shared helpers (ADR #22): package-style import (tests: from
    # scripts.compact_memory import ...)
    from scripts._common import _error_envelope, file_lock
except ImportError:  # direct script execution: python scripts/compact_memory.py
    from _common import _error_envelope, file_lock


ARCHIVE_NOTICE_LINE = (
    "> Historical observations compacted into `.agents/project_knowledge/archive/`."
)
TASKS_ARCHIVE_NOTICE_LINE = (
    "> Earlier completed tasks archived in `.agents/project_knowledge/archive/tasks_archive.md`."
)
TASKS_ARCHIVE_NOTICE = (
    "> [!NOTE]\n" + TASKS_ARCHIVE_NOTICE_LINE + "\n"
)
_DATE_ROW_RE = re.compile(r"^\|\s*\d{4}-\d{2}-\d{2}\s*\|")
# The row and fence patterns of triage_incident, the ledger's other reader:
# a task row starts at column 0 with a status box.
_TOP_TASK_ROW_RE = re.compile(r"^-\s+\[([? xX>])\]")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
# An in-flight row (`- [>]`) or a probe row (`- [?]`) at any depth.
_ACTIVE_ROW_RE = re.compile(r"^-\s*\[[>?]\]", re.IGNORECASE)
# Ledger stage 2: an Assignment row carries its marker right after the author
# stamp — the row `record_step --assignment-open` writes. The stamp is the
# `_STEP_STAMP_RE` of triage_incident, mirrored like the row pattern above.
_STEP_STAMP_ROW_RE = re.compile(r"^\[[^@\]]+ @ \d{4}-\d{2}-\d{2} \d{2}:\d{2}\]")
_ASSIGNMENT_MARKER_RE = re.compile(r"^\s*\*\*Assignment (\d+):\*\*")


def _task_block_spans(lines: List[str]) -> List[Tuple[int, int, str]]:
    """Spans of the top-level task blocks outside code fences, as
    ``(start, end_exclusive, status_char)``.

    A task is a row that starts at column 0 with ``- [<status>]`` TOGETHER
    with every indented line under it: a blank line continues the block only
    when the next non-blank line is indented, and trailing blank lines are
    not part of it. This is the block rule of
    ``triage_incident._parse_task_blocks`` (the reader behind the SessionStart
    hook), so every tool that reads the ledger agrees on what a task is —
    pinned by ``tests/test_compact_memory.py::TestCompactTasksByBlock``.

    An indented line is never a task of its own: a closed sub-item travels
    with its row, whether that row is closed or an open checkpoint. A row
    quoted inside a code fence (the template's PROBE/FIX example) is no task
    either.
    """
    spans: List[Tuple[int, int, str]] = []
    in_fence = False
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            idx += 1
            continue
        if in_fence:
            idx += 1
            continue
        top = _TOP_TASK_ROW_RE.match(line)
        if not top:
            idx += 1
            continue
        end = idx + 1
        while end < len(lines):
            nxt = lines[end]
            if _FENCE_RE.match(nxt):
                break
            if nxt.strip() == "":
                # Peek ahead: keep scanning if the next non-blank line is an
                # indented sub-item.
                look = end + 1
                while look < len(lines) and lines[look].strip() == "":
                    look += 1
                if look < len(lines) and len(lines[look]) > len(lines[look].lstrip()):
                    end = look
                    continue
                break
            if len(nxt) == len(nxt.lstrip()):
                break
            end += 1
        # A blank line never lands inside the span: the scan stops on it
        # unless an indented line follows, and jumps over it when one does.
        spans.append((idx, end, top.group(1)))
        idx = end
    return spans


def _is_assignment_row(line: str) -> bool:
    """True for a top-level row whose text right after the author stamp is
    `**Assignment N:**`. A task whose title merely mentions an Assignment is
    no Assignment."""
    top = _TOP_TASK_ROW_RE.match(line)
    if not top:
        return False
    rest = line[top.end():].lstrip()
    stamp = _STEP_STAMP_ROW_RE.match(rest)
    return bool(stamp and _ASSIGNMENT_MARKER_RE.match(rest[stamp.end():]))


def _rotation_units(
    lines: List[str], spans: List[Tuple[int, int, str]]
) -> List[Tuple[int, int, bool]]:
    """Units of rotation as ``(start, end_exclusive, is_assignment)``: an
    Assignment together with every block after it up to the next Assignment,
    or, before the first Assignment, a single block."""
    units: List[Tuple[int, int, bool]] = []
    for start, end, _status in spans:
        if _is_assignment_row(lines[start]):
            units.append((start, end, True))
        elif units and units[-1][2]:
            previous_start, _, _ = units[-1]
            units[-1] = (previous_start, end, True)
        else:
            units.append((start, end, False))
    return units


def _unit_is_closed(lines: List[str], unit: Tuple[int, int, bool]) -> bool:
    """A unit leaves only when its leading row is closed and no in-flight or
    probe row sits anywhere under it."""
    start, end, _ = unit
    top = _TOP_TASK_ROW_RE.match(lines[start])
    return bool(top and top.group(1) in ("x", "X")) and not any(
        _ACTIVE_ROW_RE.match(line.strip()) for line in lines[start + 1 : end]
    )


def compact_observations(
    content: str, max_rows: int = 20, keep_rows: int = 10
) -> Tuple[bool, str, str]:
    """
    Compacts observations.md if data rows exceed max_rows.
    Retains header + newest keep_rows in the primary file.

    Audit §9 corrections applied:
    - Orphaned data rows recorded past the table (after the archive NOTE or
      trailing text) are re-homed INTO the table so they remain visible to
      future compactions and are preserved in primary/archive.
    - The archive NOTE block is never duplicated: repeated compactions
      collapse to a single notice.
    Returns (changed, new_primary_content, archive_chunk). `changed` is True
    when the content needs persisting (compaction and/or re-homing).
    """
    lines = content.splitlines()
    header_idx = -1
    sep_idx = -1

    for idx, line in enumerate(lines):
        line_str = line.strip()
        if line_str.startswith("|") and ("Date" in line_str or "Дата" in line_str):
            header_idx = idx
            if idx + 1 < len(lines) and re.match(r"^\|\s*:?---+", lines[idx + 1].strip()):
                sep_idx = idx + 1
            break

    if header_idx == -1 or sep_idx == -1:
        return False, content, ""

    data_rows: List[str] = []
    end_table_idx = len(lines)

    for idx in range(sep_idx + 1, len(lines)):
        line = lines[idx]
        if line.strip().startswith("|"):
            data_rows.append(line)
        elif line.strip() == "":
            if idx + 1 < len(lines) and lines[idx + 1].strip().startswith("|"):
                continue
            else:
                end_table_idx = idx
                break
        else:
            end_table_idx = idx
            break

    pre_table = lines[:sep_idx + 1]
    post_table = lines[end_table_idx:]

    # Re-home orphaned data rows found beyond the table region (audit §9).
    orphan_rows = [ln for ln in post_table if _DATE_ROW_RE.match(ln.strip())]
    post_table = [ln for ln in post_table if not _DATE_ROW_RE.match(ln.strip())]
    data_rows.extend(orphan_rows)

    # Collapse duplicated archive NOTE blocks to at most zero here; a single
    # fresh notice is re-added below when compaction has (or had) occurred.
    had_notice = False
    cleaned_post: List[str] = []
    idx = 0
    while idx < len(post_table):
        if (
            post_table[idx].strip() == "> [!NOTE]"
            and idx + 1 < len(post_table)
            and ARCHIVE_NOTICE_LINE in post_table[idx + 1]
        ):
            had_notice = True
            idx += 2
            continue
        cleaned_post.append(post_table[idx])
        idx += 1
    post_table = cleaned_post

    content_changed = bool(orphan_rows)

    if len(data_rows) <= max_rows:
        if not content_changed:
            return False, content, ""
        new_primary_lines = pre_table + data_rows + [""] + post_table
        if had_notice:
            new_primary_lines += ["", "> [!NOTE]\n" + ARCHIVE_NOTICE_LINE + "\n"]
        new_primary = "\n".join(new_primary_lines).rstrip() + "\n"
        return True, new_primary, ""

    def is_pinned(r: str) -> bool:
        return "[pin]" in r.lower()

    unpinned_indices = [i for i, r in enumerate(data_rows) if not is_pinned(r)]
    if len(unpinned_indices) <= keep_rows:
        if not content_changed:
            return False, content, ""
        new_primary_lines = pre_table + data_rows + [""] + post_table
        if had_notice:
            new_primary_lines += ["", "> [!NOTE]\n" + ARCHIVE_NOTICE_LINE + "\n"]
        new_primary = "\n".join(new_primary_lines).rstrip() + "\n"
        return True, new_primary, ""

    older_slice = unpinned_indices[:-keep_rows] if keep_rows > 0 else unpinned_indices
    older_indices = set(older_slice)
    retained_rows = [r for i, r in enumerate(data_rows) if i not in older_indices]
    older_rows = [data_rows[i] for i in older_slice]

    archive_notice = "> [!NOTE]\n" + ARCHIVE_NOTICE_LINE + "\n"
    new_primary_lines = pre_table + retained_rows + [""] + [archive_notice] + post_table
    new_primary = "\n".join(new_primary_lines).rstrip() + "\n"

    table_header = [lines[header_idx], lines[sep_idx]]
    archive_chunk = "\n".join(table_header + older_rows) + "\n"

    return True, new_primary, archive_chunk


def compact_tasks(
    content: str,
    max_completed: int = 10,
    keep_completed: int = 5,
    keep_assignments: int = 3,
) -> Tuple[bool, str, str]:
    """
    Compacts completed tasks in tasks.md.

    A task is a block — the row together with its indented sub-lines (see
    `_task_block_spans`) — and the block is the unit of both the count and
    the rotation: a closed row leaves together with its checkpoint, nothing
    is split, and an indented `- [x]` sub-item is never counted or moved on
    its own.

    Ledger stage 2 (2026-12-10), Assignments: in a ledger that holds at
    least one Assignment the unit of rotation is the Assignment — its row,
    its lines and every task under it — and the ledger keeps the newest
    `keep_assignments` closed Assignments plus everything open; the closed
    rows from before the first Assignment are older than every Assignment
    and leave. A ledger without any Assignment keeps the count rule: nothing
    rotates until more than `max_completed` blocks are closed, and then the
    newest `keep_completed` closed ones stay.

    Wave E checkpoint invariant & Wave Z2 probe invariant: `- [>]` checkpoint
    rows and `- [?]` probe rows, along with their indented blocks, are ACTIVE
    WORK — never re-homed/archived/compacted — and so is a closed row that
    still holds an in-flight or probe row under it (the `- [x]` sub-items of
    an active block stay with their block). The same holds for an Assignment:
    open by its row, or holding any open task, it stays with everything
    under it.

    Archive NOTE blocks (> [!NOTE] Earlier completed tasks archived...) are
    idempotently deduplicated so repeated compactions collapse to a single
    notice block.

    Returns (compacted, new_primary_content, archive_chunk).
    """
    lines = content.splitlines()

    # 1. Filter out existing archive NOTE blocks and record position/count.
    notice_count = 0
    first_notice_idx: Optional[int] = None
    cleaned_lines: List[str] = []
    idx = 0

    while idx < len(lines):
        line = lines[idx]
        if (
            re.match(r"^>\s*\[!NOTE\]", line.strip(), re.IGNORECASE)
            and idx + 1 < len(lines)
            and re.match(
                r"^>\s*Earlier completed tasks archived",
                lines[idx + 1].strip(),
                re.IGNORECASE,
            )
        ):
            notice_count += 1
            if first_notice_idx is None:
                first_notice_idx = len(cleaned_lines)
            idx += 2
            while idx < len(lines) and not lines[idx].strip():
                idx += 1
            continue
        cleaned_lines.append(line)
        idx += 1

    # Units of rotation; the closed ones leave. In-flight and probe rows are
    # active work, and so is a closed row that still holds one.
    spans = _task_block_spans(cleaned_lines)
    units = _rotation_units(cleaned_lines, spans)
    closed_units = [unit for unit in units if _unit_is_closed(cleaned_lines, unit)]
    if any(unit[2] for unit in units):
        closed_assignments = [unit for unit in closed_units if unit[2]]
        rotating: List[Tuple[int, int]] = [unit[:2] for unit in closed_units if not unit[2]]
        rotating += [
            unit[:2] for unit in (
                closed_assignments[:-keep_assignments] if keep_assignments > 0 else closed_assignments
            )
        ]
        needs_rotation = bool(rotating)
    else:
        needs_rotation = len(closed_units) > max_completed
        rotating = (
            [unit[:2] for unit in closed_units[:-keep_completed]]
            if keep_completed > 0
            else [unit[:2] for unit in closed_units]
        )

    # The note stands where the first one stood, or right before the first
    # task row.
    target_notice_idx: Optional[int]
    if first_notice_idx is not None:
        target_notice_idx = first_notice_idx
    else:
        target_notice_idx = spans[0][0] if spans else 0

    if not needs_rotation:
        if notice_count > 1:
            new_lines: List[str] = []
            inserted = False
            for i, line in enumerate(cleaned_lines):
                if not inserted and i == target_notice_idx:
                    new_lines.append(TASKS_ARCHIVE_NOTICE)
                    inserted = True
                new_lines.append(line)
            if not inserted:
                new_lines.append(TASKS_ARCHIVE_NOTICE)
            new_primary = "\n".join(new_lines).rstrip() + "\n"
            return True, new_primary, ""
        return False, content, ""

    # A unit that sat between two blank lines takes one of them along.
    dropped: set = set()
    for start, end in rotating:
        dropped.update(range(start, end))
        blank_before = start == 0 or cleaned_lines[start - 1].strip() == ""
        blank_after = end < len(cleaned_lines) and cleaned_lines[end].strip() == ""
        if blank_before and blank_after:
            dropped.add(end)

    archive_lines: List[str] = []
    new_lines: List[str] = []
    inserted_notice = False

    for position, (start, end) in enumerate(rotating):
        if position:
            archive_lines.append("")
        archive_lines.extend(cleaned_lines[start:end])

    for i, line in enumerate(cleaned_lines):
        if not inserted_notice and i == target_notice_idx:
            new_lines.append(TASKS_ARCHIVE_NOTICE)
            inserted_notice = True
        if i not in dropped:
            new_lines.append(line)

    if not inserted_notice:
        new_lines.append(TASKS_ARCHIVE_NOTICE)

    new_primary = "\n".join(new_lines).rstrip() + "\n"
    archive_chunk = "\n".join(archive_lines) + "\n"

    return True, new_primary, archive_chunk


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Context Rot Shield: Compact observations and tasks into archive."
    )
    parser.add_argument(
        "--observations",
        type=str,
        default=".agents/project_knowledge/observations.md",
        help="Path to observations.md",
    )
    parser.add_argument(
        "--tasks",
        type=str,
        default=".agents/project_knowledge/tasks.md",
        help="Path to tasks.md",
    )
    parser.add_argument(
        "--archive-dir",
        type=str,
        default=".agents/project_knowledge/archive",
        help="Directory where archive files are stored",
    )
    parser.add_argument(
        "--max-observations",
        type=int,
        default=20,
        help="Maximum number of observation rows before compaction triggers",
    )
    parser.add_argument(
        "--keep-observations",
        type=int,
        default=10,
        help="Number of newest observation rows to keep in primary file",
    )
    parser.add_argument(
        "--max-completed-tasks",
        type=int,
        default=10,
        help="Maximum completed tasks before compaction triggers",
    )
    parser.add_argument(
        "--keep-completed-tasks",
        type=int,
        default=5,
        help="Number of newest completed tasks to retain in primary file (ledger without Assignments)",
    )
    parser.add_argument(
        "--keep-assignments",
        type=int,
        default=3,
        help="Number of newest closed Assignments to retain in primary file (default: 3)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate compaction without modifying files on disk",
    )

    args = parser.parse_args(argv)

    archive_dir = Path(args.archive_dir)
    obs_path = Path(args.observations)
    tasks_path = Path(args.tasks)

    # 1. Compact observations
    # Audit §9: --dry-run must be strictly read-only — not even a .lock file
    # may be created; all writes and locks happen only in write mode.
    if obs_path.is_file():
        try:
            obs_content = obs_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            sys.stderr.write(_error_envelope(
                "STALE_INPUT",
                str(obs_path),
                "observations input is not readable UTF-8 text",
                "a readable UTF-8 observations.md intake file",
                f"read/decode error: {exc}",
                "repair or restore the corrupt observations file, then "
                "re-run compaction",
            ) + "\n")
            return 1
        compacted, new_obs, archive_chunk = compact_observations(
            obs_content, max_rows=args.max_observations, keep_rows=args.keep_observations
        )
        if compacted:
            current_month = datetime.now().strftime("%Y%m")
            archive_obs_file = archive_dir / f"observations_{current_month}.md"
            if args.dry_run:
                sys.stdout.write(
                    f"Observations: [dry-run] would compact older rows into {archive_obs_file}\n"
                )
            else:
                lock_path = obs_path.with_name(f"{obs_path.name}.lock")
                with file_lock(lock_path, blocking=True):
                    # Re-read under lock to avoid lost updates.
                    obs_content = obs_path.read_text(encoding="utf-8")
                    compacted, new_obs, archive_chunk = compact_observations(
                        obs_content,
                        max_rows=args.max_observations,
                        keep_rows=args.keep_observations,
                    )
                    if compacted:
                        archive_dir.mkdir(parents=True, exist_ok=True)
                        if archive_obs_file.is_file():
                            existing = archive_obs_file.read_text(encoding="utf-8")
                            chunk_lines = [line for line in archive_chunk.splitlines() if line.strip()]
                            data_rows_to_append = chunk_lines[2:] if len(chunk_lines) >= 2 else []
                            rows_only = "\n".join(data_rows_to_append)
                            if rows_only:
                                archive_obs_file.write_text(existing.rstrip() + "\n" + rows_only + "\n", encoding="utf-8", newline="\n")
                        else:
                            header = f"# Archived Observations ({current_month})\n\n---\n\n"
                            archive_obs_file.write_text(header + archive_chunk, encoding="utf-8", newline="\n")
                        obs_path.write_text(new_obs, encoding="utf-8", newline="\n")
                        sys.stdout.write(f"Observations: compacted older rows into {archive_obs_file}\n")
        else:
            sys.stdout.write("Observations: table within limits, no compaction needed.\n")
    else:
        sys.stdout.write(f"Observations: file '{obs_path}' not found, skipping.\n")

    # 2. Compact tasks
    if tasks_path.is_file():
        try:
            tasks_content = tasks_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            sys.stderr.write(_error_envelope(
                "STALE_INPUT",
                str(tasks_path),
                "tasks input is not readable UTF-8 text",
                "a readable UTF-8 tasks.md intake file",
                f"read/decode error: {exc}",
                "repair or restore the corrupt tasks file, then re-run "
                "compaction",
            ) + "\n")
            return 1
        compacted, new_tasks, archive_chunk = compact_tasks(
            tasks_content,
            max_completed=args.max_completed_tasks,
            keep_completed=args.keep_completed_tasks,
            keep_assignments=args.keep_assignments,
        )
        if compacted:
            archive_tasks_file = archive_dir / "tasks_archive.md"
            if args.dry_run:
                sys.stdout.write(
                    f"Tasks: [dry-run] would compact completed tasks into {archive_tasks_file}\n"
                )
            else:
                lock_path = tasks_path.with_name(f"{tasks_path.name}.lock")
                with file_lock(lock_path, blocking=True):
                    tasks_content = tasks_path.read_text(encoding="utf-8")
                    compacted, new_tasks, archive_chunk = compact_tasks(
                        tasks_content,
                        max_completed=args.max_completed_tasks,
                        keep_completed=args.keep_completed_tasks,
                        keep_assignments=args.keep_assignments,
                    )
                    if compacted:
                        archive_dir.mkdir(parents=True, exist_ok=True)
                        if archive_tasks_file.is_file():
                            existing = archive_tasks_file.read_text(encoding="utf-8")
                            archive_tasks_file.write_text(existing.rstrip() + "\n" + archive_chunk, encoding="utf-8", newline="\n")
                        else:
                            header = "# Archived Completed Tasks\n\n---\n\n"
                            archive_tasks_file.write_text(header + archive_chunk, encoding="utf-8", newline="\n")
                        tasks_path.write_text(new_tasks, encoding="utf-8", newline="\n")
                        sys.stdout.write(f"Tasks: compacted completed tasks into {archive_tasks_file}\n")
        else:
            sys.stdout.write("Tasks: completed tasks within limits, no compaction needed.\n")
    else:
        sys.stdout.write(f"Tasks: file '{tasks_path}' not found, skipping.\n")

    if args.dry_run:
        sys.stdout.write("[Dry-run complete: no changes were written to disk]\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
