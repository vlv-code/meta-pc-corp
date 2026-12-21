#!/usr/bin/env python3
"""Real-state verification primitives (adjudicated H1-A/H2-B/H3/H8 — packet
h-c21f0e2eb3b5).

Single source of truth for "what is ACTUALLY on disk", consumed by
build_index, recall, inspect_attic and the promote gate. The declared
lifecycle layer (cards/catalog: draft / syntax_checked / tested / verified /
deprecated + unverified_modified) stays wire-compatible; this module is the
ORTHOGONAL real-state dimension.

real_state vocabulary (H2-B):
    present-matching    bytes on disk == the card canonical baseline
    present-changed     bytes diverge from the card baseline (≡ the card-layer
                        unverified_modified)
    missing             the file does not exist
    unreadable-corrupt  the file exists but cannot be decoded (binary or
                        non-UTF-8)
    empty               the file exists and decodes but carries no content
                        (whitespace-only counts as empty)
A present file WITHOUT a hash baseline (no card / legacy card without sha256)
carries NO verdict — the honest gap (risk #8: no invented baseline); the
facts still ride. "empty" outranks a matching baseline (a card hashed over
empty bytes never confers usability — fact-1 honesty).

Facts: canonical sha256 (LF-normalized, platform-stable — byte-identical to
``_toolcards.canonical_sha256*``, divergence-pinned), syntax_ok (stdlib
``ast.parse`` for .py — SYNTAX ONLY; non-.py = None), non_empty.

Freshness vocabulary (H4-B/H5 — one vocabulary for knowledge recipes,
experience-book frontmatter and tool cards): ``freshness_verdict`` mirrors
the build_index stale rule EXACTLY (missing/invalid last_verified, missing or
negative ttl_days, or today - last_verified > ttl_days → stale).

SECURITY BOUNDARY (H3): parse-only — scripts are NEVER auto-executed. This
module imports stdlib only; zero exec sites by construction (grep-attested +
adversarially pinned: import-time side effects never run during inspection,
recalling, or indexing).

Update-safety confirmation (H8): ``remediation_gate`` — unknown update safety
(no card / no hash baseline / non-read-only safety / changed-or-corrupt state)
REFUSES auto-remediation; the inconsistency mark (H7) surfaces instead and the
operator confirms via the EXISTING primitives (``--confirm-write`` / the
``read_only: true`` rule). NO new confirmation primitive.
"""
from __future__ import annotations

import ast
import datetime
import hashlib
import re
from pathlib import Path
from typing import Any

REAL_STATES = (
    "present-matching",
    "present-changed",
    "missing",
    "unreadable-corrupt",
    "empty",
)

_BINARY_SNIFF_BYTES = 8192
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _looks_binary(data: bytes) -> bool:
    """Binary sniff — mirrors the curate_inbox refusal lane (null bytes in the
    head sample, or a non-UTF-8 payload)."""
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def canonical_hash(data: bytes) -> str:
    """Canonical content digest (CRLF/CR -> LF, UTF-8) — byte-identical to
    ``_toolcards.canonical_sha256*`` (divergence-pinned in the battery)."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()


def non_empty_text(text: str) -> bool:
    """The H3 non-empty fact (whitespace-only counts as empty)."""
    return bool(text.strip())


def syntax_ok_text(text: str, *, python: bool) -> bool | None:
    """The H3 syntax fact — stdlib parse ONLY, never execution. ``None`` for
    non-Python sources (parse is .py-only)."""
    if not python:
        return None
    try:
        ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    return True


def inspect_script(root: Path, relpath: str, card: dict | None = None) -> dict[str, Any]:
    """Real-state verdict + facts for ONE workspace-relative script path.

    Verdict order: missing → unreadable-corrupt → empty → baseline verdict
    (present-matching / present-changed when the card carries a sha256) →
    NO verdict (None — the honest gap when no baseline exists).
    """
    path = Path(root).joinpath(*str(relpath).replace("\\", "/").split("/"))
    try:
        data = path.read_bytes()
    except OSError:
        return {"real_state": "missing", "hash": None, "syntax_ok": None, "non_empty": False}
    digest = canonical_hash(data)
    if _looks_binary(data):
        return {
            "real_state": "unreadable-corrupt",
            "hash": digest,
            "syntax_ok": None,
            "non_empty": True,
        }
    text = data.decode("utf-8")  # _looks_binary decoded it cleanly
    non_empty = non_empty_text(text)
    syntax = syntax_ok_text(text, python=path.suffix.lower() == ".py")
    state: str | None
    if not non_empty:
        state = "empty"  # outranks a matching baseline (fact-1 honesty)
    else:
        card_hash = card.get("sha256") if isinstance(card, dict) else None
        if isinstance(card_hash, str) and card_hash:
            state = "present-matching" if card_hash == digest else "present-changed"
        else:
            state = None  # honest gap — no invented baseline (risk #8)
    return {"real_state": state, "hash": digest, "syntax_ok": syntax, "non_empty": non_empty}


def resolve_today(today: datetime.date | None) -> datetime.date:
    """The H5 ``today`` resolution — None → the calendar date (the build_index
    ``_resolve_today`` precedent); datetime coerces to date."""
    if today is None:
        return datetime.date.today()
    if isinstance(today, datetime.datetime):
        return today.date()
    return today


def _parse_iso_date(value: object) -> datetime.date | None:
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def freshness_verdict(
    last_verified: object, ttl_days: object, today: datetime.date
) -> dict[str, Any]:
    """The H4-B/H5 freshness vocabulary — mirrors the build_index stale rule
    EXACTLY (missing/invalid date, missing/negative ttl, or expired)."""
    lv = _parse_iso_date(last_verified)
    ttl = ttl_days if isinstance(ttl_days, int) and not isinstance(ttl_days, bool) else None
    stale = lv is None or ttl is None or ttl < 0 or (today - lv).days > ttl
    return {
        "stale": stale,
        "ttl_days": ttl,
        "last_verified": last_verified if isinstance(last_verified, str) else None,
    }


CONFIRMATION_PATH = "read_only: true (curate-attic rule) or --confirm-write consent"


def remediation_gate(
    card: dict | None, safety: str | None, real_state: str | None
) -> tuple[bool, str | None]:
    """H8 auto-remediation eligibility — unknown update safety is REFUSED.

    Unknown = no card / no hash baseline (legacy) / non-read-only safety /
    changed-or-corrupt real_state. Refusal reasons name the trigger; the
    confirmation path rides the EXISTING primitives (CONFIRMATION_PATH)."""
    if not isinstance(card, dict):
        return False, "no lifecycle card"
    sha = card.get("sha256")
    if not isinstance(sha, str) or not sha:
        return False, "no hash baseline (legacy card)"
    if str(safety or "").strip().lower() != "read-only":
        return False, "safety not read-only"
    if real_state in ("present-changed", "unreadable-corrupt"):
        return False, f"real_state {real_state}"
    return True, None