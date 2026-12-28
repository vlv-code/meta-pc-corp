#!/usr/bin/env python3
"""Personalization-ledger CLI for the attic ``personalization/`` section (v1.2 §E / s5).

The section is ALWAYS CONSULTED (annotation 5): the joint Orient preload reads
it at every agent entry together with ``tasks/agent.md`` and the Write-Policy
state. It is SIZE-BOUNDED (annotation 4, operator-binding) and ETHICS-GATED
(private data would naturally land here, so the private tier is refused FIRST
at the door).

Size budget (spec §5.2):
- **120 lines per page (~6 KB)** — keeps one page inside the recall spot-read
  scale; **section total ≤ 360 lines (~18 KB ≈ 3 pages)** — the mandatory
  preload must fit ONE grounding read alongside active agent tasks +
  Write-Policy state without squeezing the working budget, and 3 pages map
  exactly onto the taxonomy (communication style / standing instructions /
  tools & recipes).
- **Line-counting semantics:** lines = ``len(text.splitlines())`` of the whole
  file (frontmatter included); caps are INCLUSIVE (a 120-line page passes,
  121 refuses; total 360 passes, 361 refuses). Refusals name the cap, the
  actual count, and the remedy (trim/consolidate for the page cap; ``compact``
  for section overflow).

Overflow → the s3 tasks §3.5 mechanism family: ``compact`` archives the
OLDEST pages (by frontmatter ``last_verified`` ascending, missing/invalid
dates sort oldest, then by name — deterministic) VERBATIM into
``personalization/archive/<YYYY-MM>.md`` (append-only, timestamped chunks,
never destructive — archived content lives on forever; live pages leave the
section only after their archive text is gated and written). The archive is
gated like every write (s4 dual-gate lesson: even hand-edited pages pass the
privacy engine before anything touches disk).

Write gate (spec §5.4, s2 machinery consumed as-is): every mutation calls
``authorize_write(root, confirm=..., scope="personalization-book",
flag_name="--personalization")`` BEFORE lock acquisition — explicit-user-
instruction-ONLY semantics like the s3 user book: the dedicated
``--personalization`` flag IS the authorization (the ``ATTIC_ALLOW_WRITE``
env override deliberately does NOT apply); sanctioned writes log via
``write_log_fragment``. Write-time ``corp-attic`` privacy gate through the
EXISTING engine (``scripts._privacy`` — PRIVATE_PII and secrets refuse,
never echoed); no parallel scanner.

Reads (``list``) are FREE — never gated, never locked (the joint preload
depends on frictionless reading).

What enforces what (honest boundary, spec §5.5): THIS CLI is the enforceable
core (gate + caps + door privacy + compaction); the s2 hooks decision class
is cooperative raw-edit blocking (the section is Yellow, NOT Green — raw
Edit/Write denies under ``Write Policy: deny``); the manuals/skill preload is
advisory discipline (hooks can remind, never force).

Exit codes: 0 ok / 1 refusal (policy, privacy, budget) / 2
usage-fail-closed (bad page name, unreadable content, bad root).

Zero runtime dependencies; Python 3.10+ stdlib only.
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
    from scripts._common import atomic_write_text, find_attic_root, workspace_lock
    from scripts._privacy import PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import atomic_write_text, find_attic_root, workspace_lock
    from scripts._privacy import PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment

#: Operator-binding budget numbers (annotation 4; spec §5.2 justification above).
PAGE_LINE_CAP = 120
SECTION_LINE_CAP = 360

SECTION_DIR = "personalization"
ARCHIVE_DIR = "archive"
README_NAME = "README.md"

#: Page stems are single safe segments; README (structural guide) and
#: ``archive`` (the compaction target directory) are reserved names.
PAGE_STEM_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]*$")
RESERVED_STEMS = frozenset({"README", "archive"})

#: Active persona and service pages protected from automatic oldest-first
#: compaction unless the operator explicitly opts in (--include-protected).
#: Prevents an active ``avatar.md``, instance ``identity.md``, recall
#: ``synonyms.md``, or import classification rules ``import-rules.md`` from
#: being silently archived just because their ``last_verified`` date is older
#: than newer notes (personalization A29 + import-attic W6).
PROTECTED_COMPACT_STEMS = frozenset({"avatar", "identity", "import-rules", "synonyms"})

_LAST_VERIFIED_RE = re.compile(r"^last_verified:\s*(\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)


def _utc_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _section_dir(root: Path) -> Path:
    return Path(root) / SECTION_DIR


def _page_path(root: Path, stem: str) -> Path:
    return _section_dir(root) / f"{stem}.md"


def _archive_path(root: Path) -> Path:
    month = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
    return _section_dir(root) / ARCHIVE_DIR / f"{month}.md"


def _line_count(text: str) -> int:
    return len(text.splitlines())


def _last_verified(text: str) -> str | None:
    m = _LAST_VERIFIED_RE.search(text)
    return m.group(1) if m else None


def _gate_text(text: str) -> dict[str, Any] | None:
    """Write-time corp-attic privacy gate through the EXISTING engine (no
    parallel scanner). PRIVATE_PII/secrets refuse BEFORE any mutation."""
    try:
        sanitize_or_refuse(text, profile="corp-attic")
    except PrivacyRefusal as exc:
        return {
            "status": "PRIVACY_REFUSAL",
            "error": str(exc),
            "findings": [
                {
                    "category": f.category,
                    "severity": f.severity,
                    "line": f.line,
                    "column": f.column,
                    "digest8": f.digest8,
                    "action": f.action,
                }
                for f in exc.findings
            ],
        }
    return None


def _normalize_stem(page: str) -> tuple[str, str | None]:
    """Validate a page stem; returns (stem, error_reason)."""
    stem = page[:-3] if page.lower().endswith(".md") else page
    if not PAGE_STEM_RE.match(stem) or ".." in stem:
        return stem, f"invalid page name {page!r} (single safe segment, letters/digits/._- only)"
    if stem.upper() in {"README"} or stem in RESERVED_STEMS:
        return stem, f"page {stem!r} is reserved (README is the structural guide; archive is the compaction target)"
    return stem, None


def _read_page(root: Path, stem: str) -> str:
    return _page_path(root, stem).read_text(encoding="utf-8")


def _live_stems(root: Path) -> list[str]:
    """Preference page stems (README structural; archive is a directory)."""
    d = _section_dir(root)
    if not d.is_dir():
        return []
    return sorted(
        p.stem for p in d.glob("*.md")
        if p.is_file() and p.stem.upper() != "README" and p.stem not in RESERVED_STEMS
    )


def _read_all_pages(root: Path) -> tuple[dict[str, str], dict[str, Any] | None]:
    """Read every live page; fail-closed ERROR on any unreadable/undecodable page."""
    pages: dict[str, str] = {}
    for stem in _live_stems(root):
        try:
            pages[stem] = _read_page(root, stem)
        except (OSError, UnicodeDecodeError) as exc:
            return pages, {"status": "ERROR", "reason": f"unreadable page {stem!r}: {exc}"}
    return pages, None


# -- library surface -------------------------------------------------------------


def read_section(root: Path) -> dict[str, Any]:
    """Free read path (never gated, never locked): page states + budget view."""
    pages, refusal = _read_all_pages(Path(root))
    if refusal is not None:
        return refusal
    page_rows = [
        {
            "name": stem,
            "lines": _line_count(text),
            "last_verified": _last_verified(text),
            "over_page_cap": _line_count(text) > PAGE_LINE_CAP,
            "protected": stem in PROTECTED_COMPACT_STEMS,
        }
        for stem, text in pages.items()
    ]
    total = sum(row["lines"] for row in page_rows)
    protected_live = sorted(stem for stem in pages if stem in PROTECTED_COMPACT_STEMS)
    return {
        "status": "OK",
        "command": "list",
        "pages": page_rows,
        "has_avatar": "avatar" in pages,
        "protected_pages": protected_live,
        "section_total": total,
        "caps": {"page": PAGE_LINE_CAP, "section": SECTION_LINE_CAP},
        "within_budget": total <= SECTION_LINE_CAP and all(
            not row["over_page_cap"] for row in page_rows
        ),
    }


@workspace_lock
def set_page(root: Path, *, page: str, content: str, confirm: bool = False) -> dict[str, Any]:
    """Replace one preference page verbatim — Write-Policy gate FIRST (s4
    library enforcement, fail-closed), then privacy at the door, then the
    budget caps, then the atomic write. Never truncates, never repairs."""
    root_res = Path(root)
    # s4 (library enforcement, Assignment 4): the Write-Policy gate is enforced
    # HERE, fail-closed (personalization-book is FLAG-ONLY by design — env is
    # deliberately insufficient). The CLI keeps its own gate-before-lock and
    # passes confirm through.
    auth = authorize_write(
        root_res, confirm=confirm, scope="personalization-book",
        flag_name="--personalization",
    )
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    stem, err = _normalize_stem(page)
    if err is not None:
        return {"status": "ERROR", "reason": err}

    # 1. PRIVATE_PII/secrets refused FIRST at the door (before any state read
    #    or write — personalization is where private data would naturally land).
    refusal = _gate_text(content)
    if refusal is not None:
        refusal["command"] = "set"
        refusal["page"] = stem
        return refusal

    # 2. Budget caps (inclusive; whole-file line count, frontmatter included).
    new_lines = _line_count(content)
    if new_lines > PAGE_LINE_CAP:
        return {
            "status": "BUDGET_EXCEEDED",
            "command": "set",
            "page": stem,
            "cap": "page",
            "limit": PAGE_LINE_CAP,
            "actual": new_lines,
            "reason": (
                f"page {stem!r} would be {new_lines} lines — over the "
                f"{PAGE_LINE_CAP}-line page cap (~6 KB); trim or consolidate "
                f"the page (section-overflow remedy: compact archives the "
                f"oldest pages first, never destructive)"
            ),
        }
    pages, refusal = _read_all_pages(root_res)
    if refusal is not None:
        refusal["command"] = "set"
        return refusal
    others = sum(_line_count(t) for s, t in pages.items() if s != stem)
    if others + new_lines > SECTION_LINE_CAP:
        return {
            "status": "BUDGET_EXCEEDED",
            "command": "set",
            "page": stem,
            "cap": "section",
            "limit": SECTION_LINE_CAP,
            "actual": others + new_lines,
            "reason": (
                f"personalization section total would be {others + new_lines} lines — "
                f"over the {SECTION_LINE_CAP}-line section cap (~18 KB ≈ 3 pages); "
                f"run pref_ledger.py compact --personalization (archives the oldest "
                f"pages first, never destructive)"
            ),
        }

    # 3. Atomic verbatim write (content is gated above; no parallel scanner).
    atomic_write_text(_page_path(root_res, stem), content)
    return {
        "status": "OK",
        "command": "set",
        "page": stem,
        "lines": new_lines,
        "section_total": others + new_lines,
        "path": _page_path(root_res, stem).relative_to(root_res).as_posix(),
        **_fragment,
    }


def _select_compaction_plan(
    pages: dict[str, str], *, include_protected: bool = False
) -> tuple[list[str], list[str], int, int, str | None]:
    """Compute (to_archive, protected_live, total, remaining, unresolved_reason).

    Protects active persona and service pages (``avatar``, ``identity``,
    ``synonyms``) from automatic oldest-first archival unless
    ``include_protected=True`` is explicitly passed.
    """
    total = sum(_line_count(t) for t in pages.values())
    protected_live = sorted(s for s in pages if s in PROTECTED_COMPACT_STEMS)
    if total <= SECTION_LINE_CAP:
        return [], protected_live, total, total, None

    order = sorted(pages, key=lambda s: (_last_verified(pages[s]) or "0000-00-00", s))
    candidates = [s for s in order if include_protected or s not in PROTECTED_COMPACT_STEMS]
    to_archive: list[str] = []
    remaining = total
    for stem in candidates:
        if remaining <= SECTION_LINE_CAP:
            break
        to_archive.append(stem)
        remaining -= _line_count(pages[stem])

    if len(to_archive) == len(pages):
        return (
            to_archive,
            protected_live,
            total,
            remaining,
            (
                f"archiving the oldest pages would empty the live section "
                f"(total {total} lines; the remaining page(s) still exceed "
                f"the {SECTION_LINE_CAP}-line cap) — trim the over-cap page "
                f"manually (explicit user instruction required); refusing "
                f"rather than emptying"
            ),
        )

    if remaining > SECTION_LINE_CAP:
        prot_note = (
            f" protected pages preserved ({', '.join(protected_live)});"
            if protected_live and not include_protected
            else ""
        )
        return (
            to_archive,
            protected_live,
            total,
            remaining,
            (
                f"compaction cannot bring section total under the {SECTION_LINE_CAP}-line cap "
                f"({total} -> {remaining} lines);{prot_note} trim pages manually with explicit "
                f"operator confirmation (or pass --include-protected to archive protected pages)"
            ),
        )

    return to_archive, protected_live, total, remaining, None


def plan_compaction(root: Path, *, include_protected: bool = False) -> dict[str, Any]:
    """Read-only preview of ``compact`` (no lock, no writes, no mutation gate)."""
    pages, refusal = _read_all_pages(Path(root))
    if refusal is not None:
        refusal["command"] = "compact"
        return refusal
    to_archive, protected_live, total, remaining, unresolved = _select_compaction_plan(
        pages, include_protected=include_protected
    )
    if unresolved is not None:
        return {
            "status": "BUDGET_UNRESOLVED",
            "command": "compact",
            "dry_run": True,
            "planned_archive_pages": to_archive,
            "protected_pages": protected_live,
            "section_total": total,
            "section_total_after": remaining,
            "reason": unresolved,
        }
    return {
        "status": "DRY_RUN",
        "command": "compact",
        "dry_run": True,
        "planned_archive_pages": to_archive,
        "archived": len(to_archive),
        "protected_pages": protected_live,
        "section_total": total,
        "section_total_after": remaining,
        "reason": "within budget — honest no-op" if not to_archive else "compaction plan ready",
    }


@workspace_lock
def compact_section(
    root: Path,
    *,
    confirm: bool = False,
    include_protected: bool = False,
) -> dict[str, Any]:
    """Archive oldest non-protected pages (last_verified asc, then name —
    deterministic) into personalization/archive/<YYYY-MM>.md until the section
    total fits. Active persona and service pages (``avatar``, ``identity``,
    ``synonyms``) stay live unless ``include_protected=True`` is explicitly
    requested. Append-only, verbatim page text, never destructive; both archive
    and live side are gated BEFORE any write (s4 dual-gate lesson). The
    Write-Policy gate is enforced HERE too (s4 library enforcement, fail-closed,
    personalization-book is FLAG-ONLY); the CLI passes confirm through."""
    root_res = Path(root)
    auth = authorize_write(
        root_res, confirm=confirm, scope="personalization-book",
        flag_name="--personalization",
    )
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    pages, refusal = _read_all_pages(root_res)
    if refusal is not None:
        refusal["command"] = "compact"
        return refusal
    to_archive, protected_live, total, remaining, unresolved = _select_compaction_plan(
        pages, include_protected=include_protected
    )
    if total <= SECTION_LINE_CAP:
        return {
            "status": "OK",
            "command": "compact",
            "archived_pages": [],
            "archived": 0,
            "protected_pages": protected_live,
            "archive_path": None,
            "section_total": total,
            "section_total_after": total,
            "reason": "within budget — honest no-op",
            **_fragment,
        }

    if unresolved is not None:
        return {
            "status": "BUDGET_UNRESOLVED",
            "command": "compact",
            "protected_pages": protected_live,
            "section_total": total,
            "section_total_after": remaining,
            "reason": unresolved,
        }

    archive = _archive_path(root_res)
    chunk = [f"## personalization — compacted {_utc_iso()} ({len(to_archive)} pages)\n"]
    for stem in to_archive:
        chunk.append("")
        chunk.append(f"### {stem}.md")
        chunk.append("")
        chunk.append(pages[stem].rstrip("\n"))
    archive_text = "\n".join(chunk) + "\n"
    if archive.is_file():
        existing = archive.read_text(encoding="utf-8")
        archive_text = existing.rstrip("\n") + "\n\n" + archive_text
    else:
        archive_text = (
            "# Personalization Archive\n"
            "\n"
            "Append-only compaction output for the personalization section "
            "(local working state — gitignored by design, never pushed). "
            "Oldest pages are archived verbatim; nothing is ever deleted.\n"
            + "\n"
        ) + archive_text
    refusal = _gate_text(archive_text)
    if refusal is not None:
        refusal["command"] = "compact"
        return refusal

    archive.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(archive, archive_text)
    for stem in to_archive:
        _page_path(root_res, stem).unlink()

    return {
        "status": "OK",
        "command": "compact",
        "archived_pages": to_archive,
        "archived": len(to_archive),
        "protected_pages": protected_live,
        "archive_path": archive.relative_to(root_res).as_posix(),
        "section_total": total,
        "section_total_after": remaining,
        **_fragment,
    }


# -- CLI --------------------------------------------------------------------------


def _emit(payload: dict[str, Any], *, as_json: bool, rc: int, human: str = "") -> int:
    if as_json:
        print(json.dumps({**payload, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        status = str(payload.get("status", "ERROR"))
        if rc == 0:
            print(human or f"[PREF] status={status}")
        else:
            reason = payload.get("reason") or payload.get("error") or status
            sys.stderr.write(f"[{status}] {reason}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pref_ledger",
        description="Validating personalization-section ledger for meta-pc-corp "
        "attics (budget 120/page + 360 total; writes on explicit user "
        "instruction only; PRIVATE_PII refused first at the door).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _common(p: argparse.ArgumentParser, *, mutating: bool) -> None:
        p.add_argument("--root", default=None, help="Attic workspace root")
        p.add_argument("--json", action="store_true", help="Emit JSON output")
        if mutating:
            p.add_argument(
                "--personalization",
                action="store_true",
                help="Explicit-user-instruction authorization for the "
                "personalization section (dedicated flag; the "
                "ATTIC_ALLOW_WRITE env override deliberately does NOT apply)",
            )

    p_list = sub.add_parser("list", help="Page states + budget view (free read)")
    _common(p_list, mutating=False)

    p_set = sub.add_parser("set", help="Replace one page verbatim (gated)")
    _common(p_set, mutating=True)
    p_set.add_argument("--page", required=True, help="Page stem (e.g. style; README/archive reserved)")
    content_group = p_set.add_mutually_exclusive_group(required=True)
    content_group.add_argument("--text", default=None, help="Full page content inline")
    content_group.add_argument("--content-file", default=None, help="Full page content from a UTF-8 file")

    p_comp = sub.add_parser("compact", help="Archive oldest non-protected pages until the total fits (gated)")
    _common(p_comp, mutating=True)
    p_comp.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview of pages that would be archived and protected pages preserved",
    )
    p_comp.add_argument(
        "--include-protected",
        action="store_true",
        help="Explicitly allow archiving protected pages (avatar, identity, synonyms) if needed to fit budget",
    )

    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit(
            {"status": "ERROR", "reason": f"root directory does not exist: {root}"},
            as_json=bool(args.json),
            rc=2,
        )
    as_json = bool(args.json)

    # Read path: free (no gate, no lock) — the joint preload depends on it.
    if args.command == "list":
        result = read_section(root)
        if str(result.get("status")) != "OK":
            return _emit(result, as_json=as_json, rc=2)
        return _emit(
            result,
            as_json=as_json,
            rc=0,
            human=(
                f"[PREF] status=OK pages={len(result['pages'])} "
                f"section_total={result['section_total']}/{SECTION_LINE_CAP} "
                f"within_budget={result['within_budget']}"
            ),
        )

    # Read-only preview for `compact --dry-run` (no gate, no lock, zero writes).
    if args.command == "compact" and bool(args.dry_run):
        result = plan_compaction(root, include_protected=bool(args.include_protected))
        st = str(result.get("status", "ERROR"))
        rc = 0 if st == "DRY_RUN" else (1 if st == "BUDGET_UNRESOLVED" else 2)
        return _emit(
            result,
            as_json=as_json,
            rc=rc,
            human=(
                f"[PREF] status={st} planned={result.get('planned_archive_pages')} "
                f"protected={result.get('protected_pages')} "
                f"section_total={result.get('section_total')}->{result.get('section_total_after')}"
            ),
        )

    # Write path: Write-Policy gate BEFORE lock acquisition, then the locked
    # library mutator (privacy at the door first, then budget, then write).
    auth = authorize_write(
        root,
        confirm=bool(args.personalization),
        scope="personalization-book",
        flag_name="--personalization",
    )
    if not auth["allowed"]:
        return _emit(dict(auth["refusal"]), as_json=as_json, rc=1)
    write_log = write_log_fragment(auth)

    if args.command == "set":
        if args.content_file is not None:
            try:
                content = Path(args.content_file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                return _emit(
                    {"status": "ERROR", "reason": f"unreadable --content-file: {exc}"},
                    as_json=as_json,
                    rc=2,
                )
        else:
            content = args.text
        result = set_page(root, page=args.page, content=content, confirm=bool(args.personalization))
    else:  # compact
        result = compact_section(
            root,
            confirm=bool(args.personalization),
            include_protected=bool(args.include_protected),
        )

    status_name = str(result.get("status", "ERROR"))
    if status_name == "OK":
        rc = 0
        result.update(write_log)
    elif status_name in ("REFUSED_WRITE_POLICY", "PRIVACY_REFUSAL", "BUDGET_EXCEEDED", "BUDGET_UNRESOLVED"):
        rc = 1
    else:
        rc = 2  # usage-fail-closed (bad page name, unreadable content, bad root)

    human = ""
    if rc == 0:
        if args.command == "set":
            human = (
                f"[PREF] status=OK page={result.get('page')} "
                f"lines={result.get('lines')} section_total={result.get('section_total')}"
            )
        else:
            human = (
                f"[PREF] status=OK compact archived={result.get('archived')} "
                f"pages={result.get('archived_pages')} "
                f"archive_path={result.get('archive_path')} "
                f"section_total={result.get('section_total_after')}"
            )
    return _emit(result, as_json=as_json, rc=rc, human=human)


if __name__ == "__main__":
    sys.exit(main())