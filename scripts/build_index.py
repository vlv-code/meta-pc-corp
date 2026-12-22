#!/usr/bin/env python3
"""Deterministic live book indexer (.attic/index.md) for meta-pc-corp.

Rebuild discipline (v1.3 G4, packet h-adb0d5607abe): the rendered index is a
committed surface — after any pull/merge that changes the book, rebuild it
(``build_index``) so it reflects reality. Exclusion-aware render: items
matching the push-exclusion prefixes (``tasks/``, ``tools/drafts/``,
``inbox/``, ``archive/inbox/``, ``personalization/``) NEVER render as names —
they render as a suppressed count (``- (N excluded)``), so a committed index
cannot smuggle excluded-item names past REFUSED_PUSH_SCOPE (auditor fact 3).
Collection state (``inbox_items`` / ``draft_scripts`` lists) is unchanged;
only the render suppresses. REFUSED_PUSH_SCOPE stays the backstop.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
    )
    from scripts._toolcards import collect_catalog_marks, collect_tool_integrity
    # D3/O1 (adjudicated F5-A): the sanctioned read path for the agent book.
    from scripts.task_ledger import read_entries
    # v1.3 G4: single-source push-exclusion vocabulary — the index render and
    # the hive-push refusal layer must never drift apart (ID-coupling lesson).
    from scripts.check_privacy import _is_push_excluded
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
    )
    from scripts._toolcards import collect_catalog_marks, collect_tool_integrity
    # D3/O1 (adjudicated F5-A): the sanctioned read path for the agent book.
    from scripts.task_ledger import read_entries
    from scripts.check_privacy import _is_push_excluded

_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
_H1_RE = re.compile(r"^\s*#\s+(.+?)\s*$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")
_UNCHECKED_TASK_RE = re.compile(r"^\s*[-*]\s+\[\s\]")
_SKIP_WALK_DIRS = frozenset({"__pycache__", ".git"})
_PLACEHOLDER_NAMES = frozenset({"", "-", "--", "---", "—", "none", "(none)", "tbd", "n/a"})

# D2/R2 (adjudicated H7-A, packet h-c21f0e2eb3b5): Tool Integrity lane labels
# for the catalog real-state marks (the declared labels stay as declared).
_MARK_LABEL = {
    "missing": "missing",
    "empty": "empty",
    "unreadable-corrupt": "corrupt",
    "present-changed": "changed",
}
_MARK_DETAIL = {
    "missing": "file absent",
    "empty": "file empty",
    "unreadable-corrupt": "file unreadable or binary",
    "present-changed": "on-disk sha256 diverges from the card baseline",
}


def _resolve_today(today: datetime.date | None) -> datetime.date:
    if today is None:
        return datetime.date.fromisoformat(today_iso())
    if isinstance(today, datetime.datetime):
        return today.date()
    return today


def _parse_iso_date(value: str | None) -> datetime.date | None:
    if not value or not _ISO_DATE_RE.match(value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def _extract_title(meta: dict[str, object], body: str, fallback: str) -> str:
    raw_title = meta.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        return raw_title.strip()
    for line in body.splitlines():
        m = _H1_RE.match(line)
        if m:
            return m.group(1).strip()
    return fallback


def _walk_dir_files(directory: Path, root: Path) -> list[tuple[Path, str]]:
    if not directory.is_dir():
        return []
    found: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            found.append((full, normalize_relpath(full, root)))
    found.sort(key=lambda pair: pair[1])
    return found


def _collect_knowledge(root: Path, today_date: datetime.date) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for path, rel in _walk_dir_files(root / "knowledge", root):
        if path.suffix.lower() != ".md":
            continue
        text = path.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(text)
        raw_kind = meta.get("kind")
        kind = raw_kind.strip() if isinstance(raw_kind, str) and raw_kind.strip() else "note"

        # Directory README.md files are excluded unless explicitly marked as source-recipe.
        if path.name.lower() == "readme.md" and kind != "source-recipe":
            continue

        read_only = meta.get("read_only") is True
        raw_source = meta.get("source")
        source = str(raw_source).strip() if raw_source is not None else ""
        raw_tool = meta.get("refresh_tool")
        refresh_tool = str(raw_tool).strip() if raw_tool is not None else ""

        raw_ttl = meta.get("ttl_days")
        ttl_days = raw_ttl if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) else None

        raw_lv = meta.get("last_verified")
        if isinstance(raw_lv, str):
            last_verified: str | None = raw_lv.strip() or None
        elif raw_lv is not None:
            last_verified = str(raw_lv)
        else:
            last_verified = None

        if kind == "source-recipe":
            lv_date = _parse_iso_date(last_verified)
            stale = (
                lv_date is None
                or ttl_days is None
                or ttl_days < 0
                or (today_date - lv_date).days > ttl_days
            )
        else:
            stale = False

        entries.append(
            {
                "path": rel,
                "title": _extract_title(meta, body, path.stem),
                "kind": kind,
                "stale": stale,
                "read_only": read_only,
                "source": source,
                "refresh_tool": refresh_tool,
                "ttl_days": ttl_days,
                "last_verified": last_verified,
            }
        )
    return entries


def _split_markdown_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]
    cells: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in stripped:
        if escaped:
            if ch == "|":
                buf.append("|")
            else:
                buf.append("\\" + ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf.clear()
            continue
        buf.append(ch)
    if escaped:
        buf.append("\\")
    cells.append("".join(buf).strip())
    return cells


def _iter_unfenced_lines(text: str) -> list[str]:
    lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if fence_char is not None:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == fence_char and len(close_m.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue
        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            fence_char = open_m.group(1)[0]
            fence_len = len(open_m.group(1))
            continue
        lines.append(line)
    return lines


def _collect_verified_tools(catalog_path: Path) -> list[dict[str, str]]:
    if not catalog_path.is_file():
        return []
    lines = _iter_unfenced_lines(catalog_path.read_text(encoding="utf-8"))
    tools: list[dict[str, str]] = []
    col_map: dict[str, int] | None = None

    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped.startswith("|"):
            col_map = None
            i += 1
            continue

        cells = _split_markdown_row(stripped)
        if col_map is None:
            if i + 1 < len(lines) and lines[i + 1].strip().startswith("|"):
                sep_cells = _split_markdown_row(lines[i + 1])
                if sep_cells and all(_SEP_CELL_RE.match(c) for c in sep_cells):
                    col_map = {name.lower(): idx for idx, name in enumerate(cells)}
                    i += 2
                    continue
            i += 1
            continue

        if all(_SEP_CELL_RE.match(c) for c in cells):
            i += 1
            continue

        def _get(col: str, fallback_idx: int) -> str:
            idx = col_map.get(col, fallback_idx) if col_map else fallback_idx
            return cells[idx].strip() if 0 <= idx < len(cells) else ""

        name = _get("name", 0)
        low_name = name.lower()
        if low_name in _PLACEHOLDER_NAMES or (name.startswith("<") and name.endswith(">")):
            i += 1
            continue

        path_val = _get("path", 1).strip("`").strip()
        purpose = _get("purpose", 2)
        status = _get("status", len(cells) - 1 if len(cells) > 3 else 3)
        tools.append(
            {
                "name": name,
                "path": path_val,
                "purpose": purpose,
                "status": status,
            }
        )
        i += 1

    return tools


def _collect_simple_list(directory: Path, root: Path, *, md_only: bool = False) -> list[str]:
    items: list[str] = []
    for path, rel in _walk_dir_files(directory, root):
        low = path.name.lower()
        if low in ("readme.md", ".gitkeep"):
            continue
        if md_only and path.suffix.lower() != ".md":
            continue
        items.append(rel)
    return items


def _count_probes(tasks_path: Path) -> int:
    """D3/O1 (adjudicated F5-A, packet h-adea16f97d7b): the DIAG book keeps
    feeding open_probes ONLY — the PROBE/FIX separation is preserved."""
    if not tasks_path.is_file():
        return 0
    open_probes = 0
    for line in _iter_unfenced_lines(tasks_path.read_text(encoding="utf-8")):
        if _UNCHECKED_TASK_RE.match(line) and "[probe]" in line.lower():
            open_probes += 1
    return open_probes


def _count_agent_tasks(root: Path) -> int:
    """D3/O1 (adjudicated F5-A): open_tasks counts the AGENT book
    (tasks/agent.md) — open + in-flight rows — through the SANCTIONED read
    path (task_ledger.read_entries; the single-validating-CLI doctrine).
    A missing book self-seeds to zero; a malformed/unreadable book is
    best-effort zero HERE (the index never crashes over a book) — the honest
    diagnostics lane lives in inspect_attic (F6). The USER book NEVER reaches
    this counter (privacy boundary R6)."""
    result = read_entries(root, book="agent")
    if not isinstance(result, dict) or result.get("status") != "OK":
        return 0
    counts = result.get("counts") or {}
    return int(counts.get("open", 0)) + int(counts.get("in-flight", 0))


def collect_book_state(
    root: Path, *, today: datetime.date | None = None
) -> dict[str, object]:
    """Collect current workspace book state for index rendering."""
    root_res = Path(root).resolve()
    today_date = _resolve_today(today)

    knowledge = _collect_knowledge(root_res, today_date)
    stale_recipes = [
        item for item in knowledge if item["kind"] == "source-recipe" and item["stale"] is True
    ]
    verified_tools = _collect_verified_tools(root_res / "tools" / "catalog.md")
    draft_scripts = _collect_simple_list(root_res / "tools" / "drafts", root_res)
    inbox_items = _collect_simple_list(root_res / "inbox", root_res)
    workflows = _collect_simple_list(root_res / "workflows", root_res, md_only=True)
    # D3/O1 (adjudicated F5-A): open_tasks = AGENT book (open + in-flight);
    # open_probes = DIAG book (semantics unchanged). Source shift disclosed.
    open_tasks = _count_agent_tasks(root_res)
    open_probes = _count_probes(root_res / "experience" / "tasks.md")
    unverified_tools, invalid_tool_cards = collect_tool_integrity(root_res, verified_tools)
    # D2/R2 (adjudicated H7-A, packet h-c21f0e2eb3b5): catalog real-state
    # marks — detection rides H1 (_realstate via _toolcards); the Verified
    # Tools COUNT never drops (the honest-visibility policy constrains it).
    catalog_marks = collect_catalog_marks(root_res, verified_tools)

    return {
        "generated_date": today_date.isoformat(),
        "knowledge": knowledge,
        "stale_recipes": stale_recipes,
        "verified_tools": verified_tools,
        "unverified_tools": unverified_tools,
        "invalid_tool_cards": invalid_tool_cards,
        "catalog_marks": catalog_marks,
        "draft_scripts": draft_scripts,
        "inbox_items": inbox_items,
        "workflows": workflows,
        "open_tasks": open_tasks,
        "open_probes": open_probes,
    }


def render_index_markdown(state: dict[str, object]) -> str:
    """Render compact, deterministic Markdown for ``.attic/index.md``."""
    knowledge = list(state.get("knowledge", []))  # type: ignore[arg-type]
    stale_recipes = list(state.get("stale_recipes", []))  # type: ignore[arg-type]
    verified_tools = list(state.get("verified_tools", []))  # type: ignore[arg-type]
    draft_scripts = list(state.get("draft_scripts", []))  # type: ignore[arg-type]
    inbox_items = list(state.get("inbox_items", []))  # type: ignore[arg-type]
    workflows = list(state.get("workflows", []))  # type: ignore[arg-type]
    open_tasks = int(state.get("open_tasks", 0))  # type: ignore[arg-type]
    open_probes = int(state.get("open_probes", 0))  # type: ignore[arg-type]
    generated_date = str(state.get("generated_date", ""))

    # D2/R2 (adjudicated H7-A, packet h-c21f0e2eb3b5): the Verified tools
    # count stays EXACT with a LABELED breakdown — deprecated/missing are
    # annotated, never dropped (risk #3, operator-approved rendering).
    marks = list(state.get("catalog_marks", []))  # type: ignore[arg-type]
    mark_counts: dict[str, int] = {}
    for item in marks:
        wire = str(item.get("real_state", ""))
        mark_counts[wire] = mark_counts.get(wire, 0) + 1
    deprecated_count = sum(
        1 for t in verified_tools if str(t.get("status", "")).lower() == "deprecated"
    )
    breakdown: list[str] = []
    for wire, label in (
        ("missing", "missing"),
        ("empty", "empty"),
        ("unreadable-corrupt", "corrupt"),
        ("present-changed", "changed"),
    ):
        if mark_counts.get(wire):
            breakdown.append(f"| ... of which {label} | {mark_counts[wire]} |")
    if deprecated_count:
        breakdown.append(f"| ... of which deprecated | {deprecated_count} |")

    lines: list[str] = [
        "# Attic Book Index",
        "",
        f"Generated: `{generated_date}`",
        "",
        "## Summary",
        "",
        "| Metric | Count |",
        "| --- | ---: |",
        f"| Knowledge pages | {len(knowledge)} |",
        f"| Stale recipes | {len(stale_recipes)} |",
        f"| Verified tools | {len(verified_tools)} |",
    ]
    lines.extend(breakdown)
    lines.extend(
        [
            f"| Draft scripts | {len(draft_scripts)} |",
            f"| Inbox items | {len(inbox_items)} |",
            f"| Workflows | {len(workflows)} |",
            f"| Open tasks | {open_tasks} |",
            f"| Open probes | {open_probes} |",
            "",
            "## Knowledge & Source Recipes",
            "",
        ]
    )

    if not knowledge:
        lines.append("- (none)")
    else:
        for item in knowledge:
            prefix = "[STALE] " if item["stale"] else ""
            ro = "true" if item["read_only"] else "false"
            lv = item["last_verified"] or "missing"
            ttl = item["ttl_days"] if item["ttl_days"] is not None else "n/a"
            meta_parts = [f"kind={item['kind']}", f"read_only={ro}", f"ttl_days={ttl}", f"last_verified={lv}"]
            if item.get("refresh_tool"):
                meta_parts.append(f"refresh_tool={item['refresh_tool']}")
            lines.append(
                f"- {prefix}`{item['path']}` — {item['title']} ({', '.join(meta_parts)})"
            )

    lines.extend(["", "## Verified Tools", ""])
    if not verified_tools:
        lines.append("- (none)")
    else:
        for tool in verified_tools:
            status = f" [{tool['status']}]" if tool.get("status") else ""
            path_part = f" (`{tool['path']}`)" if tool.get("path") else ""
            purpose_part = f" — {tool['purpose']}" if tool.get("purpose") else ""
            lines.append(f"- `{tool['name']}`{path_part}{purpose_part}{status}")

    # Tool Integrity (backlog §6): rendered only when card state OR catalog
    # marks exist, so clean workspaces keep byte-identical indexes.
    # D2/R2 (H7-A): the lane also carries the real-state catalog marks.
    unverified_tools = list(state.get("unverified_tools", []))  # type: ignore[union-attr]
    invalid_tool_cards = list(state.get("invalid_tool_cards", []))  # type: ignore[union-attr]
    if unverified_tools or invalid_tool_cards or marks:
        lines.extend(["", "## Tool Integrity", ""])
        for item in unverified_tools:
            lines.append(
                f"- [unverified_modified] `{item['path']}` — card declares "
                f"`{item['card_status']}`, on-disk sha256 diverges from the card baseline"
            )
        for item in invalid_tool_cards:
            lines.append(f"- [invalid_card] `{item['card']}` — {item['error']}")
        for item in marks:
            wire = str(item.get("real_state", ""))
            label = _MARK_LABEL.get(wire, wire)
            detail = _MARK_DETAIL.get(wire, "real-state mark")
            lines.append(
                f"- [{label}] `{item['path']}` — catalog declares "
                f"`{item.get('declared_status', '')}`, {detail}"
            )

    for heading, items in (
        ("## Draft Scripts", draft_scripts),
        ("## Inbox", inbox_items),
        ("## Workflows", workflows),
    ):
        lines.extend(["", heading, ""])
        if not items:
            lines.append("- (none)")
            continue
        # v1.3 G4: push-excluded items render as a suppressed count, never as
        # names (fact-3 closure); allowed items still render by name.
        visible = [rel for rel in items if not _is_push_excluded(rel)]
        suppressed = len(items) - len(visible)
        for rel in visible:
            lines.append(f"- `{rel}`")
        if suppressed:
            lines.append(f"- ({suppressed} excluded)")

    lines.extend(
        [
            "",
            "## Tasks & Probes",
            "",
            # v1.4 item 10 (operator adjudication): per-metric source
            # attribution — the retired single "- Source: experience/tasks.md"
            # line misattributed the tasks count (the canonical tasks source
            # is tasks/agent.md per adjudicated F5-A).
            f"- Open tasks: {open_tasks} (`tasks/agent.md`)",
            f"- Open probes: {open_probes} (`experience/tasks.md`)",
            "",
        ]
    )
    return "\n".join(lines)


def build_index(
    root: Path, *, write: bool = True, today: datetime.date | None = None
) -> dict[str, object]:
    """Collect state, render ``.attic/index.md``, and optionally write atomically.

    Write-path locking: on an initialized attic (``.attic/`` present) the
    collect+render+write sequence runs under ``attic_lock``; bare roots and
    read-only calls (``write=False``) never take the lock.
    """
    root_res = Path(root).resolve()
    lock_ctx = (
        attic_lock(root_res)
        if write and (root_res / ATTIC_DIR).is_dir()
        else contextlib.nullcontext()
    )
    with lock_ctx:
        state = collect_book_state(root_res, today=today)
        if write:
            rendered = render_index_markdown(state)
            atomic_write_text(root_res / ATTIC_DIR / "index.md", rendered)
    return state


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[INDEX-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build_index",
        description="Build or verify .attic/index.md for a meta-pc-corp workspace.",
    )
    parser.add_argument("--root", default=None, help="Attic workspace root directory")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run check; exit 1 if .attic/index.md is missing or out of date",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.root:
        root = Path(args.root).resolve()
    else:
        root = find_attic_root() or Path.cwd().resolve()

    if not root.is_dir():
        return _emit_error(f"root directory does not exist: {root}", as_json=args.json, rc=2)

    index_path = root / ATTIC_DIR / "index.md"
    index_rel = f"{ATTIC_DIR}/index.md"

    if args.check:
        try:
            state = collect_book_state(root)
            expected = render_index_markdown(state)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return _emit_error(f"failed to collect book state: {exc}", as_json=args.json, rc=2)
        up_to_date = False
        if index_path.is_file():
            try:
                existing = index_path.read_text(encoding="utf-8").replace("\r\n", "\n")
                up_to_date = existing == expected
            except (OSError, UnicodeDecodeError) as exc:
                return _emit_error(f"failed to read {index_rel}: {exc}", as_json=args.json, rc=2)
        rc = 0 if up_to_date else 1
        status = "OK" if up_to_date else "OUT_OF_DATE"
    else:
        try:
            state = build_index(root, write=True)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return _emit_error(f"failed to write {index_rel}: {exc}", as_json=args.json, rc=2)
        up_to_date = True
        rc = 0
        status = "WRITTEN"

    if args.json:
        payload: dict[str, Any] = {
            "status": status,
            "rc": rc,
            "index_path": index_rel,
            "up_to_date": up_to_date,
            **state,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        stale_count = len(state["stale_recipes"])  # type: ignore[arg-type]
        print(
            f"[INDEX] status={status} path={index_rel} "
            f"knowledge={len(state['knowledge'])} stale={stale_count} "  # type: ignore[arg-type]
            f"inbox={len(state['inbox_items'])} drafts={len(state['draft_scripts'])}"  # type: ignore[arg-type]
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
