#!/usr/bin/env python3
"""Task-ledger CLI for the two attic task books (v1.2 §C / s3).

``tasks/agent.md`` (MANDATORY tracking — the operational book, chat-agnostic:
ANY agent from ANY chat writes through this shared CLI) and ``tasks/user.md``
(the user's book — agents write ONLY on explicit user instruction via the
dedicated ``--user-book`` flag). Both are plain-MD convention books parsed
line-oriented (no query language — spec §3.9): one validating CLI is the
single sanctioned mutation path; other tools may read but not validate.

Row convention (wrapper analog): ``- [status] [actor @ timestamp] title``
with statuses ``[ ]`` open / ``[>]`` in flight / ``[x]`` done; a checkpoint
block under a row carries ``goal / decided / done / open / next`` (two-space
indented ``- key: value`` lines). Fenced code blocks are never parsed as
book content (injected fence rows are inert).

Validation discipline (spec §3.4): row format + status vocabulary +
checkpoint vocabulary are checked on EVERY write against the WHOLE book;
malformed existing content refuses honestly naming the offending line —
never silent repair. Every mutation passes the write-time ``corp-attic``
privacy gate through the EXISTING engine (``scripts._privacy`` — zero
secrets + two-tier personal data; ``PRIVATE_PII`` refuses here first per
spec §1.2). No parallel scanner.

Write-Policy seam (s2 design wired for real, spec §2.3 / packet deliverable 5):
every mutator resolves the target book, then calls
``_workpolicy.authorize_write(root, confirm=..., scope="<book>-book",
flag_name="--user-book")`` BEFORE lock acquisition and before any mutation:

- agent book → scope ``agent-book`` → PRE-SANCTIONED (mandatory tracking is
  its own authorization), logged as ``write_authorization: pre-sanctioned``;
- user book → scope ``user-book`` → explicit-flag-ONLY: the dedicated
  ``--user-book`` flag IS the authorization (the env override
  ``ATTIC_ALLOW_WRITE`` deliberately does NOT apply); without the flag the
  write refuses ``REFUSED_WRITE_POLICY`` (rc=1) with zero mutations.

Compaction (spec §3.5, annotation 3 «аналогично meta-project»): ``compact``
moves closed rows into ``tasks/archive/<YYYY-MM>.md`` (append-only,
timestamped chunks, never destructive). KEEP_CLOSED_LIVE = 20 per book:
the wrapper precedent keeps newest-3 closed Assignments (coarse, assignment
granularity); the attic book operates at DAILY task granularity, so 20 ≈ one
month of typical closure volume — the live book stays scannable in a single
grounding read while the archive preserves everything. Open/in-flight rows
(and their checkpoint blocks) NEVER archive.

Concurrency: ``@workspace_lock`` (Step 13 locking surface) serializes every
mutator for initialized attics — zero lost updates under concurrent writers.

Exit codes: 0 ok / 1 refusal (policy, privacy, malformed book) / 2
usage-fail-closed (unknown or ambiguous title, flag conflicts, bad input).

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

#: Newest-N closed rows stay live per book (spec §3.5 justification above).
KEEP_CLOSED_LIVE = 20

BOOKS = ("agent", "user")
STATUS_CHARS = {"open": " ", "in-flight": ">", "done": "x"}
CHAR_TO_STATUS = {v: k for k, v in STATUS_CHARS.items()}
CHECKPOINT_KEYS = ("goal", "decided", "done", "open", "next")

_ROW_RE = re.compile(r"^- \[( |x|>)\] \[([^\]]+)\] (.+)$")
_ACTOR_TS_RE = re.compile(r"^(.+?) @ (\d{4}-\d{2}-\d{2} \d{2}:\d{2})$")
_CHECKPOINT_RE = re.compile(r"^  - (goal|decided|done|open|next):[ \t]?(.*)$")
_INDENTED_LIST_RE = re.compile(r"^  - ([A-Za-z][A-Za-z0-9_-]*):")
_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")

_SELF_SEED_HEADERS = {
    "agent": (
        "# Agent Task Book — meta-pc-corp attic\n"
        "\n"
        "Operational ledger (mandatory tracking). Written ONLY through\n"
        "`scripts/task_ledger.py`; rows: `- [status] [actor @ timestamp] title`.\n"
        "\n"
        "## Tasks\n"
    ),
    "user": (
        "# User Task Book — meta-pc-corp attic\n"
        "\n"
        "The user's task book — agents write ONLY on explicit instruction\n"
        "(`--user-book`). Rows mirror the agent book convention.\n"
        "\n"
        "## Tasks\n"
    ),
}


def _utc_stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def _utc_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _book_path(root: Path, book: str) -> Path:
    return Path(root) / "tasks" / f"{book}.md"


def _archive_path(root: Path) -> Path:
    month = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
    return Path(root) / "tasks" / "archive" / f"{month}.md"


def _serialize_findings(findings: list[Any]) -> list[dict[str, Any]]:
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


# -- parsing / validation -------------------------------------------------------


def _parse_book(text: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse rows + checkpoint blocks, fence-aware. Returns (blocks, error).

    ``blocks``: dicts with span (start/end, 0-based line indices, inclusive),
    status char, actor, timestamp, title, checkpoint mapping. Any malformed
    structure sets ``error`` naming the offending 1-based line (the caller
    refuses — never repairs).
    """
    lines = text.split("\n")
    blocks: list[dict[str, Any]] = []
    fence: str | None = None
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if fence is not None:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == fence[0] and len(close_m.group(1)) >= len(fence):
                fence = None
            i += 1
            continue
        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            fence = open_m.group(1)
            i += 1
            continue
        row_m = _ROW_RE.match(line)
        if row_m:
            actor_ts_m = _ACTOR_TS_RE.match(row_m.group(2))
            if not actor_ts_m:
                return blocks, (
                    f"line {i + 1}: malformed actor+timestamp bracket "
                    "(expected 'actor @ YYYY-MM-DD HH:MM')"
                )
            checkpoint: dict[str, str] = {}
            block_end = i
            j = i + 1
            while j < n:
                cp_m = _CHECKPOINT_RE.match(lines[j])
                if cp_m:
                    key = cp_m.group(1)
                    if key in checkpoint:
                        return blocks, f"line {j + 1}: duplicate checkpoint field '{key}'"
                    checkpoint[key] = cp_m.group(2).strip()
                    block_end = j
                    j += 1
                    continue
                if lines[j].startswith("  - "):
                    ind = _INDENTED_LIST_RE.match(lines[j])
                    key_part = ind.group(1) if ind else lines[j][4:].split(":", 1)[0].strip()
                    return blocks, (
                        f"line {j + 1}: unknown checkpoint field '{key_part}' "
                        "(vocabulary: goal/decided/done/open/next)"
                    )
                break
            blocks.append(
                {
                    "start": i,
                    "end": block_end,
                    "status": row_m.group(1),
                    "actor": actor_ts_m.group(1).strip(),
                    "timestamp": actor_ts_m.group(2),
                    "title": row_m.group(3).strip(),
                    "checkpoint": checkpoint,
                }
            )
            i = block_end + 1
            continue
        if line.startswith("- ["):
            return blocks, (
                f"line {i + 1}: malformed task row "
                "(expected '- [status] [actor @ timestamp] title'; "
                "statuses '[ ]' open / '[>]' in flight / '[x]' done)"
            )
        # Unrecognized top-level lines are inert: prose and the indented
        # explanatory lists in the seed books carry no vocabulary contract.
        # Checkpoint fields are enforced where they live — adjacent to a row
        # (the continuation loop above rejects unknown/duplicate keys there).
        i += 1
    return blocks, None


def _render_block(block: dict[str, Any]) -> list[str]:
    out = [
        f"- [{block['status']}] [{block['actor']} @ {block['timestamp']}] {block['title']}"
    ]
    for key in CHECKPOINT_KEYS:
        if key in block["checkpoint"]:
            out.append(f"  - {key}: {block['checkpoint'][key]}")
    return out


def _rebuild_book(
    text: str,
    blocks: list[dict[str, Any]],
    replacements: dict[int, dict[str, Any] | None],
) -> str:
    """Reassemble the book: untouched text verbatim; blocks rendered or dropped."""
    lines = text.split("\n")
    out: list[str] = []
    cursor = 0
    for idx, block in enumerate(blocks):
        out.extend(lines[cursor : block["start"]])
        repl = replacements.get(idx, block)
        if repl is not None:
            out.extend(_render_block(repl))
        cursor = block["end"] + 1
    out.extend(lines[cursor:])
    return "\n".join(out)


def _load_blocks(root: Path, book: str) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None]:
    """Read + validate a book. Returns (text, blocks, refusal-result-or-None).

    A missing book self-seeds with the canonical header (robustness for
    upgraded workspaces; init deploys the template seeds normally).
    """
    path = _book_path(root, book)
    if not path.is_file():
        text = _SELF_SEED_HEADERS[book]
    else:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return text, [], {"status": "ERROR", "reason": f"unreadable book: {exc}"}
    blocks, error = _parse_book(text)
    if error is not None:
        return text, [], {
            "status": "MALFORMED_BOOK",
            "reason": f"refusing to write a malformed book — {error}",
            "line_error": error,
        }
    return text, blocks, None


def _find_block(
    blocks: list[dict[str, Any]], title: str
) -> dict[str, Any] | tuple[int, ...] | None:
    """Unique title match; None = no match; tuple = ambiguous line numbers."""
    matches = [b for b in blocks if b["title"] == title]
    if not matches:
        return None
    if len(matches) > 1:
        return tuple(b["start"] + 1 for b in matches)
    return matches[0]


def _privacy_refusal(exc: PrivacyRefusal) -> dict[str, Any]:
    return {
        "status": "PRIVACY_REFUSAL",
        "error": str(exc),
        "findings": _serialize_findings(exc.findings),
    }


def _gate_text(text: str) -> dict[str, Any] | None:
    """Write-time corp-attic privacy gate through the EXISTING engine (no
    parallel scanner). Returns a refusal result or None when the text passes."""
    try:
        sanitize_or_refuse(text, profile="corp-attic")
    except PrivacyRefusal as exc:
        return _privacy_refusal(exc)
    return None


def _write_gated(root: Path, book: str, new_text: str) -> dict[str, Any] | None:
    """Gate then atomically write a book. Returns a refusal result or None."""
    refusal = _gate_text(new_text)
    if refusal is not None:
        return refusal
    atomic_write_text(_book_path(root, book), new_text)
    return None


# -- library mutators (Write-Policy gate enforced HERE, fail-closed — s3 library
# enforcement; the CLI keeps gate-before-lock and passes confirm through; these
# lock + validate + gate) ----


@workspace_lock
def add_entry(root: Path, *, book: str, title: str, actor: str = "agent", confirm: bool = False) -> dict[str, Any]:
    """Append an open row to the book (headers are immutable creation records)."""
    root_res = Path(root)
    # s3 (library enforcement, Assignment 4): Write-Policy gate INSIDE the library
    # mutator (fail-closed); the CLI keeps gate-before-lock and passes confirm
    # through. book-scope: agent-book pre-sanctioned, user-book flag-only (env
    # deliberately insufficient); the refusal names the dedicated --user-book flag.
    auth = authorize_write(root_res, confirm=confirm, scope=f"{book}-book")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)
    if "\n" in title or not title.strip():
        return {"status": "ERROR", "reason": "title must be a non-empty single line"}
    if "@" in actor:
        return {"status": "ERROR", "reason": "actor label must not contain '@' (bracket convention)"}
    text, _blocks, refusal = _load_blocks(root_res, book)
    if refusal is not None:
        return refusal
    stamp = _utc_stamp()
    row = f"- [ ] [{actor.strip()} @ {stamp}] {title.strip()}"
    new_text = text.rstrip("\n") + "\n" + row + "\n"
    gated = _write_gated(root_res, book, new_text)
    if gated is not None:
        return gated
    return {"status": "OK", "book": book, "action": "add", "line": len(new_text.split("\n")) - 1, "title": title.strip(), **_fragment}


@workspace_lock
def update_entry(
    root: Path, *, book: str, title: str, status: str | None = None, checkpoint: dict[str, str], confirm: bool = False
) -> dict[str, Any]:
    """Set status and/or checkpoint fields on the uniquely-titled row."""
    root_res = Path(root)
    # s3 (library enforcement, Assignment 4): Write-Policy gate INSIDE the library
    # mutator (fail-closed); the CLI keeps gate-before-lock and passes confirm
    # through. book-scope: agent-book pre-sanctioned, user-book flag-only.
    auth = authorize_write(root_res, confirm=confirm, scope=f"{book}-book")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)
    text, blocks, refusal = _load_blocks(root_res, book)
    if refusal is not None:
        return refusal
    found = _find_block(blocks, title)
    if found is None:
        return {"status": "ERROR", "reason": f"no live row matches title: {title!r}"}
    if isinstance(found, tuple):
        return {"status": "ERROR", "reason": f"ambiguous title {title!r}: rows at lines {list(found)}"}
    idx = blocks.index(found)
    new_block = dict(found)
    new_block["checkpoint"] = dict(found["checkpoint"])
    if status is not None:
        new_block["status"] = STATUS_CHARS[status]
    for key, value in checkpoint.items():
        new_block["checkpoint"][key] = value
    new_text = _rebuild_book(text, blocks, {idx: new_block})
    gated = _write_gated(root_res, book, new_text)
    if gated is not None:
        return gated
    return {
        "status": "OK",
        "book": book,
        "action": "update",
        "line": found["start"] + 1,
        "title": found["title"],
        "status_name": status or CHAR_TO_STATUS[found["status"]],
        **_fragment,
    }


@workspace_lock
def close_entry(root: Path, *, book: str, title: str, resolution: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Flip the uniquely-titled row to done; ``resolution`` fills the ``done``
    checkpoint field when empty (never overwrites recorded history)."""
    root_res = Path(root)
    # s3 (library enforcement, Assignment 4): Write-Policy gate INSIDE the library
    # mutator (fail-closed); the CLI keeps gate-before-lock and passes confirm
    # through. book-scope: agent-book pre-sanctioned, user-book flag-only.
    auth = authorize_write(root_res, confirm=confirm, scope=f"{book}-book")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)
    text, blocks, refusal = _load_blocks(root_res, book)
    if refusal is not None:
        return refusal
    found = _find_block(blocks, title)
    if found is None:
        return {"status": "ERROR", "reason": f"no live row matches title: {title!r}"}
    if isinstance(found, tuple):
        return {"status": "ERROR", "reason": f"ambiguous title {title!r}: rows at lines {list(found)}"}
    idx = blocks.index(found)
    if found["status"] == "x":
        return {"status": "ALREADY_CLOSED", "book": book, "line": found["start"] + 1, "title": found["title"], **_fragment}
    new_block = dict(found)
    new_block["status"] = "x"
    new_block["checkpoint"] = dict(found["checkpoint"])
    if resolution and not new_block["checkpoint"].get("done", "").strip():
        new_block["checkpoint"]["done"] = resolution.strip()
    new_text = _rebuild_book(text, blocks, {idx: new_block})
    gated = _write_gated(root_res, book, new_text)
    if gated is not None:
        return gated
    return {"status": "OK", "book": book, "action": "close", "line": found["start"] + 1, "title": found["title"], **_fragment}


@workspace_lock
def compact_book(root: Path, *, book: str, keep: int = KEEP_CLOSED_LIVE, confirm: bool = False) -> dict[str, Any]:
    """Archive overflow closed rows (oldest-first) to tasks/archive/<YYYY-MM>.md.

    Newest ``keep`` closed rows stay live; open/in-flight rows and their
    checkpoint blocks NEVER archive. The archive is append-only (timestamped
    chunks) and never destructive — everything stays on local disk.
    """
    root_res = Path(root)
    # s3 (library enforcement, Assignment 4): Write-Policy gate INSIDE the library
    # mutator (fail-closed); the CLI keeps gate-before-lock and passes confirm
    # through. book-scope: agent-book pre-sanctioned, user-book flag-only.
    auth = authorize_write(root_res, confirm=confirm, scope=f"{book}-book")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)
    text, blocks, refusal = _load_blocks(root_res, book)
    if refusal is not None:
        return refusal
    done_indices = [idx for idx, b in enumerate(blocks) if b["status"] == "x"]
    overflow = done_indices[: max(0, len(done_indices) - keep)]
    if not overflow:
        return {
            "status": "OK",
            "book": book,
            "action": "compact",
            "kept_closed": len(done_indices),
            "archived": 0,
            "archive_path": None,
            **_fragment,
        }
    replacements = {idx: None for idx in overflow}
    new_text = _rebuild_book(text, blocks, replacements)
    archive = _archive_path(root_res)
    chunk_lines: list[str] = [
        f"## {book} book — compacted {_utc_iso()} ({len(overflow)} rows)\n"
    ]
    for idx in overflow:
        chunk_lines.append("")
        chunk_lines.extend(_render_block(blocks[idx]))
    if archive.is_file():
        existing = archive.read_text(encoding="utf-8")
        archive_text = existing.rstrip("\n") + "\n" + "\n".join(chunk_lines) + "\n"
    else:
        archive_text = (
            "# Task Ledger Archive\n"
            "\n"
            "Append-only compaction output for the task books (local working\n"
            "state — gitignored by design, never pushed). Newest-20-closed stay\n"
            "live; everything else lands here with its original row text.\n"
            + "\n".join(chunk_lines)
            + "\n"
        )
    # Gate BOTH texts BEFORE any write: a hand-edited book could carry a
    # privacy finding in an overflow row that the live rewrite alone would
    # never see — refuse the whole compaction atomically instead.
    for candidate in (new_text, archive_text):
        refusal = _gate_text(candidate)
        if refusal is not None:
            return refusal
    atomic_write_text(_book_path(root_res, book), new_text)
    archive.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(archive, archive_text)
    return {
        "status": "OK",
        "book": book,
        "action": "compact",
        "kept_closed": max(0, len(done_indices) - len(overflow)),
        "archived": len(overflow),
        "archive_path": archive.relative_to(root_res).as_posix(),
        **_fragment,
    }


# -- read path (free — reads are never gated) ------------------------------------


def read_entries(root: Path, *, book: str, status: str | None = None) -> dict[str, Any]:
    text, blocks, refusal = _load_blocks(Path(root), book)
    if refusal is not None:
        return refusal
    rows = []
    for b in blocks:
        if status is not None and CHAR_TO_STATUS[b["status"]] != status:
            continue
        rows.append(
            {
                "line": b["start"] + 1,
                "status": CHAR_TO_STATUS[b["status"]],
                "actor": b["actor"],
                "timestamp": b["timestamp"],
                "title": b["title"],
                "checkpoint": dict(b["checkpoint"]) if b["checkpoint"] else None,
            }
        )
    counts = {"open": 0, "in-flight": 0, "done": 0}
    for b in blocks:
        counts[CHAR_TO_STATUS[b["status"]]] += 1
    return {
        "status": "OK",
        "book": book,
        "rows": rows,
        "counts": {**counts, "total": len(blocks)},
    }


# -- CLI --------------------------------------------------------------------------


def _resolve_book(args: argparse.Namespace) -> str | tuple[int, str]:
    """--user-book implies the user book; an explicit --book agent conflicts.

    ``--book`` stays None when unset so a BARE ``--user-book`` resolves to
    the user book; an explicit ``--book agent`` next to the flag fails closed
    as a usage error (rc 2). The read path carries no ``--user-book`` (reads
    are free); getattr keeps this resolution uniform across parsers.
    """
    book = getattr(args, "book", None)
    if getattr(args, "user_book", False):
        if book not in (None, "user"):
            return 2, "--user-book conflicts with --book agent (the flag implies --book user)"
        return "user"
    return book or "agent"


def _emit(payload: dict[str, Any], *, as_json: bool, rc: int, human: str = "") -> int:
    if as_json:
        print(json.dumps({**payload, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        status = str(payload.get("status", "ERROR"))
        if rc == 0:
            print(human or f"[LEDGER] status={status}")
        else:
            reason = payload.get("reason") or payload.get("error") or status
            sys.stderr.write(f"[{status}] {reason}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="task_ledger",
        description="Validating two-book task ledger for meta-pc-corp attics "
        "(agent book: mandatory tracking; user book: explicit instruction only).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _common(p: argparse.ArgumentParser, *, mutating: bool) -> None:
        p.add_argument("--root", default=None, help="Attic workspace root")
        p.add_argument("--json", action="store_true", help="Emit JSON output")
        p.add_argument(
            "--book", default=None, choices=BOOKS,
            help="Target book (default: agent; --user-book implies user)",
        )
        if mutating:
            p.add_argument(
                "--user-book",
                action="store_true",
                help="Explicit-user-instruction authorization for the user book "
                "(dedicated flag; implies --book user; the ATTIC_ALLOW_WRITE env "
                "override deliberately does NOT apply to the user book)",
            )

    p_add = sub.add_parser("add", help="Append an open row")
    _common(p_add, mutating=True)
    p_add.add_argument("--title", required=True, help="Row title (single line)")
    p_add.add_argument("--actor", default="agent", help="Actor label (no '@' allowed)")

    p_list = sub.add_parser("list", help="List rows (read path — never gated)")
    _common(p_list, mutating=False)
    p_list.add_argument(
        "--status", default=None, choices=tuple(STATUS_CHARS), help="Filter by status"
    )

    p_upd = sub.add_parser("update", help="Set status and/or checkpoint fields")
    _common(p_upd, mutating=True)
    p_upd.add_argument("--title", required=True, help="Exact live-row title (unique)")
    p_upd.add_argument("--status", default=None, choices=tuple(STATUS_CHARS), help="New status")
    p_upd.add_argument("--goal", default=None)
    p_upd.add_argument("--decided", default=None)
    p_upd.add_argument("--done", default=None, help="done checkpoint field")
    p_upd.add_argument("--open", default=None, help="open checkpoint field")
    p_upd.add_argument("--next", default=None, help="next step + executor")

    p_close = sub.add_parser("close", help="Flip a row to done")
    _common(p_close, mutating=True)
    p_close.add_argument("--title", required=True, help="Exact live-row title (unique)")
    p_close.add_argument("--resolution", default=None, help="Fills the done field when empty")

    p_comp = sub.add_parser("compact", help="Archive overflow closed rows (newest-20 stay live)")
    _common(p_comp, mutating=True)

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
            as_json=args.json,
            rc=2,
        )

    book = _resolve_book(args)
    if isinstance(book, tuple):
        return _emit({"status": "ERROR", "reason": book[1]}, as_json=args.json, rc=book[0])

    as_json = bool(args.json)

    # Read path: free (no gate, no lock).
    if args.command == "list":
        result = read_entries(root, book=book, status=args.status)
        status_name = str(result.get("status", "ERROR"))
        if status_name != "OK":
            rc = 1 if status_name in ("MALFORMED_BOOK",) else 2
            return _emit(result, as_json=as_json, rc=rc)
        counts = result["counts"]
        return _emit(
            result,
            as_json=as_json,
            rc=0,
            human=(
                f"[LEDGER] status=OK book={book} rows={len(result['rows'])} "
                f"open={counts['open']} in-flight={counts['in-flight']} done={counts['done']}"
            ),
        )

    # Write path: Write-Policy gate BEFORE lock acquisition (gate-before-lock),
    # then the locked validating library mutator.
    auth = authorize_write(
        root,
        confirm=bool(args.user_book),
        scope=f"{book}-book",
        flag_name="--user-book",
    )
    if not auth["allowed"]:
        return _emit(dict(auth["refusal"]), as_json=as_json, rc=1)
    write_log = write_log_fragment(auth)

    if args.command == "add":
        result = add_entry(root, book=book, title=args.title, actor=args.actor, confirm=bool(args.user_book))
    elif args.command == "update":
        checkpoint = {
            key: value
            for key, value in (
                ("goal", args.goal),
                ("decided", args.decided),
                ("done", args.done),
                ("open", getattr(args, "open")),
                ("next", args.next),
            )
            if value is not None
        }
        if args.status is None and not checkpoint:
            return _emit(
                {"status": "ERROR", "reason": "update requires --status and/or checkpoint fields"},
                as_json=as_json,
                rc=2,
            )
        result = update_entry(root, book=book, title=args.title, status=args.status, checkpoint=checkpoint, confirm=bool(args.user_book))
    elif args.command == "close":
        result = close_entry(root, book=book, title=args.title, resolution=args.resolution, confirm=bool(args.user_book))
    else:  # compact
        result = compact_book(root, book=book, confirm=bool(args.user_book))

    status_name = str(result.get("status", "ERROR"))
    if status_name == "OK" or status_name == "ALREADY_CLOSED":
        rc = 0
        result.update(write_log)
    elif status_name in ("REFUSED_WRITE_POLICY", "PRIVACY_REFUSAL", "MALFORMED_BOOK"):
        rc = 1
    else:
        rc = 2  # usage-fail-closed (unknown/ambiguous title, invalid input)

    human = ""
    if rc == 0:
        human = (
            f"[LEDGER] status={status_name} book={book} action={args.command} "
            f"title={result.get('title', '')!r}"
        )
        if args.command == "compact":
            human = (
                f"[LEDGER] status=OK book={book} action=compact "
                f"kept_closed={result.get('kept_closed')} archived={result.get('archived')} "
                f"archive_path={result.get('archive_path')}"
            )
    return _emit(result, as_json=as_json, rc=rc, human=human)


if __name__ == "__main__":
    sys.exit(main())