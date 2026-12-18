#!/usr/bin/env python3
"""scripts/check_privacy.py — the privacy checker CLI (Assignment 13, Lane P2).

Plan: docs/superpowers/plans/2026-12-17-data-hygiene-privacy.md — section 3
(the locked design decisions) and section 4 Lane P2 (the locked CLI).

Locked CLI: ``--audit-tree [--json]`` scans the tracked files of the working
tree (``git ls-files``); ``--staged [--json]`` scans exactly the content
about to be committed (``git show :<path>``); ``--no-waive`` ignores every
PRIVACY-WAIVE marker (a documentation pass fails on any finding). Exit
codes: 0 clean (REVIEW findings do not block), 1 any BLOCK or any READ
ERROR, 2 usage or environment error. Output blocks ``[PRIVACY_BLOCK]`` /
``[PRIVACY_REVIEW]`` / ``[PRIVACY_INFO]`` / ``[PRIVACY_READ_ERROR]`` with
File / Line / Category / Action (+digest8) — NEVER the matched value: the
checker must not become a leak vector. Binary files are skipped with an
INFO note; a tracked file missing from the working tree is noted too; a
path the index carries but whose content cannot be read is a distinct
FAILING outcome, never a silent skip (packet h-f33867db1673, WS1e). The
waived count is reported as its own summary line (count + files), never
folded into a clean result (WS1c).

The checker never modifies files: read-only git queries and file reads, no
write anywhere in the process. Primary evidence is never auto-rewritten
(plan section 3) — the checker only reports; a writer redacts only what it
is about to write (wave 2).

Zero-dependency: Python 3.10+ stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:  # package context (the tests, the repo root on sys.path)
    from scripts._privacy import classify
except ImportError:  # run as a script: sys.path[0] is scripts/
    from _privacy import classify

# The Action column of a finding: what the WRITER policy of plan section 3
# would do with this content at write time (secrets refuse, identifiers
# redact) or what a human owes (REVIEW).
ACTION_BY_CATEGORY: Dict[str, str] = {
    "PRIVATE_KEY": "REFUSE-WRITE",
    "CREDENTIAL": "REFUSE-WRITE",
    "LOCAL_USER_PATH": "REDACT-TO-PLACEHOLDER",
    "LOCAL_TEMP_PATH": "REDACT-TO-PLACEHOLDER",
    "UNC_PATH": "REDACT-TO-PLACEHOLDER",
    "SESSION_ID": "REDACT-TO-PLACEHOLDER",
    "INTERNAL_IP": "REDACT-TO-PLACEHOLDER",
    "INTERNAL_DNS": "REDACT-TO-PLACEHOLDER",
    "DOMAIN_ACCOUNT": "REDACT-TO-PLACEHOLDER",
    "HOSTNAME": "REDACT-TO-PLACEHOLDER",
    "EMAIL": "REVIEW-HUMAN",
}

_BINARY_SNIFF_BYTES = 8192

# Lane P2b (packet h-49de78a7a3db): the inline waiver marker. A finding whose
# line carries 'PRIVACY-WAIVE: <CATEGORY>' for its OWN category downgrades to
# INFO with the waiver noted; a wrong-category marker still blocks; a marker
# without a finding is inert. The marker governs fixture data only — it never
# weakens a detection pattern (the test-emasculation invariant).
# Packet h-f33867db1673 (WS1b): the marker counts ONLY inside the
# fixture-synthetic predicate below; outside it a marker never downgrades —
# the finding keeps its own severity (a BLOCK keeps rc 1), never INFO.
_WAIVE_RE = re.compile(r"PRIVACY-WAIVE:\s*([A-Z][A-Z0-9_-]*)")

_FIXTURE_PREFIX = "tests/"


def _is_fixture_synthetic(rel: str) -> bool:
    """True when ``rel`` names a fixture-synthetic file — the waiver
    predicate (packet h-f33867db1673, WS1b). Adopted with evidence: every
    marker in the real tree lived under tests/ (the seven test modules),
    and the docs/plan markers were neutralized to portable form in the same
    packet, so tests/-only is exactly the fixture inventory — no extension
    list was needed. Git paths are POSIX; the backslash fold is
    belt-and-braces for Windows callers."""
    return rel.replace("\\", "/").startswith(_FIXTURE_PREFIX)


def _is_binary(data: bytes) -> bool:
    """A NUL in the first sniff window or a failed UTF-8 decode: binary."""
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _git(root: Path, *args: str) -> Optional[bytes]:
    """One read-only git query; None on any failure (the caller fails closed)."""
    try:
        res = subprocess.run(
            ["git", *args], cwd=str(root), capture_output=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def _toplevel() -> Optional[Path]:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return Path(res.stdout.decode("utf-8", "replace").strip())


def _list_files(root: Path, staged: bool) -> Optional[List[str]]:
    """The file list of the mode: tracked files, or exactly the staged ones."""
    args = (
        "-c", "core.quotepath=false",
        "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR",
    ) if staged else (
        "-c", "core.quotepath=false", "ls-files", "-z",
    )
    out = _git(root, *args)
    if out is None:
        return None
    return [p.decode("utf-8", "replace") for p in out.split(b"\x00") if p]


def _read_content(
    root: Path, rel: str, staged: bool
) -> Tuple[Optional[bytes], Optional[str]]:
    """(data, skip_reason) — exactly one of the two is set.

    The skip reasons MISSING and BINARY are legitimate skips. A READ ERROR
    is a distinct FAILING outcome, never a silent skip (packet
    h-f33867db1673, WS1e): a staged path the index carries but whose
    content cannot be read (corrupt or missing object), or a worktree file
    that exists but cannot be read, comes back as READ-ERROR/UNREADABLE and
    fails the run with the file named.
    """
    if staged:
        listed = _git(root, "ls-files", "--stage", "--", rel)
        data = _git(root, "show", ":" + rel)
        if data is None:
            if listed is None or listed:
                # git failed on the path, or the index carries it while the
                # content cannot be read: fail closed.
                return None, "READ-ERROR"
            return None, "MISSING"  # the index does not carry the path
        return data, None
    path = root / rel
    if not path.is_file():
        return None, "MISSING"
    try:
        return path.read_bytes(), None
    except OSError:
        return None, "UNREADABLE"


def _scan(
    root: Path, files: List[str], staged: bool, no_waive: bool = False
) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    read_errors: List[Dict[str, str]] = []
    waived_files: List[str] = []
    scanned = 0
    for rel in files:
        data, reason = _read_content(root, rel, staged)
        if data is None:
            if reason in ("READ-ERROR", "UNREADABLE"):
                # A read error is a distinct FAILING outcome, never a silent
                # skip (packet h-f33867db1673, WS1e).
                read_errors.append({"file": rel})
                continue
            skipped.append({"file": rel, "reason": reason or "MISSING"})
            continue
        if _is_binary(data):
            skipped.append({"file": rel, "reason": "BINARY"})
            continue
        scanned += 1
        text = data.decode("utf-8")
        lines = text.splitlines()
        for f in classify(text):
            waived = False
            if not no_waive:
                waived_cats = (
                    set(_WAIVE_RE.findall(lines[f.line - 1]))
                    if 0 < f.line <= len(lines)
                    else set()
                )
                waived = f.category in waived_cats and _is_fixture_synthetic(rel)
            entry = {
                "file": rel,
                "line": f.line,
                "category": f.category,
                "severity": "INFO" if waived else f.severity,
                "action": (
                    "WAIVED-INLINE" if waived
                    else ACTION_BY_CATEGORY.get(f.category, "REVIEW-HUMAN")
                ),
                "digest8": f.digest8,
            }
            if waived:
                entry["waived"] = True
                waived_files.append(rel)
            findings.append(entry)
    return {
        "findings": findings,
        "skipped": skipped,
        "read_errors": read_errors,
        "waived_count": sum(1 for f in findings if f.get("waived")),
        "waived_files": sorted(set(waived_files)),
        "scanned": scanned,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_privacy",
        description=(
            "Privacy checker: reports BLOCK/REVIEW/INFO findings with no "
            "matched value; never modifies files."
        ),
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--audit-tree", action="store_true",
        help="scan the tracked files of the working tree (git ls-files)",
    )
    group.add_argument(
        "--staged", action="store_true",
        help="scan exactly the staged content (git show :<path>)",
    )
    parser.add_argument(
        "--json", action="store_true", help="one JSON object on stdout",
    )
    parser.add_argument(
        "--no-waive", action="store_true",
        help="ignore every PRIVACY-WAIVE marker (a documentation pass: any "
             "finding fails, whatever the marker says)",
    )
    args = parser.parse_args(argv)

    # The report carries file names and categories of every script locale;
    # force UTF-8 so a Windows console codepage cannot corrupt or crash it.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = _toplevel()
    if root is None:
        sys.stderr.write(
            "[PRIVACY-ERROR] not inside a git repository "
            "(or git is unavailable) - nothing was scanned\n"
        )
        return 2
    staged = bool(args.staged)
    mode = "staged" if staged else "audit-tree"
    files = _list_files(root, staged)
    if files is None:
        sys.stderr.write(
            f"[PRIVACY-ERROR] cannot list files for {mode} mode - "
            "nothing was scanned\n"
        )
        return 2

    report = _scan(root, files, staged, no_waive=bool(args.no_waive))
    findings = report["findings"]
    blocks = sum(1 for f in findings if f["severity"] == "BLOCK")
    reviews = sum(1 for f in findings if f["severity"] == "REVIEW")
    read_errors = report["read_errors"]
    verdict = (
        "READ-ERROR" if read_errors
        else ("BLOCK" if blocks else ("REVIEW" if reviews else "CLEAN"))
    )
    rc = 1 if (blocks or read_errors) else 0

    if args.json:
        print(json.dumps({
            "mode": mode,
            "files_scanned": report["scanned"],
            "files_skipped": len(report["skipped"]),
            "findings": findings,
            "skipped": report["skipped"],
            "read_errors": read_errors,
            "counts": {"BLOCK": blocks, "REVIEW": reviews},
            "waived_count": report["waived_count"],
            "waived_files": report["waived_files"],
            "verdict": verdict,
            "rc": rc,
        }, indent=2, ensure_ascii=False))
        return rc

    for entry in report["skipped"]:
        reason = entry["reason"]
        print(
            f"[PRIVACY_INFO] File: {entry['file']} | Category: {reason} "
            f"| Action: SKIPPED-{reason}"
        )
    for entry in read_errors:
        print(
            f"[PRIVACY_READ_ERROR] File: {entry['file']} "
            f"| Category: READ-ERROR | Action: FAIL-CLOSED-READ-ERROR"
        )
    for f in findings:
        if f["severity"] == "BLOCK":
            tag = "PRIVACY_BLOCK"
        elif f["severity"] == "REVIEW":
            tag = "PRIVACY_REVIEW"
        else:
            tag = "PRIVACY_INFO"
        print(
            f"[{tag}] File: {f['file']} | Line: {f['line']} "
            f"| Category: {f['category']} | Action: {f['action']} "
            f"| digest8: {f['digest8']}"
        )
    # The waived count is its own summary line (count + files), never folded
    # into a clean result (packet h-f33867db1673, WS1c) — printed even when
    # the verdict is CLEAN.
    waived_count = report["waived_count"]
    if waived_count:
        print(
            f"[PRIVACY_INFO] Waived: {waived_count} finding(s) across "
            f"{len(report['waived_files'])} fixture file(s): "
            + ", ".join(report["waived_files"])
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())