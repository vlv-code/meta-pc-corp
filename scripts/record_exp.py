#!/usr/bin/env python3
"""Atomic, privacy-gated experience recorder for meta-pc-corp."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        attic_lock,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        attic_lock,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index

KIND_TO_FILE: dict[str, str] = {
    "solution": "experience/solutions.md",
    "failure": "experience/failures.md",
    "observation": "experience/observations.md",
}

# B1/M1 (adjudicated P1, packet h-c39697782b00): permanent per-book serials,
# 4-digit zero-padded, issued at creation under the record path's existing
# @workspace_lock. The H2 slot (MATERIALIZED by C2/H2 — adjudicated
# h-6fab0e423f69 + Reading C ratification h-dda7583e5e06): the bare serial is
# exactly the serial segment of the instance composite — the instance prefix
# PREPENDS in C2 without renumbering.
KIND_TO_PREFIX: dict[str, str] = {
    "solution": "SOL",
    "failure": "FAIL",
    "observation": "OBS",
}

# C2/H2 ID forms: bare B1 serials (``SOL-0042``) and composites
# (``A4F0-SOL-0042``) share ONE numeric serial space — the scanners accept
# both; the canonical form carries the instance code when present.
_ID_LINE_RE = re.compile(
    r"^\|\s*(?:([0-9A-Fa-f]{4})-)?(SOL|FAIL|OBS)-(\d+)\s*\|", re.IGNORECASE
)
_ID_PAIR_RE = re.compile(
    r"^(?:([0-9A-Fa-f]{4})-)?(SOL|FAIL|OBS)-(\d+)$", re.IGNORECASE
)
_REF_TOKEN_RE = re.compile(r"\b(SOL|FAIL|OBS)-(\d+)\b", re.IGNORECASE)

# Adjudicated P4: the derivable serial->file index is a DISPOSABLE cache under
# .attic/runtime/ (gitignored Green transient); the books remain the single
# source of truth and drift is impossible by construction (miss -> bounded
# scan -> repair).
INDEX_RELPATH = f"{ATTIC_DIR}/runtime/experience_ids.json"
INDEX_SCHEMA = 1

# C2/H2 F2 (adjudicated): the canonical header carries the three trailing
# authorship columns (created_by / subject / derived_from). The B1 bare-row
# shape stays byte-stable underneath — rows keep their arity until stamped
# (no retroactive authorship; the ratified Reading C clause).
_CANONICAL_HEADERS: dict[str, str] = {
    "solution": (
        "# Verified Solutions\n\n"
        "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
        "| ID | Date | Category | Target | Problem | Verified Solution "
        "| Created By | Subject | Derived From |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    ),
    "failure": (
        "# Failed Approaches & Lessons\n\n"
        "Record dead ends and rejected fixes via `.attic/scripts/record_exp.py --kind failure` "
        "so they are not repeated.\n\n"
        "| ID | Date | Category | Target | Attempted Approach | Why It Failed / Lesson "
        "| Created By | Subject | Derived From |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    ),
    "observation": (
        "# Observations & Quirks\n\n"
        "Record runtime quirks, undocumented behaviors, and workarounds via "
        "`.attic/scripts/record_exp.py --kind observation`.\n\n"
        "| ID | Date | Category | Path / Component | Issue / Quirk | Workaround / Solution "
        "| Created By | Subject | Derived From |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    ),
}

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NEWLINES_RE = re.compile(r"[\r\n]+")
_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")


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


# ---------------------------------------------------------------------------
# Table / ID helpers (B1/M1). The splitter and separator checks mirror the
# compact_memory.py pattern (escape-aware pipe split); kept local so the
# record path stays self-contained.
# ---------------------------------------------------------------------------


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


def _normalize_lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parse_experience_table(text: str) -> tuple[list[str], list[str], list[str]]:
    """Split markdown text into (header_lines, data_rows, trailing_lines)."""
    lines = _normalize_lines(text).split("\n")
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


def _book_has_id_column(text: str) -> bool:
    """True when the book's header row carries the leading ID column (P2)."""
    lines = _normalize_lines(text).split("\n")
    for idx in range(len(lines) - 1):
        if lines[idx].strip().startswith("|") and _is_separator_line(lines[idx + 1]):
            cells = _split_row_cells(lines[idx])
            return bool(cells) and cells[0].upper() == "ID"
    return False


def _canonical_id(code: str | None, typ: str, serial: int) -> str:
    """C2 canonical form: the composite ID when an instance code is present
    (``A4F0-SOL-0042``), the B1 bare form otherwise (``SOL-0042``)."""
    typ = typ.upper()
    if code:
        return f"{code.upper()}-{typ}-{serial:04d}"
    return f"{typ}-{serial:04d}"


def _scan_id_cells(text: str) -> list[tuple[str, int]]:
    """Return [(canonical ID, serial)] for every ID-column row, in file order.
    C2: composites and bare rows share the scan — the canonical form carries
    the instance code when the row has one."""
    found: list[tuple[str, int]] = []
    for line in _normalize_lines(text).split("\n"):
        m = _ID_LINE_RE.match(line)
        if m:
            serial = int(m.group(3))
            found.append((_canonical_id(m.group(1), m.group(2), serial), serial))
    return found


def _book_files(root_res: Path, relpath: str) -> tuple[Path | None, list[Path]]:
    """(live book path or None, archive files in stamp order — oldest first)."""
    stem = Path(relpath).stem
    live = root_res / relpath
    archive_dir = root_res / "archive" / "experience"
    archives = (
        sorted(archive_dir.glob(f"{stem}_*.md")) if archive_dir.is_dir() else []
    )
    return (live if live.is_file() else None), archives


def _max_serial(root_res: Path, relpath: str, live_text: str | None) -> int:
    """Derive (never persist) the serial space: max over live book + ALL
    archive files (adjudicated P1). Self-healing and re-import-convergent."""
    max_serial = 0
    if live_text:
        for _, serial in _scan_id_cells(live_text):
            max_serial = max(max_serial, serial)
    _live, archives = _book_files(root_res, relpath)
    for path in archives:
        try:
            text = _normalize_lines(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        for _, serial in _scan_id_cells(text):
            max_serial = max(max_serial, serial)
    return max_serial


# ---------------------------------------------------------------------------
# C2/H2 identity surface (adjudicated F1/F1-derivation/F3; packets
# h-6fab0e423f69 + Reading C ratification h-dda7583e5e06).
#
# The local identity page is a per-workspace personalization artifact
# (gitignored — the page NEVER leaves the instance; F3 exclusion chain:
# registry != identity != permissions). The instance code is a deterministic
# bounded derivation (truncated sha256 hex, A7F3-class token) — NO identity
# literal is ever embedded in a code, and refusals never echo the literal.
#
# Reading C (ratified): the CODE path is fail-closed under IDENTITY_UNRESOLVED
# (no code issued, no stamp written); row issuance itself keeps the B1
# contract EXACTLY — bare rows proceed with the honest ``identity_unresolved``
# advisory, never a silent guess.
# ---------------------------------------------------------------------------

IDENTITY_PAGE_RELPATH = "personalization/identity.md"

_C2_LEGACY_HEADER_CELLS = 6
_C2_HEADER_CELLS = 9
_C2_TRAILING_HEADER = " Created By | Subject | Derived From |"
_C2_TRAILING_SEP = " --- | --- | --- |"

# A24 auditor finding #2 (v1.4 HANDOFF.ru.md §2): the identity page is parsed
# LINE-BY-LINE — the three field patterns match a SINGLE line (no MULTILINE):
# the old whitespace classes could swallow the newline, so the NEXT line's
# text became the field value — an empty scaffold page issued a structural
# pseudo-code (identical across independent books) instead of staying
# honestly UNRESOLVED.
_INSTALL_ID_RE = re.compile(r"^-\s*installation_identity:\s*(.*?)\s*$")
_INSTANCE_CODE_RE = re.compile(r"^-\s*instance_code:\s*(\S+)\s*$")
_IDENTITY_STATUS_RE = re.compile(r"^-\s*status:\s*(\S+)\s*$")
_INSTANCE_CODE_SHAPE_RE = re.compile(r"^[0-9A-F]{4}$")


class IdentityUnresolved(Exception):
    """The CODE path refuses: no configured, derivation-verified local
    identity (or a CORRUPT identity page — fail-closed, never guessing).
    Row issuance itself is NOT gated (Reading C, ratified h-dda7583e5e06)."""


def derive_instance_code(identity_literal: str) -> str:
    """F1 derivation (result-packet §4 disclosure): sha256 over the UTF-8
    identity literal, first 4 hex characters, uppercased — an A7F3-class
    bounded token, stable across runs, with NO identity literal embedded."""
    return hashlib.sha256(identity_literal.encode("utf-8")).hexdigest()[:4].upper()


def build_identity_scaffold() -> str:
    """Create-if-missing scaffold for the identity page (F6 extension 4 —
    deployed through the pref_ledger gate, NEVER overwrites). The identity
    fields ship EMPTY: an unfilled page is honest UNRESOLVED (bare issuance +
    advisory), never a guess."""
    return (
        "---\n"
        "kind: personalization\n"
        f"last_verified: {today_iso()}\n"
        "---\n"
        "# Instance Identity — LOCAL ONLY (never leaves this workspace)\n"
        "\n"
        "<!-- registry != identity != permissions. The code->identity mapping\n"
        "below NEVER leaves this instance (personalization/ is gitignored).\n"
        "Fill in installation_identity; instance_code is verified against the\n"
        "deterministic derivation (truncated sha256 hex) when present. -->\n"
        "\n"
        "- installation_identity:\n"
        "- instance_code:\n"
        "- status: active\n"
    )


def _identity_page_fields(text: str) -> dict[str, list[str]]:
    """A24 #2: line-by-line field extraction for the identity page — every
    occurrence of each field is KEPT (an ordered list), so duplicate field
    lines stay visible instead of a silent first-match guess. The field
    patterns are single-line (no newline-swallow), so the next line's text
    can never become a value."""
    fields: dict[str, list[str]] = {
        "installation_identity": [],
        "instance_code": [],
        "status": [],
    }
    for line in text.splitlines():
        for name, pattern in (
            ("installation_identity", _INSTALL_ID_RE),
            ("instance_code", _INSTANCE_CODE_RE),
            ("status", _IDENTITY_STATUS_RE),
        ):
            matched = pattern.match(line)
            if matched is not None:
                fields[name].append(matched.group(1))
    return fields


def resolve_identity(root_res: Path) -> tuple[str | None, str | None]:
    """Read + verify the local identity page. Returns ``(code, reason)``:
    ``code`` is the 4-char instance token when a configured, ACTIVE,
    derivation-verified identity exists (``reason`` then None); ``(None,
    reason)`` is the honest UNRESOLVED class (absent / unfilled / ambiguous
    / decommissioned — R9 status marking, no revocation invented).

    Raises ``IdentityUnresolved`` for CORRUPT states (unreadable page;
    ``instance_code`` present but not matching the derivation) — fail-closed,
    never guessing over a tampered page. Refusal messages never echo the
    identity literal."""
    path = Path(root_res) / IDENTITY_PAGE_RELPATH
    if not path.exists():
        return None, "no local identity page configured"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise IdentityUnresolved(f"identity page unreadable: {exc}") from exc
    fields = _identity_page_fields(text)
    for name, values in fields.items():
        if len(values) > 1:
            # A24 #2: duplicate field lines are AMBIGUOUS — fail-closed
            # UNRESOLVED, never a silent first-match guess.
            return None, (
                f"identity page ambiguous: duplicate {name} line — code path "
                "refused (fail-closed)"
            )
    identity_values = fields["installation_identity"]
    literal = identity_values[0].strip() if identity_values else ""
    if not literal:
        return None, "identity not configured (installation_identity empty)"
    expected = derive_instance_code(literal)
    if fields["instance_code"]:
        recorded = fields["instance_code"][0].strip()
        if (
            not _INSTANCE_CODE_SHAPE_RE.match(recorded)
            or recorded.upper() != expected
        ):
            raise IdentityUnresolved(
                "identity page corrupted: instance_code does not match the "
                "deterministic derivation — code path refused (fail-closed)"
            )
    status_values = fields["status"]
    status = status_values[0].strip().lower() if status_values else "active"
    if status != "active":
        # R9: decommission = status marking on the identity page — the CODE
        # path refuses while bare B1 issuance continues with the advisory.
        return None, f"identity status is {status!r} (not active) — code path refused"
    return expected, None


def _upgrade_c2_header_lines(header_lines: list[str]) -> tuple[list[str], bool]:
    """C2 F2 header-upgrade (migrate-ids precedent, R3): a 6-cell ID-column
    header gains the three trailing authorship columns. Headers at any other
    arity pass through unchanged (the malformed-header discipline holds —
    stamped issuance refuses over them)."""
    if len(header_lines) < 2:
        return header_lines, False
    hdr = header_lines[-2].strip()
    sep = header_lines[-1].strip()
    if not hdr.startswith("|") or not sep.startswith("|"):
        return header_lines, False
    hdr_cells = _split_row_cells(hdr)
    if len(hdr_cells) != _C2_LEGACY_HEADER_CELLS or hdr_cells[0].upper() != "ID":
        return header_lines, False
    out = list(header_lines)
    out[-2] = hdr + _C2_TRAILING_HEADER
    out[-1] = sep + _C2_TRAILING_SEP
    return out, True


def _rebuild_text(header_lines: list[str], data_rows: list[str], trailing: list[str]) -> str:
    new_lines = list(header_lines) + list(data_rows)
    if trailing:
        new_lines.extend(["", *trailing])
    return "\n".join(new_lines).rstrip("\n") + "\n"


def _upgrade_archives_to_c2(root_res: Path, relpath: str) -> None:
    """R3: the header-upgrade reaches the archives. Idempotent (9-cell headers
    pass through); static header cells only — row content is never touched
    (P5 byte-verbatim)."""
    _live, archives = _book_files(root_res, relpath)
    for path in archives:
        try:
            text = _normalize_lines(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        header_lines, data_rows, trailing = _parse_experience_table(text)
        new_header, upgraded = _upgrade_c2_header_lines(header_lines)
        if upgraded:
            atomic_write_text(path, _rebuild_text(new_header, data_rows, trailing))


def _stamped_live_text(existing: str, kind: str, row_str: str) -> str:
    """The stamped-issuance live-book text: header upgraded to the C2 arity
    when needed, the stamped row appended at the end (the B1 append
    position), all ID rows byte-verbatim (P5)."""
    if not existing.strip():
        return f"{_CANONICAL_HEADERS[kind]}{row_str}\n"
    header_lines, data_rows, trailing = _parse_experience_table(existing)
    new_header, _upgraded = _upgrade_c2_header_lines(header_lines)
    return _rebuild_text(new_header, data_rows, trailing) + row_str + "\n"


def _composite_present(
    root_res: Path, relpath: str, live_text: str | None, composite: str
) -> bool:
    """Collision check at issuance (F1-derivation ruling): a bounded scan
    reusing the P4 pattern — the composite is searched in the live book and
    ALL archive files of the stem. Present = tampering/foreign-book signal:
    issuance refuses fail-closed (never overwrite, never renumber)."""
    if live_text:
        for canonical, _serial in _scan_id_cells(live_text):
            if canonical == composite:
                return True
    _live, archives = _book_files(root_res, relpath)
    for path in archives:
        try:
            text = _normalize_lines(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        for canonical, _serial in _scan_id_cells(text):
            if canonical == composite:
                return True
    return False


# ---------------------------------------------------------------------------
# Runtime lookup index (adjudicated P4): derivable serial->file map under
# .attic/runtime/ — a disposable cache; recall falls back to a bounded scan
# and repairs it on miss. Best-effort everywhere: cache problems never fail
# a record, migration, or recall.
# ---------------------------------------------------------------------------


def _index_path(root_res: Path) -> Path:
    return root_res / INDEX_RELPATH


#: v1.4 A12 §1 (C5 — audit finding; operator scope «C3(a) + C5 + C2 +
#: doc-fix», release h-83a61288a7ba): the book-path allowlist a poisoned
#: Green-Zone index entry must satisfy. Live books verbatim; archives via the
#: ``_<month-stamp>.md`` pattern (flat — subdirectories are NOT allowlisted).
_INDEX_BOOK_ALLOWLIST = frozenset({
    "experience/solutions.md",
    "experience/failures.md",
    "experience/observations.md",
})
_INDEX_ARCHIVE_BOOK_RE = re.compile(
    r"^archive/experience/(solutions|failures|observations)_[^/]+\.md$"
)


def _load_index(root_res: Path) -> dict[str, str]:
    """Load the id→book index, VALIDATING every entry (v1.4 A12 C5).

    The index file is Green-Zone writable, so every value is untrusted:
    non-string values, traversal/absolute-outside paths, and any rel outside
    the experience-book allowlist are DROPPED (the index is a disposable
    cache — the bounded-scan fallback stays for the surviving entries and
    the repair path rewrites clean entries; silent drop is disclosed). Each
    survivor is normalized through ``normalize_relpath`` (backslashes →
    POSIX; absolute-inside-root collapses to its relative form; POSIX fails
    non-canonical case closed, while Windows canonicalizes existing paths to
    the on-disk spelling — a filesystem reflection, not a bypass).
    """
    path = _index_path(root_res)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return {}
    validated: dict[str, str] = {}
    for key, value in entries.items():
        if not isinstance(value, str):
            continue
        try:
            rel = normalize_relpath(value, root_res)
        except (ValueError, OSError):
            continue
        if rel in _INDEX_BOOK_ALLOWLIST or _INDEX_ARCHIVE_BOOK_RE.match(rel):
            validated[key] = rel
    return validated


def _save_index(root_res: Path, entries: dict[str, str]) -> None:
    payload = {
        "schema": INDEX_SCHEMA,
        "generated_utc": utc_now_iso(),
        "entries": entries,
    }
    atomic_write_text(
        _index_path(root_res),
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
    )


def _index_update(root_res: Path, updates: dict[str, str]) -> None:
    if not updates or not (root_res / ATTIC_DIR).is_dir():
        return
    try:
        entries = _load_index(root_res)
        entries.update(updates)
        _save_index(root_res, entries)
    except (OSError, ValueError):
        pass  # disposable cache — never fail the mutation it describes


def _rebuild_index(root_res: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for relpath in KIND_TO_FILE.values():
        live, archives = _book_files(root_res, relpath)
        for path in ([live] if live is not None else []) + archives:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            rel = path.relative_to(root_res).as_posix()
            for id_upper, _serial in _scan_id_cells(text):
                entries[id_upper] = rel
    return entries


def _index_rebuild(root_res: Path) -> None:
    if not (root_res / ATTIC_DIR).is_dir():
        return
    try:
        _save_index(root_res, _rebuild_index(root_res))
    except (OSError, ValueError):
        pass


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
    role: str | None = None,
    subject: str | None = None,
    derived_from: str | None = None,
    confirm: bool = False,
) -> dict[str, object]:
    """Validate, privacy-check, and atomically append a row to an experience table.

    B1/M1 (adjudicated P1/P2): on books carrying the leading ID column (new
    canonical books and migrated books), a permanent 4-digit serial is issued
    here — derived as max(book + ALL archive files) + 1 INSIDE this function's
    existing @workspace_lock (never persisted separately, so it is
    self-healing and re-import-convergent). Legacy 5-column books keep the
    5-cell append shape and receive a ``migrate_recommended`` advisory; the
    schema upgrade happens ONLY via the explicit ``migrate-ids`` operation.

    C2/H2 (adjudicated F1/F2 + ratified Reading C, h-dda7583e5e06): with a
    configured, derivation-verified local identity, the issued row is the
    9-cell stamped shape — the composite ID (instance code PREPENDED to the
    B1 serial, never renumbered) plus trailing ``created_by``/``subject``/
    ``derived_from`` columns, with the header upgraded live + archives (R3).
    Without identity the B1 contract holds EXACTLY: bare 6-cell rows under
    the explicit ``identity_unresolved`` advisory (honest visibility, never
    a silent guess). Code-path inputs (role/subject/derived_from) and a
    CORRUPT identity page refuse IDENTITY_UNRESOLVED, fail-closed.
    """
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

    root_res = Path(root).resolve()
    # s4 (library enforcement, Assignment 4): Write-Policy gate INSIDE the library
    # mutator (fail-closed); general scope; the CLI keeps gate-before-lock and
    # passes confirm through.
    # A45-W3 (report §5 item 7): experience ADDITION is auto-eligible under
    # automatic mode (validated addition only — migration/rotation stay
    # flag-only). The mode is resolved here and RE-CHECKED inside the gate;
    # with confirm=True the flag takes precedence; legacy/manual calls are
    # byte-identical (_auto stays False).
    _auto = False
    if not confirm:
        from scripts._workpolicy import (
            WORK_POLICY_RELPATH,
            parse_work_policy,
            resolve_maintenance_mode,
        )

        _auto = (
            resolve_maintenance_mode(parse_work_policy(root_res / WORK_POLICY_RELPATH))
            == "automatic"
        )
    auth = authorize_write(root_res, confirm=confirm, scope="general", maintenance_auto=_auto)
    if not auth["allowed"]:
        return dict(auth["refusal"])
    relpath = KIND_TO_FILE[kind]
    target_path = root_res / relpath

    # C2/H2 Reading C (ratified h-dda7583e5e06): the CODE path is
    # identity-gated fail-closed; row issuance itself keeps the B1 contract.
    identity_code, identity_reason = resolve_identity(root_res)
    code_inputs = role is not None or subject is not None or derived_from is not None
    if identity_code is None and code_inputs:
        raise IdentityUnresolved(
            "code-path inputs (role/subject/derived_from) require a configured, "
            f"derivation-verified local identity — {identity_reason}"
        )

    existing = ""
    if target_path.is_file():
        existing = _normalize_lines(target_path.read_text(encoding="utf-8"))

    # New/empty files get the canonical header; existing books keep
    # their arity (legacy books stay valid until `migrate-ids` runs).
    use_id_column = (not existing.strip()) or _book_has_id_column(existing)

    category_cell = f"[{cat_clean}][pin]" if pin else f"[{cat_clean}]"
    entry_id: str | None = None
    migrate_recommended = False
    created_by: str | None = None
    subject_cell: str | None = None
    derived_cell: str | None = None
    stamped = use_id_column and identity_code is not None
    if stamped:
        # Stamped issuance requires a well-formed 6- or 9-column ID header —
        # a malformed arity refuses fail-closed (never guess the schema).
        if existing.strip():
            hdr_lines, _rows, _trail = _parse_experience_table(existing)
            if len(hdr_lines) >= 2:
                hdr_cells = _split_row_cells(hdr_lines[-2])
                if len(hdr_cells) not in (_C2_LEGACY_HEADER_CELLS, _C2_HEADER_CELLS):
                    raise ValueError(
                        f"malformed book header arity ({len(hdr_cells)} cells) — "
                        "stamped issuance requires the 6- or 9-column ID header "
                        "(repair the header first; fail-closed)"
                    )
        role_clean = _clean_cell(role) if role is not None else "agent"
        if not role_clean:
            raise ValueError("role must remain non-empty after whitespace normalization")
        created_by = f"{identity_code}:{role_clean}"
        subject_cell = _clean_cell(subject) if subject is not None else ""
        derived_cell = _clean_cell(derived_from) if derived_from is not None else ""
        next_serial = _max_serial(root_res, relpath, existing or None) + 1
        entry_id = _canonical_id(identity_code, KIND_TO_PREFIX[kind], next_serial)
        # Collision check at issuance (F1-derivation ruling): bounded scan
        # (P4 pattern) over the live book + ALL archives — an already-present
        # composite is a tampering/foreign-book signal: refuse fail-closed.
        if _composite_present(root_res, relpath, existing or None, entry_id):
            raise ValueError(
                f"composite ID collision: {entry_id} already present in the book "
                "(tampering/foreign-book alarm) — refusing issuance (fail-closed)"
            )
        row_str = (
            f"| {entry_id} | {eff_date} | {category_cell} | {tgt_clean} "
            f"| {sum_clean} | {out_clean} | {created_by} | {subject_cell} "
            f"| {derived_cell} |"
        )
    elif use_id_column:
        # B1 bare issuance — the contract is UNCHANGED (Reading C): bare
        # serial, 6-cell row, self-healing serial space.
        next_serial = _max_serial(root_res, relpath, existing or None) + 1
        entry_id = f"{KIND_TO_PREFIX[kind]}-{next_serial:04d}"
        row_str = (
            f"| {entry_id} | {eff_date} | {category_cell} | {tgt_clean} "
            f"| {sum_clean} | {out_clean} |"
        )
    else:
        migrate_recommended = True
        if code_inputs:
            raise ValueError(
                "stamped authorship fields require an ID-column book — run "
                "record_exp.py migrate-ids first (the legacy 5-cell append "
                "cannot carry created_by/subject/derived_from)"
            )
        row_str = f"| {eff_date} | {category_cell} | {tgt_clean} | {sum_clean} | {out_clean} |"
    _, findings = sanitize_or_refuse(row_str, profile="corp-attic")

    if stamped:
        # R3: the header-upgrade reaches live + archives. Archive headers are
        # upgraded BEFORE the live write, so a failure leaves no partial state;
        # ID rows stay byte-verbatim through the rebuild (P5).
        _upgrade_archives_to_c2(root_res, relpath)
        new_text = _stamped_live_text(existing, kind, row_str)
    elif existing:
        base = existing.rstrip("\n")
        new_text = f"{base}\n{row_str}\n" if base.strip() else f"{_CANONICAL_HEADERS[kind]}{row_str}\n"
    else:
        new_text = f"{_CANONICAL_HEADERS[kind]}{row_str}\n"

    atomic_write_text(target_path, new_text)

    if entry_id is not None:
        _index_update(root_res, {entry_id: relpath})

    if refresh_index and (root_res / ATTIC_DIR).is_dir():
        build_index(root_res, write=True)

    result: dict[str, object] = {
        "status": "OK",
        "file": relpath,
        "id": entry_id,
        "migrate_recommended": migrate_recommended,
        "row": row_str,
        "review_findings": _serialize_findings(findings),
        # C2/H2 (Reading C): honest advisory visibility — never a silent guess.
        "identity_unresolved": identity_code is None,
    }
    if identity_code is not None:
        result["created_by"] = created_by
        result["subject"] = subject_cell or None
        result["derived_from"] = derived_cell or None
    result.update(write_log_fragment(auth))
    return result


def _iter_reference_files(root_res: Path, own_rel: str):
    """Yield (relpath, text) for REPORT-ONLY cross-document accounting:
    knowledge/**, workflows/**, tools/**, and the OTHER books' live files.
    Archive directories and the migrated book's own files are excluded."""
    for base in ("knowledge", "workflows", "tools"):
        directory = root_res / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.md")):
            rel = path.relative_to(root_res).as_posix()
            if rel == own_rel:
                continue
            try:
                yield rel, _normalize_lines(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
    for relpath in KIND_TO_FILE.values():
        if relpath == own_rel:
            continue
        path = root_res / relpath
        if not path.is_file():
            continue
        try:
            yield relpath, _normalize_lines(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue


def _account_cross_references(
    root_res: Path,
    own_rel: str,
    prefix: str,
    serial_map: dict[int, str],
    archive_row_counts: list[int],
    total_rows: int,
) -> list[dict[str, object]]:
    """REPORT-ONLY legacy reference accounting (adjudicated P3(3)/(4)).

    Every ID-like token in other documents resolves by INTEGER VALUE
    (``SOL-4`` ≡ ``SOL-0004`` — no alias file). A reference predating a
    rotation is retroactively ambiguous: the possible position shifts are the
    cumulative archive row counts, so the report lists VARIANTS — never a
    silent remap (document rewriting is a separate operator decision).
    """
    shifts = [0]
    running = 0
    for count in archive_row_counts:
        running += count
        shifts.append(running)
    hits: list[dict[str, object]] = []
    seen: set[tuple[str, int, str]] = set()
    for rel, text in _iter_reference_files(root_res, own_rel):
        for lineno, line in enumerate(text.split("\n"), 1):
            for m in _REF_TOKEN_RE.finditer(line):
                if m.group(1).upper() != prefix:
                    continue
                token = m.group(0).upper()
                key = (rel, lineno, token)
                if key in seen:
                    continue
                seen.add(key)
                integer = int(m.group(2))
                candidates: set[str] = set()
                for shift in shifts:
                    serial = integer + shift
                    if 1 <= serial <= total_rows and serial in serial_map:
                        candidates.add(serial_map[serial])
                ordered = sorted(candidates)
                hit: dict[str, object] = {
                    "file": rel,
                    "line": lineno,
                    "token": token,
                    "integer": integer,
                }
                if not ordered:
                    hit["status"] = "unresolved"
                elif len(ordered) == 1:
                    hit["status"] = "resolved"
                    hit["resolved_id"] = ordered[0]
                else:
                    hit["status"] = "ambiguous"
                    hit["variants"] = ordered
                hits.append(hit)
    return hits


def migrate_ids(root: Path, *, dry_run: bool = True, confirm: bool = False) -> dict[str, object]:
    """Backfill permanent stable IDs into legacy experience books (P3).

    Per book: deterministic traversal — archive files first in stamp order
    (oldest month first), then live rows in file-position order; ID-less rows
    receive the next 4-digit serials (continuing past any existing ID space).
    ID-bearing rows pass through BYTE-VERBATIM (write-once invariant P5), so
    the operation is idempotent — a re-run after a failure IS the recovery
    path. Per-book atomic validate-then-write (a privacy refusal on one book
    performs ZERO writes for that book and never blocks the others). Legacy
    references are accounted REPORT-ONLY with ambiguity variants. Under
    ``Write Policy: deny`` the MUTATING (``dry_run=False`` / CLI ``--apply``)
    path is gated INSIDE the library (s4 enforcement, fail-closed); the dry-run
    is a read-only surface that stays open under deny.
    """
    root_res = Path(root).resolve()
    if not root_res.is_dir():
        raise ValueError(f"root directory does not exist: {root_res}")
    # s4 (library enforcement, Assignment 4): the MUTATING path (dry_run=False)
    # is gated INSIDE the library (fail-closed); the dry-run is read-only and
    # stays open under deny. The CLI passes confirm through.
    _auth = None
    if not dry_run:
        _auth = authorize_write(root_res, confirm=confirm, scope="general")
        if not _auth["allowed"]:
            return dict(_auth["refusal"])

    books: dict[str, dict[str, object]] = {}
    planned_writes: list[tuple[Path, str]] = []
    cross_references: list[dict[str, object]] = []
    any_planned = False
    any_written = False
    refused_privacy = False
    refused_read = False

    for kind, relpath in KIND_TO_FILE.items():
        prefix = KIND_TO_PREFIX[kind]
        live, archives = _book_files(root_res, relpath)
        if live is None and not archives:
            continue
        traversal = list(archives)
        if live is not None:
            traversal.append(live)

        texts: list[str] = []
        read_error: str | None = None
        for path in traversal:
            try:
                texts.append(_normalize_lines(path.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError) as exc:
                read_error = str(exc)
                break
        if read_error is not None:
            books[relpath] = {
                "status": "REFUSED_READ",
                "rows_assigned": 0,
                "serial_range": None,
                "duplicates": [],
                "contradictions": [],
                "refusal_findings": [],
                "error": read_error,
            }
            refused_read = True
            continue

        # Existing ID inventory: duplicate detection (post-merge equal serials
        # across instances — DETECTION ONLY, never auto-remap: the H2
        # boundary) + the derived serial space. C2 F5(i): the detector keys on
        # the FULL canonical ID — equal serials under different instance codes
        # are normal honest exchange (no alarm); an equal FULL composite is
        # impossible from honest issuance, so it fires as the tampering /
        # foreign-book regression alarm.
        id_locations: dict[str, list[str]] = {}
        max_serial = 0
        for path, text in zip(traversal, texts):
            rel = path.relative_to(root_res).as_posix()
            for lineno, line in enumerate(text.split("\n"), 1):
                m = _ID_LINE_RE.match(line)
                if m:
                    serial = int(m.group(3))
                    max_serial = max(max_serial, serial)
                    canonical = _canonical_id(m.group(1), m.group(2), serial)
                    id_locations.setdefault(canonical, []).append(f"{rel}:{lineno}")
        duplicates = [
            {
                "id": canonical,
                "locations": locs,
                "kind": "composite" if len(canonical.split("-")) == 3 else "bare",
            }
            for canonical, locs in sorted(id_locations.items())
            if len(locs) > 1
        ]
        # C2 F5-iii: cross-ID contradictory claims on one subject — the
        # detection pass REPORTS BOTH SOURCES and auto-resolves NOTHING
        # («последняя правка ≠ истина»; reconciliation = an operator decision
        # recorded in the task book). Subject = the trailing stamp column;
        # claims = (Problem, Verified Solution) cell pairs.
        claims: dict[str, dict[tuple[str, str], list[str]]] = {}
        for text in texts:
            for line in text.split("\n"):
                m_row = _ID_LINE_RE.match(line)
                if not m_row:
                    continue
                cells = _split_row_cells(line)
                if len(cells) < 9 or not cells[7].strip():
                    continue
                cid = _canonical_id(m_row.group(1), m_row.group(2), int(m_row.group(3)))
                claims.setdefault(cells[7].strip(), {}).setdefault(
                    (cells[4].strip(), cells[5].strip()), []
                ).append(cid)
        contradictions = [
            {
                "subject": subject,
                "sources": sorted({cid for cids in variants.values() for cid in cids}),
                "resolution": (
                    "none — detection only; reconciliation is an operator "
                    "decision recorded in the task book"
                ),
            }
            for subject, variants in sorted(claims.items())
            if len(variants) > 1
        ]

        next_serial = max_serial
        rows_assigned = 0
        serial_first: int | None = None
        serial_last: int | None = None
        serial_map: dict[int, str] = {}
        for canonical in id_locations:
            m = _ID_PAIR_RE.match(canonical)
            if m:
                serial_map.setdefault(int(m.group(3)), canonical)
        header_upgraded = False
        changed_files: list[tuple[Path, str]] = []
        refusal_findings: list[dict[str, object]] = []
        archive_row_counts: list[int] = []
        live_row_count = 0
        book_ok = True

        for path, original in zip(traversal, texts):
            header_lines, data_rows, trailing = _parse_experience_table(original)
            if len(header_lines) >= 2:
                hdr = header_lines[-2]
                hdr_cells = _split_row_cells(hdr)
                if (
                    hdr.strip().startswith("|")
                    and hdr_cells
                    and hdr_cells[0].upper() != "ID"
                ):
                    header_lines[-2] = "| ID " + hdr.strip()
                    header_lines[-1] = "| --- " + header_lines[-1].strip()
                    header_upgraded = True
            transformed: list[str] = []
            for row in data_rows:
                m_row = _ID_LINE_RE.match(row)
                if m_row:
                    # C2: composites pass through BYTE-VERBATIM exactly like
                    # bare ID rows — ID-keyed recognition, never re-serialized.
                    serial_existing = int(m_row.group(3))
                    serial_map.setdefault(
                        serial_existing,
                        _canonical_id(m_row.group(1), m_row.group(2), serial_existing),
                    )
                    transformed.append(row)  # write-once: verbatim pass-through
                    continue
                next_serial += 1
                rows_assigned += 1
                if serial_first is None:
                    serial_first = next_serial
                serial_last = next_serial
                serial_map[next_serial] = f"{prefix}-{next_serial:04d}"
                transformed.append(f"| {prefix}-{next_serial:04d} " + row.strip())
            new_lines = header_lines + transformed
            if trailing:
                new_lines.extend(["", *trailing])
            new_text = "\n".join(new_lines).rstrip("\n") + "\n"
            try:
                sanitize_or_refuse(new_text, profile="corp-attic")
            except PrivacyRefusal as exc:
                book_ok = False
                refusal_findings = _serialize_findings(exc.findings)
                break
            if new_text != original:
                changed_files.append((path, new_text))
            if path in archives:
                archive_row_counts.append(len(data_rows))
            else:
                live_row_count = len(data_rows)

        if not book_ok:
            books[relpath] = {
                "status": "REFUSED_PRIVACY",
                "rows_assigned": 0,
                "serial_range": None,
                "duplicates": duplicates,
                "contradictions": contradictions,
                "refusal_findings": refusal_findings,
            }
            refused_privacy = True
            continue

        any_planned = any_planned or bool(changed_files)
        if changed_files:
            planned_writes.extend(changed_files)
        total_rows = live_row_count + sum(archive_row_counts)
        cross_references.extend(
            _account_cross_references(
                root_res, relpath, prefix, serial_map, archive_row_counts, total_rows
            )
        )
        if not changed_files:
            status = "UP_TO_DATE"
        elif dry_run:
            status = "PLANNED"
        else:
            status = "MIGRATED"
        books[relpath] = {
            "status": status,
            "rows_assigned": rows_assigned,
            "serial_range": (
                f"{prefix}-{serial_first:04d}..{prefix}-{serial_last:04d}"
                if serial_first is not None and serial_last is not None
                else None
            ),
            "duplicates": duplicates,
            "contradictions": contradictions,
            "refusal_findings": [],
        }

    if planned_writes and not dry_run:
        # Apply phase: atomic per-file writes under the attic lock for
        # initialized attics (bare roots pass through — the same convention
        # as the record path). Index rebuild keeps the P4 cache consistent.
        if (root_res / ATTIC_DIR).is_dir():
            with attic_lock(root_res):
                for path, text in planned_writes:
                    atomic_write_text(path, text)
        else:
            for path, text in planned_writes:
                atomic_write_text(path, text)
        any_written = True
        _index_rebuild(root_res)

    if refused_privacy:
        top_status = "REFUSED_VALIDATION"
    elif refused_read:
        top_status = "REFUSED_READ"
    elif dry_run:
        top_status = "DRY_RUN" if any_planned else "NO_CHANGES"
    else:
        top_status = "MIGRATED" if any_written else "NO_CHANGES"

    report: dict[str, object] = {
        "report_version": 1,
        "status": top_status,
        "dry_run": dry_run,
        "books": books,
        "cross_references": cross_references,
    }
    report_path: str | None = None
    # v1.4 A14 Phase-2 (H19, audit L107): the report file is an APPLY-run
    # artifact — the dry-run is the documented READ-ONLY surface (this
    # function's docstring: «stays open under deny») and must write NOTHING
    # (pre-fix the write fired even under Write Policy: deny, and the
    # second-granularity stamp overwrote same-second reports).
    if not dry_run and (root_res / ATTIC_DIR).is_dir():
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = root_res / ATTIC_DIR / "reports" / f"migrate_ids_{stamp}.json"
        try:
            atomic_write_text(
                target, json.dumps(report, indent=2, ensure_ascii=False) + "\n"
            )
            report_path = target.relative_to(root_res).as_posix()
        except OSError:
            report_path = None
    report["report_path"] = report_path
    if _auth is not None:
        report.update(write_log_fragment(_auth))
    return report


# v1.4 Bug 6 (operator-adjudicated P1): ONE status→rc table is the sole
# authority for the CLI exit code — the previous emission sites hard-coded
# rc 0 over whatever status the library produced, masking refusals (audit (a)
# of packet h-453151f67faf). The table covers every TOP-LEVEL CLI status;
# per-book statuses (UP_TO_DATE / PLANNED / REFUSED_PRIVACY inside ``books``)
# are payload data, never exit codes. Refusal family fails closed to 1;
# success / no-op family exits 0; infrastructure errors exit 2. An UNMAPPED
# status is treated as refusal-family (1) — never success.
_STATUS_RC: dict[str, int] = {
    # success / no-op family
    "OK": 0,
    "DRY_RUN": 0,
    "NO_CHANGES": 0,
    "MIGRATED": 0,
    # refusal family (fail-closed)
    "REFUSED_WRITE_POLICY": 1,
    "PRIVACY_REFUSAL": 1,
    "IDENTITY_UNRESOLVED": 1,
    "REFUSED_VALIDATION": 1,
    "REFUSED_READ": 1,
    # infrastructure / usage errors
    "ERROR": 2,
}


def _rc_for_status(status: str) -> int:
    """Exit code for one result status; unmapped statuses fail closed to 1."""
    return _STATUS_RC.get(status, 1)


def _migrate_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="record_exp migrate-ids",
        description="Backfill permanent stable IDs into legacy experience "
        "books (B1/M1 adjudicated P3). Default: dry-run report; --apply writes.",
    )
    parser.add_argument("--root", default=None, help="Attic workspace root directory")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the migration (default: dry-run report only)",
    )
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for the --apply migration under `Write Policy: deny`; logged in the result.",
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

    # Write-Policy gate: only the MUTATING call (--apply) is gated; the
    # dry-run report is a read-only surface and stays open under deny
    # (the compact_memory.py convention).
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
        result = migrate_ids(root, dry_run=not args.apply, confirm=bool(args.confirm_write))
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error("ERROR", str(exc), as_json=args.json, rc=2)

    result.update(write_log)

    # v1.4 Bug 6: the CLI rc reflects the library status (the previous
    # hard-coded rc 0 masked REFUSED_VALIDATION / REFUSED_READ as success).
    rc = _rc_for_status(str(result.get("status", "")))
    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        print(
            f"[MIGRATE-IDS] status={result['status']} dry_run={result['dry_run']} "
            f"books={len(result['books'])} references={len(result['cross_references'])}"
        )
    return rc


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
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "migrate-ids":
        # B1/M1 (adjudicated P3): subcommand dispatch ahead of the record
        # parser — the flag-based record surface stays byte-compatible.
        return _migrate_main(raw_argv[1:])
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
    parser.add_argument(
        "--role", default=None,
        help="C2 authorship role for the created_by stamp (code:role; default "
             "\"agent\" when a local identity is configured) — code-path input",
    )
    parser.add_argument(
        "--subject", default=None,
        help="C2 subject anchor (contradiction-detection key) for the stamped "
             "row — code-path input",
    )
    parser.add_argument(
        "--derived-from", default=None,
        help="C2 source-ID list (e.g. \"SOL-0001, OBS-0002\") for the stamped "
             "row — code-path input",
    )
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
    # A45-W3 (report §5 item 7) + W5 CLI-parity discovery: under automatic
    # mode the CLI ADDITION path routes through the SAME narrow
    # auto-authorization as the library gate (validated addition only —
    # migration stays flag-only in BOTH modes, pinned above); confirm=True
    # keeps precedence; the mode is RE-CHECKED inside the gate (defense in
    # depth); legacy/manual calls are byte-identical (_auto stays False).
    _auto = False
    if not bool(args.confirm_write):
        from scripts._workpolicy import (
            WORK_POLICY_RELPATH,
            parse_work_policy,
            resolve_maintenance_mode,
        )

        _auto = (
            resolve_maintenance_mode(parse_work_policy(root / WORK_POLICY_RELPATH))
            == "automatic"
        )
    auth = authorize_write(root, confirm=bool(args.confirm_write), maintenance_auto=_auto)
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
            role=args.role,
            subject=args.subject,
            derived_from=args.derived_from,
            confirm=bool(args.confirm_write),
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
    except IdentityUnresolved as exc:
        # C2/H2 Reading C (ratified): the CODE path refuses fail-closed —
        # the message names the defect, NEVER the local identity literal.
        if args.json:
            print(json.dumps(
                {"status": "IDENTITY_UNRESOLVED", "error": str(exc), "rc": 1},
                indent=2,
                ensure_ascii=False,
            ))
        else:
            sys.stderr.write(f"[IDENTITY_UNRESOLVED] {exc}\n")
        return 1
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error("ERROR", str(exc), as_json=args.json, rc=2)

    # Write-Policy authorization log (empty fragment when the gate is
    # inactive — byte-identical results for policy-free workspaces).
    result.update(write_log)

    # v1.4 Bug 6 (second masking site): the same status→rc table — the record
    # path's only reachable status today is OK, but the emission can never
    # mask a future refusal-family status as success.
    rc = _rc_for_status(str(result.get("status", "")))
    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        reviews = len(result.get("review_findings", []))  # type: ignore[arg-type]
        override_note = ""
        if write_log.get("write_override"):
            override_note = f" write_override={write_log.get('write_authorization')}"
        print(
            f"[RECORD] status=OK file={result['file']} "
            f"review_findings={reviews}{override_note}"
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
