#!/usr/bin/env python3
"""Deterministic prior-art recall across a deployed attic workspace.

Searches tools (``tools/scripts``, ``tools/utilities``, ``tools/drafts``,
metadata cards ``*.meta.json``, and ``tools/catalog.md``), ``knowledge/**``,
``experience/{solutions,failures,observations}.md`` (stable IDs
``SOL-NNN`` / ``FAIL-NNN`` / ``OBS-NNN``), and ``workflows/**``, then packs
the ranked matches into four fixed sections: ``RELEVANT TOOLS``,
``RELEVANT KNOWLEDGE``, ``KNOWN PITFALLS``, ``PREVIOUS SOLUTIONS``.

Matching is case-folded substring scoring over query tokens of 2+
characters (deterministic; no randomness; no clock unless freshness ``as_of``
is requested). Stable experience IDs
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

D2/R2 (adjudicated H1/H3/H4-B/H5-B/H6-C2, packet h-c21f0e2eb3b5): tools
carry an ORTHOGONAL real_state verdict — missing / empty / unreadable-corrupt /
present-changed, parse-only, never executed; a healthy tool or a legacy card
(no hash baseline) carries NO annotation (the honest gap). Knowledge
source-recipes and experience books with page-level frontmatter carry a
``freshness`` verdict on the build_index TTL vocabulary, and the payload
carries ``as_of`` (the freshness reference date — explicit ``today`` or the
calendar day). Render decoration rides OUTSIDE the snippet value
(``[MISSING]``/``[STALE]`` — the C2 snippet isolation stays untouched).
Explicit-ID lookup gains an in-memory bounded suffix probe: composite index
keys (``CODE-TYPE-NNNN``) resolve bare queries without a scan or book writes.

The ``--budget`` unit is CHARACTERS: the maximum total length of recalled
entry snippets summed across all sections (structural headers, entry
metadata, and paths do not count against it). Packing follows the
adjudicated G2 reservation: exact-ID archive hits PRE-SEED the pack (never
reservation-competed); each non-empty section then reserves its BEST-ranked
entry — score, verified-status rank, knowledge ``last_verified`` (today's
signals only; the ranking function is the R2 freshness plug-in interface) —
before today's global relevance greedy packs the leftover. Fit stays greedy,
so tiny budgets degrade to the first section. An entry that does not fit is
dropped and counted in ``dropped_by_budget``; the accounting identity
``sum(snippets) <= budget`` and ``dropped == total - emitted`` survives any
reservation, and the section order is never reordered.

Empty-result morphology (adjudicated G3): a query with ZERO matches (nothing
scored AND nothing budget-dropped) retries once with deterministic bounded
prefix variants — every token of 5+ characters contributes its prefixes of
``PREFIX_FLOOR`` (4) or more characters, longest first — and the expansion is
logged honestly in the payload ``requery`` key. Non-empty results NEVER
re-query (zero precision loss); the re-query covers empty RESULTS, never
empty INPUT (fail-closed). The workspace synonym dictionary — an
operator-curated page ``personalization/synonyms.md`` (per-workspace,
gitignored/local, never product-shipped) — holds one group per line:
``canonical = variant, variant, ...`` (case-folded; ``#`` comments, blank
lines and malformed lines ignored; an unreadable page is skipped gracefully,
never a crash). A query token that is a group member expands with the
group's other members before scoring; the applied map is recorded in the
payload ``dictionary`` key.

Response format (adjudicated G4; both knobs default OFF → today's bytes):
``--max-answer-chars`` limits the real size of the rendered answer —
entries are DROPPED (worst relevance first, counted in ``answer_dropped``),
never silently cut; the structural render floor is never trimmed. The cap
measures the render actually emitted (``--compact`` aware) and a floor above
the cap raises ``measure.over_limit`` honestly (v1.4 Bug 3).
``--compact`` renders one-line entries (id+path+snippet retained) with
minimal structural headers and provenance lines; text mode only.
Measurement is ungated: ``measure`` reports the final text+JSON sizes
(self-excluding, disclosed) with entry paths/titles. Every entry carries
id+path — full text on demand = read the file at the path (no new surface).

Provenance (adjudicated G5): additive ``provenance`` keys on the JSON
surface ONLY, projected from EXISTING fields — experience: Target = source,
Problem = known_error, Verified Solution = applicability limits; tool cards:
purpose/tags/status; knowledge: frontmatter+body. The text render snippet is
UNTOUCHED (the C2 outcome-isolation discipline — authorship never enters
snippets); provenance lines render only in the opt-in compact format. NO
schema is invented: the alternatives seam has no dedicated field on any
surface today — alternatives stay preserved via full-text-on-demand only.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, find_attic_root, parse_frontmatter
    from scripts._realstate import freshness_verdict, inspect_script, resolve_today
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
    from scripts._realstate import freshness_verdict, inspect_script, resolve_today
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

# D1/R1 (adjudicated G3): the workspace synonym dictionary page — the format
# is documented in the module docstring (operator-curated, never shipped).
SYNONYM_PAGE_RELPATH = "personalization/synonyms.md"
# The bounded prefix floor for the empty-result re-query variants.
PREFIX_FLOOR = 4
# D1/R1 (adjudicated G2): verified-status rank for the reservation tie-break
# (card effective_status); entries without a declared status rank last.
_STATUS_RANK = {"verified": 0, "unverified_modified": 1, "unregistered": 2, "draft": 2}

_EXPERIENCE_SOURCES = (
    ("experience/solutions.md", "SOL", "solution", "PREVIOUS SOLUTIONS"),
    ("experience/failures.md", "FAIL", "failure", "KNOWN PITFALLS"),
    ("experience/observations.md", "OBS", "observation", "KNOWN PITFALLS"),
)

_TOKEN_RE = re.compile(r"[^\W_]{2,}", re.UNICODE)
_EXP_ID_RE = re.compile(r"\b(?:SOL|FAIL|OBS)-\d+\b", re.IGNORECASE)
# Capturing form of the query-side token pattern (prefix + serial groups).
_QUERY_ID_RE = re.compile(r"\b(SOL|FAIL|OBS)-(\d+)\b", re.IGNORECASE)
# A24 auditor finding #3 (v1.4 HANDOFF.ru.md §3): the query side KEEPS the
# install code — a FULL composite ID (CODE-TYPE-NNNN) parses as a TRIPLE, so
# serial-only equivalence can never outweigh the exact entry.
_QUERY_TRIPLE_RE = re.compile(
    r"\b([0-9A-Fa-f]{4})-(SOL|FAIL|OBS)-(\d+)\b", re.IGNORECASE
)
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


def _prefix_variant_tokens(tokens: list[str]) -> list[str]:
    """Deterministic bounded prefix variants for the empty-result re-query
    (adjudicated G3): every token longer than ``PREFIX_FLOOR`` contributes
    ALL its prefixes of ``PREFIX_FLOOR``+ characters (longest first); shorter
    tokens pass through unchanged. The result equals the input when nothing
    can be shortened (no retry information gain → the caller skips)."""
    variants: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if len(tok) > PREFIX_FLOOR:
            for k in range(len(tok) - 1, PREFIX_FLOOR - 1, -1):
                prefix = tok[:k]
                if prefix not in seen:
                    seen.add(prefix)
                    variants.append(prefix)
        elif tok not in seen:
            seen.add(tok)
            variants.append(tok)
    return variants


def _load_synonym_groups(root: Path) -> tuple[list[list[str]], str]:
    """Load the operator-curated synonym dictionary (adjudicated G3).

    Returns ``(groups, page_state)`` with ``page_state`` one of ``absent`` /
    ``readable`` / ``unreadable`` and ``groups`` the case-folded member lists
    in file order. Malformed lines (no ``=``, single member) are skipped
    gracefully; an unreadable page NEVER crashes the recall."""
    path = root.joinpath(*SYNONYM_PAGE_RELPATH.split("/"))
    if not path.is_file():
        return [], "absent"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return [], "unreadable"
    groups: list[list[str]] = []
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        canonical, sep, variants = line.partition("=")
        if not sep:
            continue
        members: list[str] = []
        for raw in [canonical, *variants.split(",")]:
            tok = raw.strip().casefold()
            if tok and tok not in members:
                members.append(tok)
        if len(members) >= 2:
            groups.append(members)
    return groups, "readable"


def _apply_dictionary(tokens: list[str], groups: list[list[str]]) -> dict[str, list[str]]:
    """Expand query tokens through the dictionary (adjudicated G3): a token
    that is a member of a group adds the group's OTHER members (file order).
    Deterministic; returns the applied map ``{token: [added, ...]}``."""
    applied: dict[str, list[str]] = {}
    for group in groups:
        for tok in tokens:
            if tok not in group:
                continue
            added = applied.setdefault(tok, [])
            for member in group:
                if member != tok and member not in added:
                    added.append(member)
    return applied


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
        if tags_text:
            # D1/R1 (adjudicated G5): card tags ride the provenance projection.
            target["tags"] = tags_text

    # D2/R2 (adjudicated H1-A/H3): the ORTHOGONAL real-state dimension —
    # detection rides _realstate (parse-only, never executed); only PROBLEM
    # values annotate (missing/empty/corrupt/changed): a present file without
    # a hash baseline carries NO verdict (the honest gap), and a matching
    # baseline is the healthy path (no annotation noise).
    for rel, cand in by_path.items():
        parent = Path(rel).parent.as_posix()
        stem = Path(rel).stem
        verdict = inspect_script(root, rel, cards.get((parent, stem)))
        state = verdict["real_state"]
        if state is not None and state != "present-matching":
            cand["real_state"] = state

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
                # D1/R1 (adjudicated G2 tie-break + G5 projection): the
                # frontmatter verification date where parseable.
                "last_verified": str(meta.get("last_verified") or "").strip(),
                # D2/R2 (adjudicated H4-B): the recipe TTL rides the same
                # freshness vocabulary build_index consumes.
                "ttl_days": (
                    meta.get("ttl_days")
                    if isinstance(meta.get("ttl_days"), int)
                    and not isinstance(meta.get("ttl_days"), bool)
                    else None
                ),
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
        # D1/R1 (adjudicated G5): the cell projections for the additive
        # provenance surface — internal keys, projected JSON-surface-only.
        "target": target,
        "summary": summary,
        "outcome": outcome,
        "prio": 0,
        # A24 #3: the row position within the book — the pack key
        # disambiguates duplicate-ID rows (a tamper/merge signal surfaced
        # via `conflict`, never silently deduped).
        "position": position,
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


def _book_freshness_map(
    root_res: Path, today_res: datetime.date
) -> dict[str, dict[str, Any]]:
    """D2/R2 (adjudicated H4-B): page-level frontmatter freshness for the
    experience books — a book whose frontmatter carries ``last_verified`` or
    ``ttl_days`` hands its entries the page verdict; a book without those keys
    carries NO freshness (zero change). The four table parsers ignore the
    frontmatter block (tolerance pinned in TestR2BookFrontmatterTolerance)."""
    out: dict[str, dict[str, Any]] = {}
    for rel, _prefix, _kind, _section in _EXPERIENCE_SOURCES:
        path = root_res / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # the collector reports unreadable books in skipped_files
        meta, _body = parse_frontmatter(text)
        if "last_verified" not in meta and "ttl_days" not in meta:
            continue
        out[rel] = freshness_verdict(
            meta.get("last_verified"), meta.get("ttl_days"), today_res
        )
    return out


def _query_id_pairs(query_norm: str) -> set[tuple[str, int]]:
    """Distinct (prefix, serial-integer) pairs mentioned in a query — the
    integer form is what legacy equivalence (SOL-5 ≡ SOL-0005) keys on."""
    pairs: set[tuple[str, int]] = set()
    for m in _QUERY_ID_RE.finditer(query_norm):
        pairs.add((m.group(1).upper(), int(m.group(2))))
    return pairs


def _query_id_triples(query_norm: str) -> set[tuple[str, str, int]]:
    """Distinct (CODE, TYPE, serial-integer) triples mentioned in a query —
    A24 #3: the install code SURVIVES query parsing (the pair-only parse
    dropped it, making a foreign same-serial row score equal to the exact
    entry and suppressing its archive lookup)."""
    triples: set[tuple[str, str, int]] = set()
    for m in _QUERY_TRIPLE_RE.finditer(query_norm):
        triples.add((m.group(1).upper(), m.group(2).upper(), int(m.group(3))))
    return triples


def _scan_book_file(
    root_res: Path,
    rel: str,
    prefix: str,
    kind: str,
    section: str,
    wanted_pairs: set[tuple[str, int]],
    skipped: list[str],
    exact_canonical: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Scan ONE book file for wanted ID pairs (bounded — one file per call).

    ``exact_canonical`` (A24 #3): when set, ONLY rows whose canonical ID is
    in the set become candidates (discovery still records every row seen —
    the composite-query scan must not stop at a foreign code's pair-level
    hit).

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
                if pair in wanted_pairs and (
                    exact_canonical is None or canonical in exact_canonical
                ):
                    entry = _experience_entry(cells, rel, prefix, kind, section, position)
                    if entry is not None:
                        candidates.append(entry)
            j += 1
    return candidates, discovered


def _collect_archived_id_candidates(
    root_res: Path,
    query: str,
    live_pairs: set[tuple[str, int]],
    live_triples: set[tuple[str, str, int]],
    skipped: list[str],
) -> list[dict[str, Any]]:
    """Adjudicated P4: explicit-ID lookup across live AND archive WITHOUT
    full-archive reads. The regenerable runtime index (`.attic/runtime/`)
    resolves canonical IDs to files in O(1); unresolved IDs fall back to a
    bounded scan of that book's own files, and the cache is REPAIRED
    best-effort — the books remain the single source of truth, so drift is
    impossible by construction. Queries without ID tokens never touch the
    archive (deterministic, zero extra reads).

    A24 auditor finding #3: TRIPLE-AWARE suppression and scanning — a query
    naming a full composite (CODE-TYPE-NNNN) is suppressed ONLY by the same
    full triple in the live book (a foreign live row with the same serial
    must never suppress the archive lookup of the exact record), and its
    scan keeps ONLY exact-canonical candidates (a pair-level hit on a
    FOREIGN code never stops the search)."""
    q_norm = query.casefold()
    q_triples = _query_id_triples(q_norm)
    triple_pairs = {(typ, serial) for (_code, typ, serial) in q_triples}
    wanted_pairs = {
        pair
        for pair in _query_id_pairs(q_norm)
        if pair not in live_pairs and pair not in triple_pairs
    }
    wanted_triples = {triple for triple in q_triples if triple not in live_triples}
    if not wanted_pairs and not wanted_triples:
        return []
    candidates: list[dict[str, Any]] = []
    discovered: dict[str, str] = {}
    bounded = False
    index = _load_index(root_res)

    def _try_rel(rel: str, pair: tuple[str, int], exact: set[str] | None) -> bool:
        book_prefix, kind, section = _BOOK_BY_PREFIX[pair[0]]
        before = len(candidates)
        file_candidates, file_discovered = _scan_book_file(
            root_res, rel, book_prefix, kind, section, {pair}, skipped, exact
        )
        candidates.extend(file_candidates)
        discovered.update(file_discovered)
        return len(candidates) > before

    def _scan_rels(typ: str) -> list[str]:
        rel_live = _BOOK_BY_PREFIX[typ][0]
        scan_rels = [rel_live]
        archive_dir = root_res / "archive" / "experience"
        if archive_dir.is_dir():
            stem = Path(rel_live).stem
            scan_rels.extend(
                p.relative_to(root_res).as_posix()
                for p in sorted(archive_dir.glob(f"{stem}_*.md"))
            )
        return scan_rels

    # (1) Full-composite queries: the EXACT index key first, then EVERY book
    #     file (live + archive, stamp order) until the exact canonical row is
    #     found — no early pair-level break across foreign codes.
    for code, typ, serial in sorted(wanted_triples):
        pair = (typ, serial)
        canonical = f"{code}-{typ}-{serial:04d}"
        rel = index.get(canonical)
        if rel and _try_rel(rel, pair, {canonical}):
            continue
        bounded = True
        for rel in _scan_rels(typ):
            if _try_rel(rel, pair, {canonical}):
                break
    # (2) Bare (TYPE, serial) queries — the adjudicated fast path (D2/R2
    #     H6-C2: sorted suffix probe over composite index keys, first hit
    #     wins, no dual-key writes — bare keys collide across codes) then the
    #     bounded-scan fallback. Unchanged legacy semantics.
    for pair in sorted(wanted_pairs):
        bare_key = f"{pair[0]}-{pair[1]:04d}"
        candidate_rels: list[str | None] = [index.get(bare_key)]
        candidate_rels.extend(
            index[k] for k in sorted(index) if k != bare_key and k.endswith(f"-{bare_key}")
        )
        resolved = False
        for rel in candidate_rels:
            if rel and _try_rel(rel, pair, None):
                resolved = True
                break
        if not resolved:
            bounded = True
            for rel in _scan_rels(pair[0]):
                if _try_rel(rel, pair, None):
                    break
    # Repair the disposable cache (never fail the recall over it) — only
    # when a bounded scan ran (a fast-path-only resolution has nothing to
    # teach the index; the historical write posture is preserved).
    if bounded and discovered and (root_res / ATTIC_DIR).is_dir():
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
        # A24 #3: when the query NAMES a full composite for this (TYPE,
        # serial), the serial-only equivalence does NOT boost — a foreign
        # same-serial row must never outrank the exact entry.
        id_pair = _ID_PAIR_RE.match(cand["id"])
        if id_pair:
            _canonical, typ, serial = _id_pair_parts(id_pair)
            if (
                not any(
                    t == typ and s == serial
                    for (_code, t, s) in _query_id_triples(query_norm)
                )
                and _query_id_pairs(query_norm) & {(typ, serial)}
            ):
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


def _provenance_projection(cand: dict[str, Any]) -> dict[str, str]:
    """D1/R1 (adjudicated G5): project provenance from EXISTING fields only —
    experience: Target = source/scope link, Problem = known error, Verified
    Solution = applicability limits; tool cards: purpose/tags/status;
    knowledge/workflows: frontmatter + body. NO schema is invented: the
    alternatives seam has no dedicated field on any surface today —
    alternatives are preserved via full-text-on-demand only (every entry
    carries id+path; read the file for the full text)."""
    kind = str(cand.get("kind", ""))
    prov: dict[str, str] = {}
    if kind in ("solution", "failure", "observation"):
        if cand.get("target"):
            prov["source"] = str(cand["target"])
        if cand.get("summary"):
            prov["known_error"] = str(cand["summary"])
        if cand.get("outcome"):
            prov["limits"] = str(cand["outcome"])
        return prov
    if kind == "tool":
        prov["source"] = str(cand["path"])
        if cand.get("title"):
            prov["purpose"] = str(cand["title"])
        if cand.get("status"):
            prov["status"] = str(cand["status"])
        if cand.get("tags"):
            prov["tags"] = str(cand["tags"])
        return prov
    prov["source"] = str(cand["path"])
    if cand.get("title"):
        prov["title"] = str(cand["title"])
    if cand.get("last_verified"):
        prov["last_verified"] = str(cand["last_verified"])
    return prov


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
    if "conflict" in cand:
        # A24 #3: duplicate-full-ID tamper/merge marker (additive surface —
        # both rows stay live, nothing auto-resolved).
        entry["conflict"] = cand["conflict"]
    if "real_state" in cand:
        # D2/R2 (adjudicated H1-A/H2-B): the ORTHOGONAL real-state dimension —
        # problem values only; the declared lifecycle layer stays wire-compatible.
        entry["real_state"] = cand["real_state"]
    if "freshness" in cand:
        # D2/R2 (adjudicated H4-B/H5): the freshness verdict on the build_index
        # TTL vocabulary (recipes + experience-book frontmatter).
        entry["freshness"] = cand["freshness"]
    prov = _provenance_projection(cand)
    if prov:
        # D1/R1 (adjudicated G5): additive JSON-surface-only provenance —
        # the TEXT render snippet stays untouched (C2 outcome isolation).
        entry["provenance"] = prov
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


def _mark_duplicate_id_conflicts(cands: list[dict[str, Any]]) -> None:
    """A24 #3: two DIFFERENT rows sharing ONE full ID inside the SAME book
    are a tamper/merge signal — every member carries a `conflict` marker
    instead of the pack silently deduping by (path, id): the pack key now
    carries the row position, so BOTH rows reach the operator and
    reconciliation stays an operator decision (nothing auto-resolved)."""
    counts: dict[tuple[str, str], int] = {}
    for cand in cands:
        key = (str(cand["path"]), str(cand["id"]))
        counts[key] = counts.get(key, 0) + 1
    for cand in cands:
        if counts[(str(cand["path"]), str(cand["id"]))] > 1:
            cand["conflict"] = (
                "duplicate ID row in the same book — tamper/merge signal; "
                "both rows surfaced, reconciliation is an operator decision"
            )


def _reservation_order(
    pairs: list[tuple[int, dict[str, Any]]]
) -> list[tuple[int, dict[str, Any]]]:
    """G2 deterministic TOTAL tie-break (adjudicated): score ↓, then
    verified-status rank ↑ (card effective_status: verified >
    unverified_modified > unregistered/draft), then knowledge ``last_verified``
    ↓ (where parseable), then path/id lexicographic. Stable multi-sort (least
    significant key first) composes the comparator. Consumes ONLY today's
    signals — this ranking function is R2's plug-in interface (freshness /
    repeatability invention is R2's job per the Q4 bounds)."""
    ordered = list(pairs)
    ordered.sort(key=lambda p: p[1]["path"])
    ordered.sort(key=lambda p: p[1]["id"])
    ordered.sort(key=lambda p: str(p[1].get("last_verified", "") or ""), reverse=True)
    ordered.sort(key=lambda p: _STATUS_RANK.get(str(p[1].get("status", "")), 3))
    ordered.sort(key=lambda p: -p[0])
    return ordered


def _worst_entry(payload: dict[str, Any]) -> tuple[str, int] | None:
    """Deterministic cap-drop order (adjudicated G4 ``--max-answer-chars``):
    the lowest-scoring entry first; ties drop the LAST display position in
    the LAST section (worst relevance first). Returns ``(section, position)``
    or ``None`` when no entries remain."""
    best_key: tuple[int, int, int] | None = None
    worst: tuple[str, int] | None = None
    for sec_idx, section in enumerate(SECTION_KEYS):
        entries = payload.get("sections", {}).get(section, [])  # type: ignore[union-attr]
        for pos, entry in enumerate(entries):
            key = (int(entry.get("score", 0)), -sec_idx, -pos)
            if best_key is None or key < best_key:
                best_key = key
                worst = (section, pos)
    return worst


def _rank_and_pack(
    candidates: list[dict[str, Any]],
    tokens: list[str],
    budget: int,
    query_norm: str,
    preseed_keys: frozenset[tuple[str, str]] = frozenset(),
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Pack ranked matches under the budget (adjudicated G2 reservation):
    (0) exact-ID pre-seed — P4 archive-ID hits pack FIRST, never
    reservation-competed; (1) reservation pass — each non-empty section packs
    its BEST entry (reservation order) against the shared leftover, in
    SECTION_KEYS order (a best that does not fit flows through to pass 2);
    (2) today's global relevance greedy over the leftover. Fit stays greedy —
    tiny budgets degrade to today's pinned behavior. The accounting identity
    survives any reservation: ``sum(snippets) <= budget`` and ``dropped ==
    total - emitted``. Display order within sections is today's
    ``(-score, path, id)`` regardless of packing priority; the section order
    is never reordered."""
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
    consumed: set[tuple[str, str]] = set()

    # (0) exact-ID-first: archive-ID hits pre-seed the pack (P4 path).
    for section in SECTION_KEYS:
        for score, cand in sections[section]:
            key = (str(cand["path"]), str(cand["id"]), cand.get("position", -1))
            if key not in preseed_keys or key in consumed:
                continue
            consumed.add(key)
            snippet = _entry_snippet(cand, tokens)
            if len(snippet) <= remaining:
                remaining -= len(snippet)
                packed[section].append(_public_entry(cand, score, snippet))
            else:
                dropped += 1

    # (1) reservation pass: each non-empty section's BEST entry against the
    # shared leftover (greedy fit; a non-fitting best flows to pass 2).
    for section in SECTION_KEYS:
        reserve = _reservation_order(sections[section])
        if not reserve:
            continue
        score, cand = reserve[0]
        key = (str(cand["path"]), str(cand["id"]), cand.get("position", -1))
        if key in consumed:
            continue  # pre-seeded — the section reservation is already fulfilled
        snippet = _entry_snippet(cand, tokens)
        if len(snippet) <= remaining:
            remaining -= len(snippet)
            consumed.add(key)
            packed[section].append(_public_entry(cand, score, snippet))

    # (2) pass 2+: today's global relevance greedy over the leftover.
    for section in SECTION_KEYS:
        for score, cand in sections[section]:
            key = (str(cand["path"]), str(cand["id"]), cand.get("position", -1))
            if key in consumed:
                continue
            consumed.add(key)
            snippet = _entry_snippet(cand, tokens)
            if len(snippet) <= remaining:
                remaining -= len(snippet)
                packed[section].append(_public_entry(cand, score, snippet))
            else:
                dropped += 1

    for section in SECTION_KEYS:
        packed[section].sort(key=lambda e: (-e["score"], e["path"], e["id"]))
    return packed, dropped


def recall_workspace(
    root: Path,
    query: str,
    *,
    budget: int = DEFAULT_BUDGET,
    max_answer_chars: int | None = None,
    compact: bool = False,
    today: datetime.date | None = None,
) -> dict[str, Any]:
    """Deterministically recall prior art from an attic workspace root."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
        raise ValueError("budget must be a non-negative integer")
    if max_answer_chars is not None and (
        isinstance(max_answer_chars, bool)
        or not isinstance(max_answer_chars, int)
        or max_answer_chars < 0
    ):
        raise ValueError("max_answer_chars must be a non-negative integer or None")
    root_res = Path(root).resolve()
    if not root_res.is_dir():
        raise ValueError(f"root directory does not exist: {root_res}")
    # D2/R2 (adjudicated H5-B): the freshness reference date — explicit
    # ``today`` or the calendar day (the build_index _resolve_today precedent).
    today_res = resolve_today(today)

    tokens = _query_tokens(query)
    query_norm = query.casefold()
    skipped: list[str] = []

    # D1/R1 (adjudicated G3): the workspace synonym dictionary — absent page =
    # zero behavior change; unreadable page = graceful skip (honest note).
    dictionary_info: dict[str, Any] | None = None
    groups, page_state = _load_synonym_groups(root_res)
    if page_state == "unreadable":
        dictionary_info = {"page": SYNONYM_PAGE_RELPATH, "skipped": "unreadable"}
    elif page_state == "readable":
        applied = _apply_dictionary(tokens, groups)
        if applied:
            expanded: list[str] = []
            seen = set(tokens)
            for tok in tokens:
                for member in applied.get(tok, []):
                    if member not in seen:
                        seen.add(member)
                        expanded.append(member)
            tokens = tokens + expanded
        dictionary_info = {"page": SYNONYM_PAGE_RELPATH, "expansions": applied}

    candidates: list[dict[str, Any]] = []
    candidates.extend(_collect_tool_candidates(root_res, skipped))
    candidates.extend(_collect_knowledge_candidates(root_res, skipped))
    candidates.extend(_collect_workflow_candidates(root_res, skipped))
    experience = _collect_experience_candidates(root_res, skipped)
    candidates.extend(experience)
    # P4: explicit ID queries also resolve against the archive (index first,
    # bounded scan + repair on miss); plain text queries never read archives.
    live_pairs: set[tuple[str, int]] = set()
    live_triples: set[tuple[str, str, int]] = set()
    for cand in experience:
        id_pair = _ID_PAIR_RE.match(str(cand["id"]))
        if id_pair:
            _canonical, typ, serial = _id_pair_parts(id_pair)
            live_pairs.add((typ, serial))
            _code = (id_pair.group(1) or "").upper()
            if _code:
                live_triples.add((_code, typ, serial))
    # D1/R1 (adjudicated G2): archive-ID hits PRE-SEED the pack — exact, never
    # reservation-competed. The INFO-2 seam stays DEFERRED: the bounded-scan
    # path is untouched (no suffix-probe, no dual-key writes in R1).
    id_candidates = _collect_archived_id_candidates(
        root_res, query, live_pairs, live_triples, skipped
    )
    candidates.extend(id_candidates)
    # A24 #3: duplicate-full-ID detection per book list — the two lists never
    # overlap by construction (an unsuppressed query pair that ALSO resolved
    # live would mean the live collector missed a row its own pair sees).
    _mark_duplicate_id_conflicts(experience)
    _mark_duplicate_id_conflicts(id_candidates)
    preseed_keys = frozenset(
        (str(c["path"]), str(c["id"]), c.get("position", -1)) for c in id_candidates
    )

    # C2 F5-iii detection pass (R7: no new CLI family — the annotation rides
    # the existing recall report): contradictory claims on one subject are
    # REPORTED with both sources, never auto-resolved.
    _annotate_subject_claims(candidates)

    # D2/R2 (adjudicated H4-B/H5-B): the freshness attach — knowledge
    # source-recipes carry their frontmatter TTL verdict; experience entries
    # inherit their BOOK's page-level frontmatter verdict; tool real_state
    # already rides the collector. Attached BEFORE packing so the reservation
    # ranking and the renders see the same surface.
    book_freshness = _book_freshness_map(root_res, today_res)
    for cand in candidates:
        if str(cand.get("kind", "")) == "source-recipe":
            cand["freshness"] = freshness_verdict(
                cand.get("last_verified"), cand.get("ttl_days"), today_res
            )
        elif "freshness" not in cand:
            page_verdict = book_freshness.get(str(cand.get("path", "")))
            if page_verdict is not None:
                cand["freshness"] = page_verdict

    sections, dropped = _rank_and_pack(candidates, tokens, budget, query_norm, preseed_keys)

    # D1/R1 (adjudicated G3): re-query-on-empty — ZERO matches (nothing
    # scored AND nothing budget-dropped) retries once with the deterministic
    # bounded prefix variants, logged honestly. Empty-ONLY trigger: non-empty
    # results never re-query; empty INPUT stays fail-closed above.
    requery_info: dict[str, Any] | None = None
    if tokens and dropped == 0 and sum(len(v) for v in sections.values()) == 0:
        variant_tokens = _prefix_variant_tokens(tokens)
        if variant_tokens != tokens:
            sections, dropped = _rank_and_pack(
                candidates, variant_tokens, budget, query_norm, preseed_keys
            )
            requery_info = {
                "variant_tokens": variant_tokens,
                "matches_after": sum(len(v) for v in sections.values()),
            }

    payload: dict[str, Any] = {
        "status": "OK",
        "query": query,
        "budget": budget,
        "root": root_res.as_posix(),
        "sections": sections,
        "dropped_by_budget": dropped,
        "skipped_files": sorted(set(skipped)),
        "as_of": today_res.isoformat(),
    }
    if dictionary_info is not None:
        payload["dictionary"] = dictionary_info
    if requery_info is not None:
        payload["requery"] = requery_info

    # D1/R1 (adjudicated G4): the real-size knob — entries are DROPPED (worst
    # relevance first, counted), never silently cut; the structural render
    # floor (status line + section headers) is never trimmed.
    # v1.4 Bug 3 (h-453151f67faf): the loop measures the SAME render the CLI
    # emits — with ``compact`` set, the compact render (it ADDS provenance
    # lines and DROPS the status line/(none) padding: NOT uniformly smaller
    # than the default render).
    answer_dropped = 0
    if max_answer_chars is not None:
        while len(render_recall_text(payload, compact=compact)) > max_answer_chars:
            worst = _worst_entry(payload)
            if worst is None:
                break
            del payload["sections"][worst[0]][worst[1]]
            answer_dropped += 1
    payload["answer_dropped"] = answer_dropped

    # Measurement (adjudicated G4, UNGATED per Q3): final text+JSON sizes with
    # entry paths/titles. The sizes are computed on the payload WITHOUT the
    # measure field itself (self-exclusion, disclosed); entries are listed in
    # display order. v1.4 Bug 3: ``text_chars`` measures the render that is
    # ACTUALLY EMITTED (compact-aware) and ``over_limit`` is the honest flag
    # for a structural floor above the cap — never a silent excess.
    core = {k: v for k, v in payload.items() if k != "measure"}
    rendered = render_recall_text(core, compact=compact)
    payload["measure"] = {
        "text_chars": len(rendered),
        "json_chars": len(json.dumps(core, ensure_ascii=False, indent=2)),
        "over_limit": bool(
            max_answer_chars is not None and len(rendered) > max_answer_chars
        ),
        "entries": [
            {"id": e["id"], "path": e["path"], "title": e["title"]}
            for entries in core["sections"].values()
            for e in entries
        ],
    }
    return payload


# D2/R2 (adjudicated H5-B): render-side decoration tokens — the annotation
# rides OUTSIDE the snippet value (the C2 outcome isolation: snippet bytes
# stay untouched).
_REAL_STATE_TOKEN = {
    "missing": "[MISSING]",
    "empty": "[EMPTY]",
    "unreadable-corrupt": "[CORRUPT]",
    "present-changed": "[CHANGED]",
}


def _entry_decoration(entry: dict[str, Any]) -> str:
    """Deterministic entry-line decoration: real-state token + [STALE]."""
    tokens: list[str] = []
    token = _REAL_STATE_TOKEN.get(str(entry.get("real_state", "")))
    if token:
        tokens.append(token)
    freshness = entry.get("freshness")
    if isinstance(freshness, dict) and freshness.get("stale"):
        tokens.append("[STALE]")
    return (" " + " ".join(tokens)) if tokens else ""


def render_recall_text(payload: dict[str, Any], *, compact: bool = False) -> str:
    """Render a recall payload as deterministic plain text.

    The default render is the pinned surface (byte-identical with and without
    the R1 knobs). The opt-in compact render (adjudicated G4/G5) keeps
    id+path+snippet per entry on ONE line, drops the preamble/(none)/empty
    sections, and adds the provenance line when present."""
    sections = payload.get("sections", {})  # type: ignore[union-attr]
    if compact:
        compact_lines: list[str] = []
        for section in SECTION_KEYS:
            entries = sections.get(section, [])  # type: ignore[union-attr]
            if not entries:
                continue
            compact_lines.append(f"== {section} ==")
            for entry in entries:
                compact_lines.append(
                    f"- [{entry['id']}] {entry['path']}"
                    f"{_entry_decoration(entry)} — {entry['snippet']}"
                )
                prov = entry.get("provenance") or {}
                if prov:
                    rendered_prov = "; ".join(f"{k}={v}" for k, v in prov.items())
                    compact_lines.append(f"  prov: {rendered_prov}")
        return "\n".join(compact_lines) + ("\n" if compact_lines else "")
    query = " ".join(str(payload.get("query", "")).split())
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
                f"({status}, score={entry['score']})"
                f"{_entry_decoration(entry)} {entry['snippet']}"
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
    parser.add_argument(
        "--max-answer-chars",
        type=int,
        default=None,
        help="Real-size limit on the rendered answer (adjudicated G4): entries are "
        "DROPPED — worst relevance first, counted in answer_dropped — until the text "
        "fits; snippets are never silently cut and the structural render floor is "
        "never trimmed. Negative is rejected with rc 2. Default: off",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Render one-line entries with minimal structural headers (id+path+"
        "snippet retained; provenance lines added); text mode only. Default: off",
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
        payload = recall_workspace(
            root, args.query, budget=args.budget, max_answer_chars=args.max_answer_chars,
            compact=args.compact,
        )
    except ValueError as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)
    except (OSError, UnicodeDecodeError) as exc:
        return _emit_error(f"recall failed: {exc}", as_json=args.json, rc=2)

    if args.json:
        print(json.dumps({**payload, "rc": 0}, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render_recall_text(payload, compact=args.compact))
    return 0


if __name__ == "__main__":
    sys.exit(main())