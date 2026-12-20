#!/usr/bin/env python3
"""Tool lifecycle cards and SHA-256 integrity for meta-pc-corp workspaces.

Backlog §6 (product v1.1 P1): every tool script may carry a metadata card
``tools/scripts/<name>.meta.json`` recording its lifecycle status and a
canonical content hash. Consumers (``build_index``, ``inspect_attic``,
``curate_inbox``, ``recall``) overlay the card state and automatically
downgrade a declared ``verified`` status to ``unverified_modified``
whenever the on-disk script hash diverges from the card baseline.

Card schema (JSON object; every field optional except ``status``):

    name            str    human-readable tool name (defaults to file stem)
    version         str    tool version string
    platform        str    target platform (``any`` for stdlib-only tools)
    status          str    REQUIRED lifecycle status, one of LIFECYCLE_STATUSES
    safety          str    safety classification (e.g. ``read-only``)
    requires        list   declared external requirements (normally empty:
                           zero-dependency invariant)
    tags            list   free-form search tags
    purpose         str    one-line purpose (legacy/recall compatibility)
    last_verified   str    ISO date (YYYY-MM-DD) of last verification
    successful_runs int    run counter, >= 0
    failed_runs     int    run counter, >= 0
    sha256          str    64-char lowercase hex canonical hash of the script

Lifecycle: ``draft -> syntax_checked -> tested -> verified -> deprecated``.

Policy decisions (the contract):

- **Canonical bytes.** Hashes are computed over script bytes after
  line-ending normalization (CRLF/CR -> LF), so digests stay stable across
  platforms and checkout styles (Windows host, LF-preferred repo).
- **Invalidation scope.** Downgrade to ``unverified_modified`` applies to a
  declared ``verified`` status only, and fires on real divergence (card
  hash present, hashes differ) or on the script file being missing or
  unreadable — a ``verified`` claim must be backed by the bytes on disk.
  A card without ``sha256`` carries no integrity baseline (legacy cards):
  the declared status stands, no downgrade.
- **Deprecated policy.** ``deprecated`` is surfaced as declared everywhere;
  deprecated tools are never silently dropped from recall or index output
  (honest visibility beats hidden exclusion).
- **Fail closed on malformed cards.** Unreadable files, invalid JSON,
  non-object JSON, and schema violations (unknown status, wrong field type,
  non-hex sha256) are never trusted: consumers report them honestly
  (``invalid_tool_cards`` state / recall ``skipped_files``) and fall back to
  file-level data instead of crashing or displaying a declared status.
- **Error strings are privacy-safe.** Validation errors carry field names
  and card paths only, never raw card content echoes.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath

from scripts._realstate import inspect_script

LIFECYCLE_STATUSES = ("draft", "syntax_checked", "tested", "verified", "deprecated")
UNVERIFIED_MODIFIED = "unverified_modified"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_STR_FIELDS = ("name", "version", "platform", "safety", "purpose", "last_verified")
_LIST_FIELDS = ("requires", "tags")
_COUNTER_FIELDS = ("successful_runs", "failed_runs")


def canonical_sha256_text(text: str) -> str:
    """Hash normalized text (CRLF/CR -> LF, UTF-8) — platform-stable digest."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def canonical_sha256(path: Path | str) -> str | None:
    """Hash the on-disk file over canonical bytes; ``None`` when unreadable."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


def card_rel_for(script_rel: str) -> str:
    """Map a script relpath to its card relpath: ``foo.py`` -> ``foo.meta.json``."""
    p = PurePosixPath(str(script_rel).replace("\\", "/"))
    return p.with_name(f"{p.stem}.meta.json").as_posix()


def validate_card(data: dict) -> str | None:
    """Return a schema-violation message, or ``None`` when the card is valid."""
    status = data.get("status")
    if not isinstance(status, str) or status not in LIFECYCLE_STATUSES:
        return "card 'status' missing or not one of the lifecycle statuses"
    for field in _STR_FIELDS:
        value = data.get(field)
        if value is not None and not isinstance(value, str):
            return f"card field '{field}' must be a string"
    for field in _LIST_FIELDS:
        value = data.get(field)
        if value is not None and (
            not isinstance(value, list) or not all(isinstance(x, str) for x in value)
        ):
            return f"card field '{field}' must be a list of strings"
    for field in _COUNTER_FIELDS:
        value = data.get(field)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            return f"card field '{field}' must be a non-negative integer"
    sha = data.get("sha256")
    if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.match(sha)):
        return "card field 'sha256' must be 64-char lowercase hex"
    return None


def load_valid_card(card_path: Path | str) -> tuple[dict | None, str | None]:
    """Load and validate a card; return ``(data, None)`` or ``(None, error)``."""
    try:
        raw = Path(card_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "card is unreadable or not valid UTF-8"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, "card is not valid JSON"
    if not isinstance(data, dict):
        return None, "card is not a JSON object"
    error = validate_card(data)
    if error is not None:
        return None, error
    return data, None


def effective_status(card: dict, script_path: Path | str | None) -> str:
    """Declared card status, downgraded to ``unverified_modified`` on divergence."""
    declared = str(card.get("status") or "")
    if declared != "verified":
        return declared
    if script_path is None or not Path(script_path).is_file():
        # A verified claim without the script on disk cannot be backed by bytes.
        return UNVERIFIED_MODIFIED
    card_hash = card.get("sha256")
    if not isinstance(card_hash, str) or not card_hash:
        # Legacy card without an integrity baseline: declared status stands.
        return declared
    disk_hash = canonical_sha256(script_path)
    if disk_hash is None or disk_hash != card_hash:
        return UNVERIFIED_MODIFIED
    return declared


def collect_tool_integrity(
    root: Path, catalog_tools: list[dict]
) -> tuple[list[dict], list[dict]]:
    """Overlay cards on catalog tools.

    Returns ``(unverified_tools, invalid_tool_cards)`` where each entry is a
    plain dict of workspace-relative paths and honest status/error strings
    (no absolute local paths, no raw card content).
    """
    root_res = Path(root).resolve()
    unverified: list[dict] = []
    invalid: list[dict] = []
    seen: set[str] = set()
    for tool in catalog_tools:
        rel = str(tool.get("path") or "").strip().replace("\\", "/")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        card_rel = card_rel_for(rel)
        card_path = root_res / card_rel
        if not card_path.is_file():
            continue
        card, error = load_valid_card(card_path)
        if error is not None:
            invalid.append({"card": card_rel, "tool": rel, "error": error})
            continue
        if effective_status(card, root_res / rel) == UNVERIFIED_MODIFIED:
            unverified.append(
                {
                    "name": str(tool.get("name") or ""),
                    "path": rel,
                    "card_status": str(card.get("status") or ""),
                    "effective_status": UNVERIFIED_MODIFIED,
                }
            )
    unverified.sort(key=lambda item: item["path"])
    invalid.sort(key=lambda item: item["card"])
    return unverified, invalid


def collect_catalog_marks(root: Path, catalog_tools: list[dict]) -> list[dict]:
    """D2/R2 (adjudicated H7-A, packet h-c21f0e2eb3b5): per-catalog-row
    real-state marks — detection rides ``_realstate.inspect_script`` (H1).

    Marked rows: missing / empty / unreadable-corrupt / present-changed.
    DECLARED labels are never marks: ``deprecated`` stays a declared status
    (the honest-visibility policy — never silently dropped); a present file
    without a hash baseline carries NO mark (the honest gap — risk #8);
    schema-malformed cards stay in the ``invalid_tool_cards`` lane."""
    marks: list[dict[str, str]] = []
    for tool in catalog_tools:
        rel = str(tool.get("path") or "").strip().replace("\\", "/")
        if not rel:
            continue
        card_path = root / card_rel_for(rel)
        card = None
        if card_path.is_file():
            data, _error = load_valid_card(card_path)
            card = data
        verdict = inspect_script(root, rel, card)
        state = verdict["real_state"]
        if state is None or state == "present-matching":
            continue
        marks.append(
            {
                "name": str(tool.get("name") or ""),
                "path": rel,
                "declared_status": str(tool.get("status") or ""),
                "real_state": state,
            }
        )
    return marks