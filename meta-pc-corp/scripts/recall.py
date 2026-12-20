#!/usr/bin/env python3
"""Deterministic prior-art recall across a deployed attic workspace.

Searches tools (``tools/scripts``, ``tools/utilities``, ``tools/drafts``,
metadata cards ``*.meta.json``, and ``tools/catalog.md``), ``knowledge/**``,
``experience/{solutions,failures,observations}.md`` (stable IDs
``SOL-NNN`` / ``FAIL-NNN`` / ``OBS-NNN``), and ``workflows/**``, then packs
the ranked matches into four fixed sections: ``RELEVANT TOOLS``,
``RELEVANT KNOWLEDGE``, ``KNOWN PITFALLS``, ``PREVIOUS SOLUTIONS``.

Matching is case-folded substring scoring over query tokens of 2+
characters (deterministic; no randomness, no clock). Stable experience IDs
(B1/M1 adjudicated design): books carry a dedicated leading ID column and
identity comes from that column ONLY — the separation rule: an ID-like
token in any other cell is searchable text, never identity. Unmigrated
legacy 5-column books keep derived IDs (explicit mention first, else
positional), flagged ``id_source=legacy-mention``/``legacy-position`` until
``record_exp.py migrate-ids`` backfills them. Explicit ID queries resolve
across live books AND archive through the regenerable runtime index
(``.attic/runtime/experience_ids.json``; miss → bounded scan → repair) with
legacy integer equivalence (``SOL-5`` ≡ ``SOL-0005``).

Tool cards (``*.meta.json``) are the authoritative lifecycle record for a
tool (backlog §6): a valid card's effective status replaces the declared or
catalog status, and a ``verified`` claim whose on-disk canonical sha256
diverges from the card baseline is downgraded to ``unverified_modified``.
Schema-malformed cards fail closed into ``skipped_files`` — never trusted,
never crashing the recall (see ``scripts/_toolcards.py`` for the schema).

The ``--budget`` unit is CHARACTERS: the maximum total length of recalled
entry snippets summed across all sections (structural headers, entry
metadata, and paths do not count against it). Entries are packed greedily
in fixed section order; an entry that does not fit is dropped and counted
in ``dropped_by_budget``.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, find_attic_root, parse_frontmatter
    from scripts._toolcards import effective_status, load_valid_card
    from scripts.record_exp import INDEX_RELPATH, _load_index, _save_index
    from scripts.build_index import (
        _SEP_CELL_RE,
        _collect_verified_tools,
        _extract_title,
        _iter_unfenced_lines,
        _split_markdown_row,
        _walk_dir_files,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR, find_attic_root, parse_frontmatter
    from scripts._toolcards import effective_status, load_valid_card
    from scripts.record_exp import INDEX_RELPATH, _load_index, _save_index
    from scripts.build_index import (
        _SEP_CELL_RE,
        _collect_verified_tools,
        _extract_title,
        _iter_unfenced_lines,
        _split_markdown_row,
        _walk_dir_files,
    )

SECTION_KEYS = (
    "RELEVANT TOOLS",
    "RELEVANT KNOWLEDGE",
    "KNOWN PITFALLS",
    "PREVIOUS SOLUTIONS",
)
TOOL_DIRS = ("tools/scripts", "tools/utilities", "tools/drafts")
DEFAULT_BUDGET = 4000
SNIPPET_MAX = 240
PATH_WEIGHT = 4
TITLE_WEIGHT = 3
ID_WEIGHT = 10

_EXPERIENCE_SOURCES = (
    ("experience/solutions.md", "SOL", "solution", "PREVIOUS SOLUTIONS"),
    ("experience/failures.md", "FAIL", "failure", "KNOWN PITFALLS"),
    ("experience/observations.md", "OBS", "observation", "KNOWN PITFALLS"),
)

_TOKEN_RE = re.compile(r"[^\W_]{2,}", re.UNICODE)
_EXP_ID_RE = re.compile(r"\b(?:SOL|FAIL|OBS)-\d+\b", re.IGNORECASE)
# Capturing form of the query-side token pattern (prefix + serial groups).
_QUERY_ID_RE = re.compile(r"\b(SOL|FAIL|OBS)-(\d+)\b", re.IGNORECASE)
# C2/H2 (adjudicated F1): the ID-column identity forms extend to composites —
# the instance code PREPENDS to the B1 bare serial (A4F0-SOL-0042). Groups:
# (code?, TYPE, serial). The separation rule holds: identity comes from the
# ID column ONLY; bare and composite forms share the (TYPE, serial) integer
# equivalence of adjudicated P3(2).
_ID_PAIR_RE = re.compile(
    r"^(?:([0-9A-Fa-f]{4})-)?(SOL|FAIL|OBS)-(\d+)$", re.IGNORECASE
)


def _id_pair_parts(match: re.Match) -> tuple[str, str, int]:
    """(canonical ID, TYPE, serial) from an _ID_PAIR_RE match — the canonical
    form carries the instance code when the row has one (C2)."""
    code = (match.group(1) or "").upper()
    typ = match.group(2).upper()
    serial = int(match.group(3))
    canonical = f"{code}-{typ}-{serial:04d}" if code else f"{typ}-{serial:04d}"
    return canonical, typ, serial
_CATEGORY_RE = re.compile(r"^\[([^\]]+)\]")
_H1_LOCAL_RE = re.compile(r"^\s*#\s+(.+?)\s*$")

# prefix -> (live book relpath, kind, section) for the archived-ID lookup.
_BOOK_BY_PREFIX = {row[1]: (row[0], row[2], row[3]) for row in _EXPERIENCE_SOURCES}


def _query_tokens(query: str) -> list[str]:
    """Return case-folded query tokens (2+ word chars), order-preserving, deduped."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in _TOKEN_RE.findall(query):
        tok = raw.casefold()
        if tok not in seen:
            seen.add(tok)
            tokens.append(tok)
    return tokens


def _truncate(text: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) > SNIPPET_MAX:
        return collapsed[: SNIPPET_MAX - 1] + "…"
    return collapsed


def _first_docstring(text: str) -> str:
    head = text.lstrip()
    for quote in ('"""', "'''"):
        if head.startswith(quote):
            end = head.find(quote, len(quote))
            inner = head[len(quote) :] if end == -1 else head[len(quote) : end]
            for line in inner.split("\n"):
                stripped = line.strip()
                if stripped:
                    return stripped
            return ""
    return ""


def _merge_candidate(existing: dict[str, Any], incoming: dict[str, Any]) -> None:
    """Merge a lower-priority duplicate candidate into the kept one (body only)."""
    if incoming["match_body"]:
        existing["match_body"] = (
            f"{existing['match_body']}\n{incoming['match_body']}"
            if existing["match_body"]
            else incoming["match_body"]
        )
    if incoming["prio"] > existing["prio"]:
        for field in ("id", "title", "status"):
            if incoming[field]:
                existing[field] = incoming[field]
        existing["match_title"] = existing["title"]
        existing["prio"] = incoming["prio"]


def _apply_card(
    cand: dict[str, Any],
    card_name: str,
    card_purpose: str,
    card_status: str,
    card_body: str,
) -> None:
    """Merge a metadata card into its tool candidate (card outranks file-level data)."""
    if card_body:
        cand["match_body"] = (
            f"{cand['match_body']}\n{card_body}" if cand["match_body"] else card_body
        )
    if card_status:
        # Integrity-relevant (backlog §6): a valid card's effective status
        # always replaces the declared or catalog status, including the
        # ``unverified_modified`` downgrade of a diverged ``verified`` claim.
        cand["status"] = card_status
    if cand["prio"] < 2:
        if card_name:
            cand["id"] = card_name
        if card_purpose:
            cand["title"] = card_purpose
        cand["match_title"] = cand["title"]
        cand["prio"] = 2


def _collect_tool_candidates(root: Path, skipped: list[str]) -> list[dict[str, Any]]:
    by_path: dict[str, dict[str, Any]] = {}

    catalog_rel = "tools/catalog.md"
    catalog_tools: list[dict[str, str]] = []
    catalog_path = root / "tools" / "catalog.md"
    if catalog_path.is_file():
        try:
            catalog_tools = _collect_verified_tools(catalog_path)
        except (OSError, UnicodeDecodeError):
            skipped.append(catalog_rel)
    for tool in catalog_tools:
        rel = (tool.get("path") or "").strip().replace("\\", "/")
        if not rel:
            continue
        by_path[rel] = {
            "path": rel,
            "id": tool["name"],
            "title": tool["purpose"],
            "status": tool["status"],
            "kind": "tool",
            "section": "RELEVANT TOOLS",
            "match_path": rel,
            "match_title": tool["purpose"],
            "match_body": f"{tool['name']} {tool['purpose']}".strip(),
            "snippet_src": None,
            "prio": 3,
        }

    cards: dict[tuple[str, str], dict[str, Any] | None] = {}
    for tool_dir in TOOL_DIRS:
        default_status = "draft" if tool_dir == "tools/drafts" else "unregistered"
        for path, rel in _walk_dir_files(root.joinpath(*tool_dir.split("/")), root):
            name = path.name
            if name.lower() in ("readme.md", ".gitkeep"):
                continue
            if name.endswith(".meta.json"):
                stem = name[: -len(".meta.json")]
                # Fail closed (backlog §6): unreadable, invalid-JSON,
                # non-object, or schema-malformed cards are reported in
                # ``skipped_files`` and never trusted.
                data, _card_error = load_valid_card(path)
                if data is None:
                    skipped.append(rel)
                    cards[(tool_dir, stem)] = None
                    continue
                cards[(tool_dir, stem)] = data
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                skipped.append(rel)
                continue
            docstring = _first_docstring(text) if path.suffix.lower() == ".py" else ""
            title = docstring or path.stem
            cand = {
                "path": rel,
                "id": path.stem,
                "title": title,
                "status": default_status,
                "kind": "tool",
                "section": "RELEVANT TOOLS",
                "match_path": rel,
                "match_title": title,
                "match_body": docstring,
                "snippet_src": None,
                "prio": 1,
            }
            existing = by_path.get(rel)
            if existing is None:
                by_path[rel] = cand
            else:
                _merge_candidate(existing, cand)

    for (_tool_dir, stem), card in sorted(cards.items()):
        if card is None:
            continue
        target = next(
            (
                cand
                for cand in by_path.values()
                if Path(cand["path"]).parent.as_posix() == _tool_dir
                and Path(cand["path"]).stem == stem
            ),
            None,
        )
        if target is None:
            continue  # dangling card without a script file: not a recallable tool
        card_name = str(card.get("name") or "").strip()
        card_purpose = str(card.get("purpose") or "").strip()
        # Effective status (backlog §6): a ``verified`` claim whose on-disk
        # canonical sha256 diverges from the card baseline (or whose script
        # is missing) is downgraded to ``unverified_modified``.
        card_status = effective_status(card, root / target["path"])
        raw_tags = card.get("tags")
        tags_text = (
            " ".join(str(t).strip() for t in raw_tags if str(t).strip())
            if isinstance(raw_tags, list)
            else ""
        )
        card_body = " ".join(p for p in (card_name, card_purpose, tags_text, card_status) if p)
        _apply_card(target, card_name, card_purpose, card_status, card_body)

    return list(by_path.values())


def _collect_knowledge_candidates(root: Path, skipped: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path, rel in _walk_dir_files(root / "knowledge", root):
        if path.suffix.lower() != ".md":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(rel)
            continue
        meta, body = parse_frontmatter(text)
        raw_kind = meta.get("kind")
        kind = raw_kind.strip() if isinstance(raw_kind, str) and raw_kind.strip() else "note"
        if path.name.lower() == "readme.md" and kind != "source-recipe":
            continue
        title = _extract_title(meta, body, path.stem)
        out.append(
            {
                "path": rel,
                "id": rel,
                "title": title,
                "status": "",
                "kind": kind,
                "section": "RELEVANT KNOWLEDGE",
                "match_path": rel,
                "match_title": title,
                "match_body": body,
                "snippet_src": None,
                "prio": 0,
            }
        )
    return out


def _collect_workflow_candidates(root: Path, skipped: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path, rel in _walk_dir_files(root / "workflows", root):
        if path.suffix.lower() != ".md":
            continue
        if path.name.lower() in ("readme.md", ".gitkeep"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(rel)
            continue
        title = path.stem
        for line in text.replace("\r\n", "\n").split("\n"):
            m = _H1_LOCAL_RE.match(line)
            if m:
                title = m.group(1).strip()
                break
        out.append(
            {
                "path": rel,
                "id": rel,
                "title": title,
                "status": "",
                "kind": "workflow",
                "section": "RELEVANT KNOWLEDGE",
                "match_path": rel,
                "match_title": title,
                "match_body": text,
                "snippet_src": None,
                "prio": 0,
            }
        )
    return out


def _experience_entry(
    cells: list[str], rel: str, prefix: str, kind: str, section: str, position: int
) -> dict[str, Any] | None:
    if len(cells) < 2 or not any(c.strip() for c in cells[1:]):
        return None
    # Arity detection (adjudicated P2/P4): a dedicated LEADING ID cell carries
    # identity from itself ONLY — the separation rule: ID-like tokens in any
    # other cell are searchable text, never identity. Legacy 5-column rows
    # keep the derived-ID behavior (mention first, else positional), flagged
    # as legacy until `record_exp.py migrate-ids` backfills them.
    subject = ""
    id_pair = _ID_PAIR_RE.match(cells[0].strip()) if len(cells) >= 6 else None
    if id_pair is not None:
        entry_id, _typ, _serial = _id_pair_parts(id_pair)
        id_source = "column"
        category_cell = cells[2] if len(cells) > 2 else ""
        target = cells[3].strip() if len(cells) > 3 else ""
        summary = cells[4].strip() if len(cells) > 4 else ""
        if len(cells) >= 9:
            # C2 F2: the trailing authorship columns are METADATA — the
            # outcome cell is cells[5] ONLY, never polluted by the stamps.
            outcome = cells[5].strip()
            subject = cells[7].strip()
        else:
            outcome = " ".join(c.strip() for c in cells[5:] if c.strip()) if len(cells) > 5 else ""
    else:
        explicit_id: str | None = None
        for cell in cells:
            m = _EXP_ID_RE.search(cell)
            if m:
                explicit_id = m.group(0).upper()
                break
        entry_id = explicit_id or f"{prefix}-{position:03d}"
        id_source = "legacy-mention" if explicit_id else "legacy-position"
        category_cell = cells[1]
        target = cells[2].strip() if len(cells) > 2 else ""
        summary = cells[3].strip() if len(cells) > 3 else ""
        outcome = " ".join(c.strip() for c in cells[4:] if c.strip()) if len(cells) > 4 else ""
    cat_match = _CATEGORY_RE.match(category_cell.strip())
    category = cat_match.group(1).strip() if cat_match else category_cell.strip()
    title = category or entry_id
    match_body = " ".join(p for p in (target, summary, outcome) if p)
    snippet_parts = [p for p in (summary, outcome) if p]
    snippet_src = " → ".join(snippet_parts) if snippet_parts else (match_body or " ".join(cells))
    return {
        "path": rel,
        "id": entry_id,
        "title": title,
        "status": "",
        "kind": kind,
        "section": section,
        "match_path": "",  # the file path is a section-level constant: not a match signal
        "match_title": title,
        "match_body": match_body,
        "snippet_src": snippet_src,
        "id_source": id_source,
        # C2 F5-iii key (internal — surfaced only as the subject_claims
        # annotation when a subject carries contradictory claims).
        "subject": subject,
        "prio": 0,
    }


def _collect_experience_candidates(root: Path, skipped: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rel, prefix, kind, section in _EXPERIENCE_SOURCES:
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(rel)
            continue
        lines = _iter_unfenced_lines(text)
        position = 0
        i = 0
        while i < len(lines):
            if not lines[i].strip().startswith("|"):
                i += 1
                continue
            block: list[str] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            j = 0
            while j < len(block):
                cells = _split_markdown_row(block[j].strip())
                if cells and all(_SEP_CELL_RE.match(c) for c in cells):
                    j += 1  # separator row
                    continue
                if j + 1 < len(block):
                    next_cells = _split_markdown_row(block[j + 1].strip())
                    if next_cells and all(_SEP_CELL_RE.match(c) for c in next_cells):
                        j += 2  # header row followed by separator
                        continue
                position += 1
                entry = _experience_entry(cells, rel, prefix, kind, section, position)
                if entry is not None:
                    out.append(entry)
                j += 1
    return out


def _query_id_pairs(query_norm: str) -> set[tuple[str, int]]:
    """Distinct (prefix, serial-integer) pairs mentioned in a query — the
    integer form is what legacy equivalence (SOL-5 ≡ SOL-0005) keys on."""
    pairs: set[tuple[str, int]] = set()
    for m in _QUERY_ID_RE.finditer(query_norm):
        pairs.add((m.group(1).upper(), int(m.group(2))))
    return pairs


def _scan_book_file(
    root_res: Path,
    rel: str,
    prefix: str,
    kind: str,
    section: str,
    wanted_pairs: set[tuple[str, int]],
    skipped: list[str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Scan ONE book file for wanted ID pairs (bounded — one file per call).

    Returns (candidates whose ID cell matches a wanted pair, discovered
    canonical-id -> rel map used to repair the disposable lookup index).
    """
    path = root_res / rel
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        skipped.append(rel)
        return [], {}
    candidates: list[dict[str, Any]] = []
    discovered: dict[str, str] = {}
    lines = _iter_unfenced_lines(text)
    position = 0
    i = 0
    while i < len(lines):
        if not lines[i].strip().startswith("|"):
            i += 1
            continue
        block: list[str] = []
        while i < len(lines) and lines[i].strip().startswith("|"):
            block.append(lines[i])
            i += 1
        j = 0
        while j < len(block):
            cells = _split_markdown_row(block[j].strip())
            if cells and all(_SEP_CELL_RE.match(c) for c in cells):
                j += 1  # separator row
                continue
            if j + 1 < len(block):
                next_cells = _split_markdown_row(block[j + 1].strip())
                if next_cells and all(_SEP_CELL_RE.match(c) for c in next_cells):
                    j += 2  # header row followed by separator
                    continue
            position += 1
            id_pair = _ID_PAIR_RE.match(cells[0].strip()) if cells else None
            if id_pair:
                canonical, typ, serial = _id_pair_parts(id_pair)
                pair = (typ, serial)
                discovered[canonical] = rel  # C2: canonical keys carry the code
                if pair in wanted_pairs:
                    entry = _experience_entry(cells, rel, prefix, kind, section, position)
                    if entry is not None:
                        candidates.append(entry)
            j += 1
    return candidates, discovered


def _collect_archived_id_candidates(
    root_res: Path,
    query: str,
    live_pairs: set[tuple[str, int]],
    skipped: list[str],
) -> list[dict[str, Any]]:
    """Adjudicated P4: explicit-ID lookup across live AND archive WITHOUT
    full-archive reads. The regenerable runtime index (`.attic/runtime/`)
    resolves canonical IDs to files in O(1); unresolved IDs fall back to a
    bounded scan of that book's own files, and the cache is REPAIRED
    best-effort — the books remain the single source of truth, so drift is
    impossible by construction. Queries without ID tokens never touch the
    archive (deterministic, zero extra reads)."""
    wanted = {
        pair for pair in _query_id_pairs(query.casefold()) if pair not in live_pairs
    }
    if not wanted:
        return []
    candidates: list[dict[str, Any]] = []
    discovered: dict[str, str] = {}
    resolved: set[tuple[str, int]] = set()
    index = _load_index(root_res)

    def _try_rel(rel: str, pair: tuple[str, int]) -> bool:
        book_prefix, kind, section = _BOOK_BY_PREFIX[pair[0]]
        before = len(candidates)
        file_candidates, file_discovered = _scan_book_file(
            root_res, rel, book_prefix, kind, section, {pair}, skipped
        )
        candidates.extend(file_candidates)
        discovered.update(file_discovered)
        return len(candidates) > before

    # Fast path: the index maps canonical IDs to their file (live or archive).
    for pair in sorted(wanted):
        rel = index.get(f"{pair[0]}-{pair[1]:04d}")
        if rel and _try_rel(rel, pair):
            resolved.add(pair)

    # Bounded scan for unresolved IDs: the book's live file (survives a stale
    # index entry) then its archive files in stamp order.
    unresolved = {pair for pair in wanted if pair not in resolved}
    if unresolved:
        for pair in sorted(unresolved):
            rel_live = _BOOK_BY_PREFIX[pair[0]][0]
            stem = Path(rel_live).stem
            scan_rels = [rel_live]
            archive_dir = root_res / "archive" / "experience"
            if archive_dir.is_dir():
                scan_rels.extend(
                    p.relative_to(root_res).as_posix()
                    for p in sorted(archive_dir.glob(f"{stem}_*.md"))
                )
            for rel in scan_rels:
                if _try_rel(rel, pair):
                    resolved.add(pair)
                    break
        # Repair the disposable cache (never fail the recall over it).
        if discovered and (root_res / ATTIC_DIR).is_dir():
            try:
                merged = dict(index)
                merged.update(discovered)
                _save_index(root_res, merged)
            except OSError:
                pass
    return candidates


def _score_candidate(tokens: list[str], cand: dict[str, Any], query_norm: str) -> int:
    score = 0
    path_norm = cand["match_path"].casefold()
    title_norm = cand["match_title"].casefold()
    body_norm = cand["match_body"].casefold()
    for tok in tokens:
        if tok in path_norm:
            score += PATH_WEIGHT
        if tok in title_norm:
            score += TITLE_WEIGHT
        score += body_norm.count(tok)
    entry_id = cand["id"].casefold()
    if entry_id and entry_id in query_norm:
        score += ID_WEIGHT
    else:
        # Legacy integer equivalence (adjudicated P3(2)): SOL-5 / sol-05 boost
        # the canonical SOL-0005 entry exactly as the literal string does.
        # C2: composites key on the same (TYPE, serial) integer equivalence.
        id_pair = _ID_PAIR_RE.match(cand["id"])
        if id_pair:
            _canonical, typ, serial = _id_pair_parts(id_pair)
            if _query_id_pairs(query_norm) & {(typ, serial)}:
                score += ID_WEIGHT
    return score


def _entry_snippet(cand: dict[str, Any], tokens: list[str]) -> str:
    if cand["snippet_src"] is not None:
        source = str(cand["snippet_src"])
    elif cand["section"] == "RELEVANT TOOLS":
        source = cand["title"] or cand["match_body"] or cand["path"]
    else:
        source = cand["match_body"] or cand["title"] or cand["path"]
    for raw in source.split("\n"):
        line = " ".join(raw.split())
        if not line:
            continue
        low = line.casefold()
        if any(tok in low for tok in tokens):
            return _truncate(line)
    for raw in source.split("\n"):
        line = " ".join(raw.split())
        if line:
            return _truncate(line)
    return _truncate(cand["title"] or cand["path"])


def _public_entry(cand: dict[str, Any], score: int, snippet: str) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": cand["id"],
        "path": cand["path"],
        "title": cand["title"],
        "score": score,
        "snippet": snippet,
        "kind": cand["kind"],
    }
    if cand["section"] == "RELEVANT TOOLS":
        entry["status"] = cand["status"]
    if "id_source" in cand:
        # Adjudicated P4: identity provenance — "column" (ID-column book) or
        # "legacy-mention"/"legacy-position" (unmigrated book, flagged).
        entry["id_source"] = cand["id_source"]
    if "subject_claims" in cand:
        # C2 F5-iii: contradictory-claim annotation — BOTH sources listed,
        # nothing auto-resolved («последняя правка ≠ истина»).
        entry["subject_claims"] = cand["subject_claims"]
    return entry


def _annotate_subject_claims(candidates: list[dict[str, Any]]) -> None:
    """C2 F5-iii (detection only): cross-ID contradictory claims about one
    subject — every entry of a contradicting group is annotated with the
    sorted source-ID list; BOTH sources stay live, nothing is auto-resolved
    (reconciliation = an operator decision recorded in the task book).
    Claim signature = the entry match body (target+summary+outcome): distinct
    bodies under one subject within one book = contradictory claims."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for cand in candidates:
        subject = str(cand.get("subject", ""))
        if subject:
            groups.setdefault((str(cand["path"]), subject), []).append(cand)
    for group in groups.values():
        claims = {str(e.get("match_body", "")) for e in group}
        if len(claims) > 1:
            sources = sorted({str(e["id"]) for e in group})
            for entry in group:
                entry["subject_claims"] = sources


def _rank_and_pack(
    candidates: list[dict[str, Any]], tokens: list[str], budget: int, query_norm: str
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    ranked: list[tuple[int, dict[str, Any]]] = []
    for cand in candidates:
        score = _score_candidate(tokens, cand, query_norm)
        if score > 0:
            ranked.append((score, cand))

    sections: dict[str, list[tuple[int, dict[str, Any]]]] = {k: [] for k in SECTION_KEYS}
    for score, cand in ranked:
        sections[str(cand["section"])].append((score, cand))
    for section in SECTION_KEYS:
        sections[section].sort(key=lambda pair: (-pair[0], pair[1]["path"], pair[1]["id"]))

    packed: dict[str, list[dict[str, Any]]] = {k: [] for k in SECTION_KEYS}
    remaining = budget
    dropped = 0
    for section in SECTION_KEYS:
        for score, cand in sections[section]:
            snippet = _entry_snippet(cand, tokens)
            if len(snippet) <= remaining:
                remaining -= len(snippet)
                packed[section].append(_public_entry(cand, score, snippet))
            else:
                dropped += 1
    return packed, dropped


def recall_workspace(root: Path, query: str, *, budget: int = DEFAULT_BUDGET) -> dict[str, Any]:
    """Deterministically recall prior art from an attic workspace root."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
        raise ValueError("budget must be a non-negative integer")
    root_res = Path(root).resolve()
    if not root_res.is_dir():
        raise ValueError(f"root directory does not exist: {root_res}")

    tokens = _query_tokens(query)
    query_norm = query.casefold()
    skipped: list[str] = []
    candidates: list[dict[str, Any]] = []
    candidates.extend(_collect_tool_candidates(root_res, skipped))
    candidates.extend(_collect_knowledge_candidates(root_res, skipped))
    candidates.extend(_collect_workflow_candidates(root_res, skipped))
    experience = _collect_experience_candidates(root_res, skipped)
    candidates.extend(experience)
    # P4: explicit ID queries also resolve against the archive (index first,
    # bounded scan + repair on miss); plain text queries never read archives.
    live_pairs: set[tuple[str, int]] = set()
    for cand in experience:
        id_pair = _ID_PAIR_RE.match(str(cand["id"]))
        if id_pair:
            _canonical, typ, serial = _id_pair_parts(id_pair)
            live_pairs.add((typ, serial))
    candidates.extend(_collect_archived_id_candidates(root_res, query, live_pairs, skipped))

    # C2 F5-iii detection pass (R7: no new CLI family — the annotation rides
    # the existing recall report): contradictory claims on one subject are
    # REPORTED with both sources, never auto-resolved.
    _annotate_subject_claims(candidates)

    sections, dropped = _rank_and_pack(candidates, tokens, budget, query_norm)
    return {
        "status": "OK",
        "query": query,
        "budget": budget,
        "root": root_res.as_posix(),
        "sections": sections,
        "dropped_by_budget": dropped,
        "skipped_files": sorted(set(skipped)),
    }


def render_recall_text(payload: dict[str, Any]) -> str:
    """Render a recall payload as deterministic plain text."""
    query = " ".join(str(payload.get("query", "")).split())
    sections = payload.get("sections", {})  # type: ignore[union-attr]
    total = sum(len(entries) for entries in sections.values())  # type: ignore[union-attr]
    lines = [
        f'[RECALL] status=OK query="{query}" budget={payload.get("budget")} '
        f"matches={total} dropped={payload.get('dropped_by_budget', 0)}"
    ]
    for section in SECTION_KEYS:
        lines.append(f"== {section} ==")
        entries = sections.get(section, [])  # type: ignore[union-attr]
        if not entries:
            lines.append("- (none)")
            continue
        for entry in entries:
            status = entry.get("status") or entry.get("kind") or ""
            lines.append(
                f"- [{entry['id']}] {entry['path']} "
                f"({status}, score={entry['score']}) {entry['snippet']}"
            )
    return "\n".join(lines) + "\n"


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[RECALL-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="recall",
        description="Deterministic prior-art recall across an attic workspace "
        "(tools, knowledge, experience, workflows).",
    )
    parser.add_argument(
        "--query",
        required=True,
        help="Search text; matched case-insensitively (tokens of 2+ characters, "
        "substring scoring) against tools, knowledge, experience, and workflows",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=DEFAULT_BUDGET,
        help=f"Budget unit: CHARACTERS — maximum total length of recalled entry "
        f"snippets summed across all sections (structural headers, paths, and entry "
        f"metadata do not count). 0 suppresses all entry content; negative is "
        f"rejected with rc 2. Default: {DEFAULT_BUDGET}",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Attic workspace root directory (default: nearest attic upward from cwd, else cwd)",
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

    try:
        payload = recall_workspace(root, args.query, budget=args.budget)
    except ValueError as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)
    except (OSError, UnicodeDecodeError) as exc:
        return _emit_error(f"recall failed: {exc}", as_json=args.json, rc=2)

    if args.json:
        print(json.dumps({**payload, "rc": 0}, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render_recall_text(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())