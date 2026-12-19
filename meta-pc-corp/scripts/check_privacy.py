#!/usr/bin/env python3
"""Multi-profile privacy checker CLI for meta-pc-corp (corp-attic / portable-export / hive-push).

Audit modes (Step 15, backlog §5 semantics):
- ``--path``: explicit file/directory target (walks dirs, skips .git/workspace/.superpowers).
- ``--audit-tree``: git-tracked files at a repo root; WALK fallback elsewhere
  (walk ignores .gitignore entirely). ``--include-untracked`` extends tracked
  mode with untracked files NOT covered by .gitignore
  (``git ls-files --others --exclude-standard``) for pre-export/publish sweeps;
  it is a documented no-op in walk mode (walk already covers those files).
- ``--staged``: staged git content.

``--export-verification`` is the FINAL EXPORT GATE posture: PRIVACY-WAIVE
markers are ignored (waivers are for repo-internal audits only) and REVIEW
findings are treated as BLOCK (stricter posture for external transmission).

v1.2 §D (s4) — ``hive-push`` is the push-stage second filter: the refusal
set BLOCKs like corp-attic, business context is ALLOWED, REVIEW tiers never
block, PRIVACY-WAIVE markers are auto-ignored (external transmission), and
push-scope path exclusions (``tasks/``, ``tools/drafts/``, ``inbox/``,
``archive/inbox/``, ``personalization/``) REFUSE the scan VISIBLY
(``REFUSED_PUSH_SCOPE``, rc=1, paths listed — never content) instead of
silently skipping. Gate postures are profile-scoped: combining
``--export-verification`` with ``hive-push`` fails closed (rc=2).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import normalize_relpath
    from scripts._privacy import PROFILES, SECRET_CATEGORIES, classify
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import normalize_relpath
    from scripts._privacy import PROFILES, SECRET_CATEGORIES, classify

_BINARY_SNIFF_BYTES = 8192
_WAIVE_RE = re.compile(r"PRIVACY-WAIVE:\s*([A-Z][A-Z0-9_-]*)")
_WALK_SKIP_DIRS = frozenset({".git", "workspace", ".superpowers", "__pycache__"})

#: v1.2 §D (s4): push-scope path exclusions — content under these prefixes
#: NEVER leaves in a hive-push scan (task books, unpromoted drafts, inbox
#: captures, personalization). Fail-closed bias: presence in the scanned set
#: REFUSES the push scan visibly (``REFUSED_PUSH_SCOPE``), never a silent
#: skip. Component-precise matching: ``archive/other.md`` is NOT ``archive/inbox``.
PUSH_EXCLUDED_PREFIXES = (
    "tasks",
    "tools/drafts",
    "inbox",
    "archive/inbox",
    "personalization",
)


def _is_push_excluded(rel: str) -> bool:
    """Component-precise push-scope prefix match on a relative path."""
    parts = rel.replace("\\", "/").split("/")
    return any(
        parts[: len(prefix.split("/"))] == prefix.split("/")
        for prefix in PUSH_EXCLUDED_PREFIXES
    )


def _is_binary(data: bytes) -> bool:
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _git(root: Path, *args: str) -> bytes | None:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def _is_git_repo(root: Path) -> bool:
    out = _git(root, "rev-parse", "--show-toplevel")
    if out is None:
        return False
    try:
        top = Path(out.decode("utf-8", "replace").strip()).resolve()
        return top == root.resolve()
    except OSError:
        return False


def _list_git_files(root: Path, staged: bool) -> list[str] | None:
    args = (
        ("-c", "core.quotepath=false", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
        if staged
        else ("-c", "core.quotepath=false", "ls-files", "-z")
    )
    out = _git(root, *args)
    if out is None:
        return None
    return [p.decode("utf-8", "replace") for p in out.split(b"\x00") if p]


def _list_untracked_not_ignored(root: Path) -> list[str] | None:
    """Untracked files NOT covered by .gitignore (``--exclude-standard``).

    Complements tracked mode for pre-export/publish sweeps; distinct from walk
    mode, which ignores .gitignore entirely. Returns None when git fails
    (callers fail closed).
    """
    out = _git(
        root, "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard", "-z"
    )
    if out is None:
        return None
    return [p.decode("utf-8", "replace") for p in out.split(b"\x00") if p]


def _walk_workspace(root: Path, skip_dirs: frozenset[str] = _WALK_SKIP_DIRS) -> list[str]:
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            files.append(normalize_relpath(full, root))
    return files


def _resolve_display_path(target: Path, root: Path) -> str:
    try:
        return normalize_relpath(target, root)
    except ValueError:
        return target.resolve().as_posix()


def _scan_targets(
    targets: list[tuple[str, bytes | None, str | None]],
    *,
    profile: str,
    ignore_waivers: bool = False,
    escalate_review: bool = False,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    scanned = 0

    for rel, data, err_reason in targets:
        if data is None:
            skipped.append({"file": rel, "reason": err_reason or "MISSING"})
            continue
        if _is_binary(data):
            skipped.append({"file": rel, "reason": "BINARY"})
            continue
        scanned += 1
        text = data.decode("utf-8")
        lines = text.splitlines()
        for f in classify(text, profile=profile):
            # Waiver demotion is a repo-internal audit feature; the export gate
            # (--export-verification) disables it so markers never mask findings.
            waived_cats = (
                set()
                if ignore_waivers
                else (
                    set(_WAIVE_RE.findall(lines[f.line - 1]))
                    if 0 < f.line <= len(lines)
                    else set()
                )
            )
            waived = (f.category in waived_cats) and (f.category not in SECRET_CATEGORIES)
            severity = "INFO" if waived else f.severity
            action = "WAIVED-INLINE" if waived else f.action
            if escalate_review and severity == "REVIEW":
                # Final export verification (backlog §5): REVIEW is blocking for
                # external transmission. With ignore_waivers set, no INFO can
                # arise here, so no waived finding escapes the escalation.
                severity = "BLOCK"
            entry: dict[str, Any] = {
                "file": rel,
                "line": f.line,
                "column": f.column,
                "category": f.category,
                "severity": severity,
                "action": action,
                "digest8": f.digest8,
            }
            if waived:
                entry["waived"] = True
            findings.append(entry)

    return {"findings": findings, "skipped": skipped, "scanned_files": scanned}


def _read_file_bytes(path: Path) -> tuple[bytes | None, str | None]:
    if not path.is_file():
        return None, "MISSING"
    try:
        return path.read_bytes(), None
    except OSError:
        return None, "UNREADABLE"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_privacy",
        description="Multi-profile privacy checker (never echoes matched secrets).",
    )
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="corp-attic",
        help="Privacy profile (default: corp-attic)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Workspace or repository root directory (default: cwd)",
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--path", help="Scan a specific file or directory")
    mode_group.add_argument(
        "--audit-tree",
        action="store_true",
        help="Scan git-tracked files or walk workspace skipping .git/, workspace/, .superpowers/",
    )
    mode_group.add_argument(
        "--staged",
        action="store_true",
        help="Scan staged git content (git show :<path>)",
    )
    parser.add_argument(
        "--export-verification",
        action="store_true",
        help=(
            "Final export gate posture: ignore PRIVACY-WAIVE markers and treat "
            "REVIEW findings as BLOCK (rc=1). Waivers are for repo-internal audits "
            "only. Profile-scoped: refused with --profile hive-push (rc=2) — "
            "hive-push REVIEW findings never block."
        ),
    )
    parser.add_argument(
        "--include-untracked",
        action="store_true",
        help=(
            "With --audit-tree in a git repo: also scan untracked files NOT covered "
            "by .gitignore (git ls-files --others --exclude-standard) before "
            "export/publish. Walk mode (non-git root) ignores .gitignore entirely "
            "and already covers those files, so the flag is a documented no-op there."
        ),
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.export_verification and args.profile == "hive-push":
        sys.stderr.write(
            "[PRIVACY-ERROR] --export-verification is the portable-export "
            "final-gate posture; gate modes are profile-scoped — hive-push "
            "REVIEW findings never block (spec §4.3). Remove the flag.\n"
        )
        return 2

    root = Path(args.root).resolve() if args.root else Path.cwd().resolve()
    if not root.exists():
        sys.stderr.write(f"[PRIVACY-ERROR] root does not exist: {root}\n")
        return 2

    targets: list[tuple[str, bytes | None, str | None]] = []
    audit_mode = "path"

    if args.staged:
        audit_mode = "staged"
        if not _is_git_repo(root):
            sys.stderr.write(
                "[PRIVACY-ERROR] --staged requires a git repository root\n"
            )
            return 2
        files = _list_git_files(root, staged=True)
        if files is None:
            sys.stderr.write("[PRIVACY-ERROR] cannot list staged git files\n")
            return 2
        for rel in files:
            data = _git(root, "show", ":" + rel)
            targets.append((rel, data, "MISSING" if data is None else None))

    elif args.audit_tree:
        if _is_git_repo(root):
            files = _list_git_files(root, staged=False)
            if files is None:
                sys.stderr.write("[PRIVACY-ERROR] cannot list tracked git files\n")
                return 2
            audit_mode = "tracked"
            if args.include_untracked:
                untracked = _list_untracked_not_ignored(root)
                if untracked is None:
                    sys.stderr.write("[PRIVACY-ERROR] cannot list untracked git files\n")
                    return 2
                known = set(files)
                files = files + [f for f in untracked if f not in known]
                audit_mode = "tracked+untracked"
        else:
            # Walk fallback: ignores .gitignore entirely; --include-untracked is a
            # documented no-op here (walk already covers untracked files).
            files = _walk_workspace(root)
            audit_mode = "walk"
        for rel in files:
            data, err = _read_file_bytes(root / rel)
            targets.append((rel, data, err))

    else:
        raw_target = Path(args.path)
        target = raw_target if raw_target.is_absolute() else (root / raw_target)
        target = target.resolve()
        if not target.exists():
            sys.stderr.write(f"[PRIVACY-ERROR] path does not exist: {args.path}\n")
            return 2
        if target.is_file():
            data, err = _read_file_bytes(target)
            targets.append((_resolve_display_path(target, root), data, err))
        elif target.is_dir():
            for rel in _walk_workspace(
                target, skip_dirs=frozenset({".git", "__pycache__", ".superpowers"})
            ):
                full = target / rel
                data, err = _read_file_bytes(full)
                targets.append((_resolve_display_path(full, root), data, err))
        else:
            sys.stderr.write(f"[PRIVACY-ERROR] unsupported path type: {args.path}\n")
            return 2

    # -- v1.2 §D (s4): hive-push push-scope exclusions -----------------------
    # Fail-closed VISIBLE refusal: drafts/books/personalization in the scanned
    # set mean pushed-set construction is wrong — the report names the PATHS,
    # never the content. Waivers are repo-internal: hive-push (external
    # transmission) auto-ignores them (below).
    push_exclusions: list[str] | None = None
    if args.profile == "hive-push":
        push_exclusions = list(PUSH_EXCLUDED_PREFIXES)
        excluded = sorted(rel for rel, _data, _err in targets if _is_push_excluded(rel))
        if excluded:
            refusal: dict[str, Any] = {
                "status": "REFUSED_PUSH_SCOPE",
                "profile": args.profile,
                "scanned_files": 0,
                "findings": [],
                "skipped": [],
                "excluded_paths": excluded,
                "push_exclusions": push_exclusions,
                "counts": {"BLOCK": 0, "REVIEW": 0},
                "audit_mode": audit_mode,
                "export_verification": bool(args.export_verification),
                "include_untracked": bool(args.include_untracked),
                "rc": 1,
            }
            if args.json:
                print(json.dumps(refusal, indent=2, ensure_ascii=False))
            else:
                print(
                    f"[PRIVACY_REFUSED_PUSH_SCOPE] {len(excluded)} push-scope "
                    "path(s) in the scanned set — task books, drafts, inbox "
                    "captures and personalization content NEVER leaves in a "
                    "push:"
                )
                for rel in excluded:
                    print(f"[PRIVACY_INFO] Excluded: {rel}")
            return 1

    report = _scan_targets(
        targets,
        profile=args.profile,
        ignore_waivers=bool(args.export_verification) or args.profile == "hive-push",
        escalate_review=bool(args.export_verification),
    )
    findings = report["findings"]
    blocks = sum(1 for f in findings if f["severity"] == "BLOCK")
    reviews = sum(1 for f in findings if f["severity"] == "REVIEW")
    status = "BLOCK" if blocks else ("REVIEW" if reviews else "CLEAN")
    rc = 1 if blocks else 0

    if args.json:
        json_payload: dict[str, Any] = {
            "status": status,
            "profile": args.profile,
            "scanned_files": report["scanned_files"],
            "findings": findings,
            "skipped": report["skipped"],
            "counts": {"BLOCK": blocks, "REVIEW": reviews},
            "audit_mode": audit_mode,
            "export_verification": bool(args.export_verification),
            "include_untracked": bool(args.include_untracked),
            "rc": rc,
        }
        if push_exclusions is not None:
            # Self-describing exclusion declaration in every hive-push report.
            json_payload["push_exclusions"] = push_exclusions
        print(json.dumps(json_payload, indent=2, ensure_ascii=False))
        return rc

    for entry in report["skipped"]:
        reason = entry["reason"]
        print(
            f"[PRIVACY_INFO] File: {entry['file']} | Category: {reason} "
            f"| Action: SKIPPED-{reason}"
        )
    for f in findings:
        tag = (
            "PRIVACY_BLOCK"
            if f["severity"] == "BLOCK"
            else ("PRIVACY_REVIEW" if f["severity"] == "REVIEW" else "PRIVACY_INFO")
        )
        print(
            f"[{tag}] File: {f['file']} | Line: {f['line']} "
            f"| Category: {f['category']} | Action: {f['action']} "
            f"| digest8: {f['digest8']}"
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
