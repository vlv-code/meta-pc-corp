#!/usr/bin/env python3
"""Multi-profile privacy checker CLI for meta-pc-corp (corp-attic / portable-export / hive-push).

Audit modes (Step 15, backlog §5 semantics):
- ``--path``: explicit file/directory target (walks dirs, skips .git/workspace/.superpowers).
- ``--audit-tree``: git-tracked files at a repo root; WALK fallback elsewhere
  (walk ignores .gitignore entirely). ``--include-untracked`` extends tracked
  mode with untracked files NOT covered by .gitignore
  (``git ls-files --others --exclude-standard``) for pre-export/publish sweeps;
  it is a documented no-op in walk mode (walk already covers those files).
  A19 T1.2(b): tracked mode additionally reports ``dirty_tracked_files`` in
  the JSON payload — the count of tracked paths whose worktree differs from
  HEAD (staged + unstaged + deleted). Informational honesty signal only:
  never a verdict input (zero verdict change); strict to ``--audit-tree``
  tracked mode (the sweep lane and the walk fallback keep their exact
  shapes); omitted when git cannot answer (e.g. no HEAD yet).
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

v1.3 Wave C / C1-H1 (packet h-adb0d5607abe) — ``--push-verdict``: the
git-mode push-verdict lane. Judges what a push would actually publish over
the COMMIT RANGE (git objects via plumbing — never the worktree, so the
disk-read BLOCK→CLEAN flip is dead here): transfer-range enumeration (first
push = full history), per-revision blob reads with R2 rename both-paths
scanning, R4 commit-message scanning (no override), R5 binary refusal, the
G5 allowlist composition (per-file blob-hash map; unknown paths REFUSE), and
the G3 sealed verdict artifact (R3: ``.attic/runtime/``) with push-time
re-judgment (``--recheck`` + ``--expect``: seal / pin / composition /
push-gate). The local-audit modes keep their disk-read semantics UNCHANGED —
this lane is additive. Full contract: the verdict-lane section below.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import normalize_relpath
    from scripts._privacy import PROFILES, REFUSE_CATEGORIES, classify
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import normalize_relpath
    from scripts._privacy import PROFILES, REFUSE_CATEGORIES, classify

_BINARY_SNIFF_BYTES = 8192
_WAIVE_RE = re.compile(r"PRIVACY-WAIVE:\s*([A-Z][A-Z0-9_-]*)")
_WALK_SKIP_DIRS = frozenset({".git", "workspace", ".superpowers", "__pycache__"})

# Field-test hygiene (W1/W4): caches, backups, and unscanned binaries inside
# content trees can embed personal paths, admin accounts, or private keys even
# when text-only scans report BLOCK=0. Detected explicitly and surfaced via
# ``unverified_artifacts`` + ``sanitization_complete`` (and gated under
# ``--strict-artifacts``).
_ARTIFACT_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
_ARTIFACT_CACHE_EXTS = frozenset({".pyc", ".pyo"})
_ARTIFACT_BACKUP_RE = re.compile(r"(?:\.bak(?:[.-].*)?|\.orig|\.rej|\.swp|\.swo|\.tmp|~)$", re.IGNORECASE)
_CONTENT_HYGIENE_ROOTS = (
    "tools/drafts",
    "tools/scripts",
    "tools/utilities",
    "inbox",
    "knowledge",
    "workflows",
)


def classify_unverified_artifact(rel: str) -> tuple[str, str] | None:
    """Return ``(category, reason)`` if ``rel`` is a cache or backup artifact."""
    norm = rel.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return None
    name = parts[-1]
    low = name.lower()
    if any(p in _ARTIFACT_CACHE_DIRS for p in parts[:-1]) or any(low.endswith(ext) for ext in _ARTIFACT_CACHE_EXTS):
        return (
            "CACHE_ARTIFACT",
            "compiled cache artifact (__pycache__/*.pyc) may embed personal paths or usernames",
        )
    if _ARTIFACT_BACKUP_RE.search(name):
        return (
            "BACKUP_ARTIFACT",
            "backup/temp artifact (.bak-*/.orig/.swp/.tmp) may retain unsanitized originals",
        )
    return None


def detect_unverified_artifacts(
    root: Path,
    *,
    target_path: Path | None = None,
    skipped: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Collect cache, backup, and unscanned binary artifacts for honest hygiene reporting."""
    found: dict[str, dict[str, str]] = {}

    def _scan_dir_for_artifacts(base_dir: Path) -> None:
        if not base_dir.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(base_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in (".git", ".superpowers"))
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel = _resolve_display_path(full, root)
                art = classify_unverified_artifact(rel)
                if art is not None:
                    cat, reason = art
                    found[rel] = {"file": rel, "category": cat, "reason": reason}

    if target_path is not None:
        if target_path.is_file():
            rel = _resolve_display_path(target_path, root)
            art = classify_unverified_artifact(rel)
            if art is not None:
                found[rel] = {"file": rel, "category": art[0], "reason": art[1]}
        elif target_path.is_dir():
            _scan_dir_for_artifacts(target_path)
    else:
        for sub in _CONTENT_HYGIENE_ROOTS:
            _scan_dir_for_artifacts(root.joinpath(*sub.split("/")))

    for entry in skipped or []:
        if entry.get("reason") == "BINARY":
            rel = str(entry.get("file", ""))
            if rel and rel not in found:
                found[rel] = {
                    "file": rel,
                    "category": "BINARY_UNSCANNED",
                    "reason": "binary file skipped by text scanner — verify/exclude before claiming full sanitization",
                }

    return [found[k] for k in sorted(found)]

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


def _count_dirty_tracked(root: Path) -> int | None:
    """Tracked paths whose worktree content differs from HEAD (staged + unstaged).

    A19 T1.2(b): the dirt-aware honesty signal of tracked mode. The audit
    judges the WORKTREE bytes of the tracked set; this count tells the
    reader how much of that set the worktree has moved since HEAD — the
    flip class where a verdict reads as commit-representative while the
    tree carries uncommitted edits. Informational only: never a verdict
    input, and None (JSON key omitted) when git cannot answer (e.g. no
    HEAD yet). ``git diff --name-only`` covers staged and unstaged changes
    and deletions of tracked paths; untracked files are not tracked paths
    and never count.
    """
    out = _git(root, "-c", "core.quotepath=false", "diff", "--name-only", "-z", "HEAD")
    if out is None:
        return None
    return len([p for p in out.split(b"\x00") if p])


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
            # v1.4 A11 C1 (operator word «Верифицировать остаток + фикс C1»,
            # release h-86ed7b5f3d32 §1; audit finding C1): the inline-waiver
            # guard exempts the FULL refusal set — PRIVATE_PII ∈ REFUSE_CATEGORIES
            # is never demotable (the SECRET_CATEGORIES-only guard let a marked
            # PRIVATE_PII line downgrade to INFO WAIVED-INLINE in both internal
            # profiles). REVIEW-tier categories stay waivable (baseline pin:
            # test_c1_review_tier_stays_waivable_in_internal_profiles).
            waived = (f.category in waived_cats) and (f.category not in REFUSE_CATEGORIES)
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


# ---------------------------------------------------------------------------
# v1.3 Wave C / C1-H1 (packet h-adb0d5607abe) — git-mode push-verdict lane
# ---------------------------------------------------------------------------
#
# The lane answers "what would this push actually publish?" over the COMMIT
# RANGE (git objects read through plumbing), never the worktree:
#
# - G1 transfer range: ``rev-list <tracking>..<ref>``; the FIRST push judges
#   the FULL history (``rev-list <ref>``). Per-commit ``--name-status -M``
#   enumeration → per-revision blob reads. R2 rename ambiguity scans BOTH the
#   old and the new path (fail-closed). Later-deleted files are covered —
#   the range commits carry the pre-deletion blobs (auditor fact 2).
# - G2 content judgment: ``git cat-file blob`` raw bytes, NEVER the worktree
#   (auditor fact 1: the disk-read BLOCK→CLEAN flip is DEAD in this lane).
#   R4: commit messages (``%B`` of every range commit) are scanned under the
#   same profile — a message BLOCK refuses with NO override path.
# - R5: binary blobs in range REFUSE in verdict mode (the local-audit
#   BINARY-skip semantics are LOCAL-AUDIT only, never a push verdict).
# - G3 sealed verdict artifact (R3: ``.attic/runtime/`` — gitignored
#   transient; the artifact carries PATHS and blob hashes, never content):
#   canonical-JSON hash + remote / source ref / commit_sha pin / composition
#   map / rules version / created_at. Push-time re-judgment (``--recheck`` +
#   ``--expect`` hash handoff): seal verify → expect match → pin re-resolve
#   (moved ref → refusal, re-plan, NEVER silent re-pin) → composition
#   re-hash (drift → re-plan) → push-gate re-run. ``REFUSED_UNKNOWN_COMPOSITION``
#   is the fail-closed default (auditor fact 4: a verdict of nothing is never
#   CLEAN). Artifacts are sealed ONLY for ALLOWED verdicts.
# - G5 explicit publication composition: allowlist = base prefixes
#   (experience/, knowledge/, workflows/, tools/ non-drafts) + operator-
#   declared ``--allow`` additions; push-excluded prefixes are NEVER
#   admissible; unknown-path default = REFUSE. The verdict carries the
#   per-file blob map (sha256 of blob bytes — the content binding).
# - R8: later pushes rely on remote-tracking refs — unresolved/stale tracking
#   without fetch → REFUSE (fail-closed). This tool performs NO network and
#   NO fetch/push — git plumbing reads only (rev-list / log / rev-parse /
#   cat-file / remote get-url). Merge commits inside the range refuse (linear
#   per-commit enumeration cannot judge two-sided content — disclosed limit).
#
# Local-audit modes (``--path`` / ``--audit-tree`` / ``--staged``) keep their
# disk-read semantics UNCHANGED — this lane is additive (scope boundary).

#: v1.3 G5 — publication base prefixes: the allowlisted roots a hive-push may
#: carry WITHOUT an operator declaration (``tools/`` non-drafts: the
#: push-excluded ``tools/drafts`` prefix always wins). Operator-declared
#: additions arrive via ``--allow``; push-excluded prefixes are NEVER
#: admissible (G4 backstop, fail-closed).
PUBLICATION_BASE_PREFIXES = ("experience", "knowledge", "workflows", "tools")

#: v1.4 (A24 #1) — rules version sealed into every push-verdict artifact AND
#: VALIDATED at recheck: an artifact sealed under a superseded version refuses
#: (re-plan); 1.3 -> 1.4 = the actual-destination semantics (push-URL-aware
#: resolver at plan creation + destination/policy re-match at recheck).
PUSH_VERDICT_RULES_VERSION = "1.4"

_SHA_RE = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")


def _verdict_sha(root: Path, *args: str) -> str | None:
    """Plumbing read returning stripped stdout text, or None on ANY git
    failure (fail-closed: the verdict lane cannot judge through a broken read)."""
    out = _git(root, *args)
    if out is None:
        return None
    return out.decode("utf-8", "replace").strip()


def _verdict_destination(root: Path, remote: str) -> tuple[str | None, str | None]:
    """A24 auditor finding #1 (v1.4 HANDOFF.ru.md §1): the ACTUAL push
    destination resolver — ONE read shared by plan creation AND recheck. The
    push URL wins when the remote carries one (`git remote set-url --push`
    semantics via plumbing config reads); otherwise the fetch URL. Returns
    ``(url, error)`` — exactly one is None: an absent remote or an AMBIGUOUS
    destination (several push URLs, or several fetch URLs with no push URL)
    is an error; the lane fails closed because a push verdict may never judge
    an unknown destination. The old fetch-URL-only read (`remote get-url`)
    could seal a destination the push would never travel."""

    def _configured(key: str) -> list[str]:
        out = _verdict_sha(root, "config", "--get-all", key)
        if not out:
            return []
        return [line.strip() for line in out.splitlines() if line.strip()]

    push_urls = _configured(f"remote.{remote}.pushurl")
    if push_urls:
        if len(push_urls) > 1:
            return None, (
                f"remote '{remote}' carries multiple push URLs — the actual "
                "push destination is ambiguous; fail-closed"
            )
        return push_urls[0], None
    fetch_urls = _configured(f"remote.{remote}.url")
    if not fetch_urls:
        return None, (
            f"remote '{remote}' is not configured (or carries no URL) — the "
            "push destination is unverifiable; fail-closed"
        )
    if len(fetch_urls) > 1:
        return None, (
            f"remote '{remote}' carries multiple fetch URLs and no push URL — "
            "the actual push destination is ambiguous; fail-closed"
        )
    return fetch_urls[0], None


def _verdict_rc(status: str) -> int:
    if status in ("ALLOWED", "PUSH_ALLOWED"):
        return 0
    if status == "BLOCK" or status.startswith("REFUSED_"):
        return 1
    return 2


def _verdict_emit(payload: dict[str, Any], *, as_json: bool) -> int:
    """Render a verdict payload (JSON or honest text) and map status → rc."""
    status = str(payload.get("status", "ERROR"))
    rc = _verdict_rc(status)
    payload["rc"] = rc
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return rc
    reason = payload.get("reason") or payload.get("error") or ""
    if status in ("ALLOWED", "PUSH_ALLOWED"):
        print(f"[PRIVACY_{status}] {reason}")
        if payload.get("verdict_path"):
            print(
                f"[PRIVACY_INFO] verdict artifact: {payload['verdict_path']} "
                f"(hash {payload.get('verdict_hash')})"
            )
    elif status == "BLOCK":
        print(f"[PRIVACY_BLOCK] push verdict: {reason}")
        for f in payload.get("findings") or []:
            print(
                f"[PRIVACY_BLOCK] File: {f['file']} | Line: {f['line']} "
                f"| Category: {f['category']} | digest8: {f['digest8']}"
            )
        for f in payload.get("message_findings") or []:
            print(
                f"[PRIVACY_BLOCK] Commit message: {f['file']} | Line: {f['line']} "
                f"| Category: {f['category']} | digest8: {f['digest8']}"
            )
    else:
        print(f"[PRIVACY_REFUSED] {status}: {reason}")
    for key in ("outside_allowlist", "binary_paths"):
        for item in payload.get(key) or []:
            print(f"[PRIVACY_INFO] {key}: {item}")
    return rc


def _verdict_error(message: str, *, as_json: bool) -> int:
    return _verdict_emit({"status": "ERROR", "error": message}, as_json=as_json)


def _verdict_base(
    root: Path, args: argparse.Namespace, **overrides: Any
) -> dict[str, Any]:
    """Uniform verdict payload skeleton — every verdict status carries the
    same field surface (paths and hashes, NEVER content)."""
    payload: dict[str, Any] = {
        "status": "REFUSED_UNKNOWN_COMPOSITION",
        "profile": "hive-push",
        "audit_mode": "push-verdict",
        "root": str(root),
        "remote": args.remote,
        "ref": args.ref,
        "commit_sha": None,
        "range_kind": None,
        "range_commits": 0,
        "scanned_files": 0,
        "versions_scanned": 0,
        "counts": {"BLOCK": 0, "REVIEW": 0},
        "findings": [],
        "message_findings": [],
        "binary_paths": [],
        "outside_allowlist": [],
        "composition_map": {},
        "verdict_path": None,
        "verdict_hash": None,
    }
    payload.update(overrides)
    return payload


def _verdict_path_allowed(rel: str, allowed: tuple[str, ...]) -> bool:
    """G5: push-excluded prefixes are NEVER admissible (even when declared via
    ``--allow``); otherwise an allow-entry matches when the path's components
    START WITH the entry's components (v1.4 Bug 2a prefix-match, operator
    adjudication «Prefix-match» — a single-component entry keeps covering its
    whole subtree: a backward-compatible superset of the legacy
    first-component-only matcher, which made nested entries dead)."""
    if _is_push_excluded(rel):
        return False
    parts = rel.replace("\\", "/").split("/")
    for entry in allowed:
        entry_parts = [p for p in entry.replace("\\", "/").split("/") if p]
        if not entry_parts:
            continue
        if len(entry_parts) <= len(parts) and parts[: len(entry_parts)] == entry_parts:
            return True
    return False


def _verdict_seal_hash(artifact: dict[str, Any]) -> str:
    """Canonical-JSON seal (the ``_migration_plan_hash`` idiom): sha256 over
    the artifact minus the hash field itself, sorted keys, compact separators."""
    sealed = {k: v for k, v in artifact.items() if k != "verdict_hash"}
    canonical = json.dumps(
        sealed, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _verdict_out_path(args: argparse.Namespace, root: Path, now: datetime.datetime) -> Path:
    if args.out:
        out = Path(args.out)
        return out if out.is_absolute() else root / out
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    runtime = root / ".attic" / "runtime"
    candidate = runtime / f"hive-push-verdict-{stamp}.json"
    n = 1
    while candidate.exists():  # collision suffix loop (the manifest idiom)
        n += 1
        candidate = runtime / f"hive-push-verdict-{stamp}-{n}.json"
    return candidate


def _verdict_enumerate(
    root: Path, commits: list[str], tip_sha: str, *, want_data: bool
) -> dict[str, Any]:
    """G1/R2/G2 enumeration over the range commits.

    Returns ``{"touched", "messages", "scan_targets", "binary_paths",
    "composition_map", "versions_scanned", "error"}``. Merge commits and any
    unreadable plumbing fail closed (``error`` set; callers refuse). The
    composition map binds every touched path that EXISTS at the range tip to
    the sha256 of its tip blob bytes (G5 hash binding); deleted-at-tip paths
    are absent (their historical versions were still scanned — fact 2)."""
    result: dict[str, Any] = {
        "touched": [],
        "messages": [],
        "scan_targets": [],
        "binary_paths": [],
        "composition_map": {},
        "versions_scanned": 0,
        "error": None,
    }
    seen_paths: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    seen_specs: set[str] = set()
    for csha in commits:
        parents = _verdict_sha(root, "rev-list", "--parents", "-n", "1", csha)
        if parents is None or len(parents.split()) > 2:
            result["error"] = (
                f"commit {csha[:12]}: merge commit or unreadable parentage — "
                "linear per-commit enumeration cannot judge it (fail-closed)"
            )
            return result
        msg = _verdict_sha(root, "log", "-1", "--format=%B", csha)
        if msg is None:
            result["error"] = f"commit {csha[:12]}: message unreadable"
            return result
        result["messages"].append((csha, msg))
        # Bug 1 (h-31050a5808cf): core.quotepath=false — git C-quotes
        # non-ASCII paths in name-status output, so the `<rev>:<path>` blob
        # specs below would never resolve (the product ships RU docs).
        # Aligns the quotepath discipline of _list_git_files/_list_untracked.
        ns = _verdict_sha(
            root, "-c", "core.quotepath=false", "log", "-1", "--format=", "-M",
            "--name-status", csha,
        )
        if ns is None:
            result["error"] = f"commit {csha[:12]}: name-status unreadable"
            return result
        for line in ns.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            st = parts[0][:1]
            if st in ("A", "M", "T"):
                candidates = ((parts[-1], csha),)
            elif st in ("R", "C"):
                if len(parts) < 3:
                    result["error"] = (
                        f"commit {csha[:12]}: unparseable rename/copy line"
                    )
                    return result
                # R2 fail-closed: BOTH the new path (this commit's tree) and
                # the old path (the parent commit's tree) are enumerated.
                candidates = ((parts[-1], csha), (parts[1], f"{csha}^"))
            elif st == "D":
                continue  # a deletion carries no blob in its own commit's tree
            else:
                result["error"] = (
                    f"commit {csha[:12]}: unexpected name-status {parts[0]!r}"
                )
                return result
            for path, rev in candidates:
                spec = f"{rev}:{path}"
                if spec in seen_specs:
                    continue
                seen_specs.add(spec)
                blob_oid = _verdict_sha(root, "rev-parse", "--verify", spec)
                if blob_oid is None or not _SHA_RE.match(blob_oid):
                    result["error"] = f"blob spec {spec} does not resolve"
                    return result
                if path not in seen_paths:
                    seen_paths.add(path)
                    result["touched"].append(path)
                key = (path, blob_oid)
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)
                data = _git(root, "cat-file", "blob", blob_oid)
                if data is None:
                    result["error"] = f"blob {blob_oid[:12]} unreadable ({path})"
                    return result
                result["versions_scanned"] += 1
                if _is_binary(data):
                    if path not in result["binary_paths"]:
                        result["binary_paths"].append(path)
                    continue  # R5: verdict mode never skips — collected for refusal
                if want_data:
                    result["scan_targets"].append((path, data, None))
    for path in result["touched"]:
        tip_oid = _verdict_sha(root, "rev-parse", "--verify", f"{tip_sha}:{path}")
        if tip_oid is None or not _SHA_RE.match(tip_oid):
            continue  # deleted at the tip — not part of the published composition
        data = _git(root, "cat-file", "blob", tip_oid)
        if data is None:
            result["error"] = f"tip blob unreadable ({path})"
            return result
        result["composition_map"][path] = hashlib.sha256(data).hexdigest()
    return result


def _push_verdict_main(args: argparse.Namespace, root: Path) -> int:
    """Dispatch the verdict lane (recheck / create). The profile is enforced
    here: the verdict judges a SEND — portable-export verdicts are meaningless
    for the hive-push lane (disclosed judgment call, packet h-adb0d5607abe).
    ``--include-untracked`` is a no-op in this lane (git objects only)."""
    if args.profile != "hive-push":
        return _verdict_error(
            "--push-verdict is the hive-push send-lane verdict; run it with "
            "--profile hive-push",
            as_json=args.json,
        )
    if not _is_git_repo(root):
        return _verdict_error(
            "--push-verdict requires a git repository root", as_json=args.json
        )
    if args.recheck is not None:
        return _verdict_recheck(args, root)
    return _verdict_create(args, root)


def _verdict_create(args: argparse.Namespace, root: Path) -> int:
    # --remote is mandatory: the addressee is sealed into the verdict (G3).
    if not args.remote:
        return _verdict_error(
            "--push-verdict requires --remote <name> (the addressee is sealed "
            "into the verdict)",
            as_json=args.json,
        )
    # G1 pin: resolve the source ref to an immutable commit.
    commit_sha = _verdict_sha(root, "rev-parse", "--verify", f"{args.ref}^{{commit}}")
    if commit_sha is None or not _SHA_RE.match(commit_sha):
        return _verdict_emit(
            _verdict_base(
                root,
                args,
                status="REFUSED_UNKNOWN_COMPOSITION",
                reason=(
                    f"source ref '{args.ref}' does not resolve to a commit — "
                    "composition undeterminable (fact 4)"
                ),
            ),
            as_json=args.json,
        )
    # G1 range: first push judges the FULL history; later pushes judge the
    # transfer range against the remote-tracking ref (R8: unresolved tracking
    # fails closed — fetch is operator-instruction-scoped, never done here).
    tracking_sha: str | None = None
    if args.first_push:
        range_kind = "first-push"
        listed = _verdict_sha(root, "rev-list", commit_sha)
        if listed is None:
            return _verdict_error("git rev-list failed", as_json=args.json)
        commits = listed.split()
    else:
        range_kind = "transfer"
        branch = (
            args.ref[len("refs/heads/"):]
            if args.ref.startswith("refs/heads/")
            else args.ref
        )
        tracking_sha = _verdict_sha(
            root, "rev-parse", "--verify", f"refs/remotes/{args.remote}/{branch}"
        )
        if tracking_sha is None or not _SHA_RE.match(tracking_sha):
            return _verdict_emit(
                _verdict_base(
                    root,
                    args,
                    reason=(
                        f"remote-tracking ref refs/remotes/{args.remote}/{branch} "
                        "does not resolve — the transfer composition is "
                        "undeterminable without a fetch (R8, fail-closed)"
                    ),
                ),
                as_json=args.json,
            )
        listed = _verdict_sha(root, "rev-list", f"{tracking_sha}..{commit_sha}")
        if listed is None:
            return _verdict_error("git rev-list failed", as_json=args.json)
        commits = listed.split()
    if not commits:
        return _verdict_emit(
            _verdict_base(
                root,
                args,
                status="REFUSED_UNKNOWN_COMPOSITION",
                commit_sha=commit_sha,
                range_kind=range_kind,
                reason=(
                    "the transfer range is empty — a verdict of nothing is "
                    "never CLEAN (fact 4)"
                ),
            ),
            as_json=args.json,
        )
    enum = _verdict_enumerate(root, commits, commit_sha, want_data=True)
    if enum["error"] is not None:
        return _verdict_emit(
            _verdict_base(
                root,
                args,
                status="REFUSED_READ_ERROR",
                commit_sha=commit_sha,
                range_kind=range_kind,
                range_commits=len(commits),
                versions_scanned=enum["versions_scanned"],
                reason=enum["error"],
            ),
            as_json=args.json,
        )
    # G5 allowlist: unknown-path default = REFUSE; push-excluded prefixes are
    # never admissible even when declared.
    allowed = PUBLICATION_BASE_PREFIXES + tuple(
        a.strip().strip("/") for a in args.allow if a.strip().strip("/")
    )
    outside = sorted(
        p for p in enum["touched"] if not _verdict_path_allowed(p, allowed)
    )
    if outside:
        return _verdict_emit(
            _verdict_base(
                root,
                args,
                status="REFUSED_UNKNOWN_COMPOSITION",
                commit_sha=commit_sha,
                range_kind=range_kind,
                range_commits=len(commits),
                versions_scanned=enum["versions_scanned"],
                outside_allowlist=outside,
                reason=(
                    f"{len(outside)} path(s) outside the publication allowlist "
                    "— the unknown-path default is REFUSE (G5)"
                ),
            ),
            as_json=args.json,
        )
    # R5: binary blobs REFUSE in verdict mode (local-audit skip never applies).
    if enum["binary_paths"]:
        return _verdict_emit(
            _verdict_base(
                root,
                args,
                status="REFUSED_BINARY",
                commit_sha=commit_sha,
                range_kind=range_kind,
                range_commits=len(commits),
                versions_scanned=enum["versions_scanned"],
                binary_paths=enum["binary_paths"],
                reason=(
                    f"{len(enum['binary_paths'])} binary blob(s) in the push "
                    "range — verdict mode REFUSES binary content (R5)"
                ),
            ),
            as_json=args.json,
        )
    # G2/R4 content judgment: blob bytes through the shared scanner (waivers
    # auto-ignored under hive-push) + commit messages under the same profile.
    report = _scan_targets(
        enum["scan_targets"], profile="hive-push", ignore_waivers=True
    )
    findings = report["findings"]
    message_findings: list[dict[str, Any]] = []
    for csha, msg in enum["messages"]:
        for f in classify(msg, profile="hive-push"):
            message_findings.append(
                {
                    "commit": csha,
                    "file": f"commit-message:{csha[:12]}",
                    "line": f.line,
                    "column": f.column,
                    "category": f.category,
                    "severity": f.severity,
                    "action": f.action,
                    "digest8": f.digest8,
                }
            )
    blocks = sum(1 for f in findings if f["severity"] == "BLOCK") + sum(
        1 for f in message_findings if f["severity"] == "BLOCK"
    )
    reviews = sum(1 for f in findings if f["severity"] == "REVIEW") + sum(
        1 for f in message_findings if f["severity"] == "REVIEW"
    )
    payload = _verdict_base(
        root,
        args,
        commit_sha=commit_sha,
        range_kind=range_kind,
        range_commits=len(commits),
        scanned_files=report["scanned_files"],
        versions_scanned=enum["versions_scanned"],
        counts={"BLOCK": blocks, "REVIEW": reviews},
        findings=findings,
        message_findings=message_findings,
        composition_map=enum["composition_map"],
    )
    if blocks:
        payload["status"] = "BLOCK"
        payload["reason"] = (
            f"{blocks} BLOCK finding(s) in the push range (blob content "
            "and/or commit messages — R4: a message BLOCK refuses with NO "
            "override path)"
        )
        return _verdict_emit(payload, as_json=args.json)
    # G3: seal the ALLOWED verdict artifact (R3: .attic/runtime/ transient;
    # paths and blob hashes, never content). Artifacts are sealed ONLY for
    # ALLOWED verdicts — a BLOCK/refusal never becomes a pushable seal.
    # A24 #1: ONE actual-destination resolver gates BOTH plan creation and
    # recheck — the push URL when the remote carries one, else the fetch URL;
    # an absent/ambiguous destination refuses BEFORE any sealing (the old
    # fetch-URL-only read missed `set-url --push` divergence entirely).
    remote_url, destination_error = _verdict_destination(root, args.remote)
    if destination_error is not None:
        return _verdict_emit(
            _verdict_base(
                root,
                args,
                status="REFUSED_DESTINATION",
                commit_sha=commit_sha,
                range_kind=range_kind,
                reason=destination_error,
            ),
            as_json=args.json,
        )
    # v1.4 Bug 2b (h-453151f67faf): the verdict lane consults the workspace
    # ACCESS policy (root = the pushed tree) BEFORE sealing — the recorded
    # remote_url was never compared against allowed_git_remotes. Enforcement
    # reuses the EXISTING check_access push-segment semantics (lazy import:
    # check_access has no cycle back; the private segment helper is the exact
    # matcher the shell guard uses — no re-invented matching). ABSENT policy =
    # no constraint + the artifact records the posture (backward-compatible);
    # a malformed policy and an unverifiable (empty) destination fail CLOSED.
    from scripts.check_access import _check_git_segment, parse_access_policy

    access_path = root / "policies" / "access.md"
    access_posture = "absent"
    if access_path.is_file():
        access_posture = "enforced"
        policy = parse_access_policy(access_path)
        _deny: str | None = None
        if policy.parse_error:
            _deny = f"access policy malformed — fail-closed: {policy.parse_error}"
        elif not remote_url:
            _deny = (
                f"remote '{args.remote}' has no URL — the push destination "
                "is unverifiable under an existing access policy; fail-closed"
            )
        else:
            _uncond, _reason = _check_git_segment(
                policy, ["git", "push", remote_url]
            )
            if _reason:
                _deny = f"push destination denied by the access policy: {_reason}"
        if _deny is not None:
            return _verdict_emit(
                _verdict_base(
                    root,
                    args,
                    status="REFUSED_ACCESS_POLICY",
                    commit_sha=commit_sha,
                    range_kind=range_kind,
                    reason=_deny,
                ),
                as_json=args.json,
            )
    now = datetime.datetime.now(datetime.timezone.utc)
    artifact: dict[str, Any] = {
        "artifact": "hive-push-verdict",
        "rules_version": PUSH_VERDICT_RULES_VERSION,
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "remote": args.remote,
        # A24 #1: the ACTUAL push destination the resolver judged (push URL
        # when set, else fetch URL) — re-matched at recheck time.
        "remote_url": remote_url,
        "access_policy": access_posture,
        "ref": args.ref,
        "commit_sha": commit_sha,
        "tracking_sha": tracking_sha,
        "range_kind": range_kind,
        "composition_map": enum["composition_map"],
        "status": "ALLOWED",
    }
    payload["verdict_hash"] = _verdict_seal_hash(artifact)
    artifact["verdict_hash"] = payload["verdict_hash"]
    out_path = _verdict_out_path(args, root, now)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    tmp_path.write_bytes(
        json.dumps(artifact, indent=2, sort_keys=True, ensure_ascii=False).encode(
            "utf-8"
        )
    )
    os.replace(tmp_path, out_path)
    payload["verdict_path"] = str(out_path)
    payload["status"] = "ALLOWED"
    payload["reason"] = (
        f"push verdict ALLOWED — {len(enum['composition_map'])} file(s) in the "
        "sealed composition; re-judge at push time with --recheck <artifact> "
        "--expect <hash>"
    )
    return _verdict_emit(payload, as_json=args.json)


def _verdict_recheck(args: argparse.Namespace, root: Path) -> int:
    """G3 push-time re-judgment of a sealed verdict artifact.

    Sequence (fail-closed at every step): artifact readable → seal verifies →
    ``--expect`` matches → artifact status is ALLOWED → rules version matches
    (A24 #1: a superseded version refuses — re-plan) → source pin re-resolves
    (moved ref → ``REFUSED_STALE_REV``: re-plan, NEVER silent re-pin) →
    composition re-enumerates equal to the sealed map (drift →
    ``REFUSED_STALE_COMPOSITION``) → push-gate re-runs (G6: re-verified at
    push time, post-content-gates) → destination re-match (A24 #1: the actual
    destination unchanged AND the current policy still admits it —
    ``REFUSED_DESTINATION_CHANGED`` / ``REFUSED_ACCESS_POLICY``). Content is
    NOT re-scanned: the composition map binds every published blob by sha256,
    so an unchanged map over an unchanged pin is byte-identical to what the
    create-mode scan judged."""
    if not args.expect:
        return _verdict_error(
            "--recheck requires --expect <verdict_hash> (the push-step hash "
            "handoff)",
            as_json=args.json,
        )
    apath = Path(args.recheck)
    if not apath.is_absolute():
        apath = root / apath
    base: dict[str, Any] = {
        "status": "REFUSED_VERDICT_HASH",
        "profile": "hive-push",
        "audit_mode": "push-verdict",
        "root": str(root),
        "verdict_path": str(apath),
        "verdict_hash": None,
        "expect": args.expect,
    }
    if not apath.is_file():
        return _verdict_error(f"verdict artifact not found: {apath}", as_json=args.json)
    try:
        artifact = json.loads(apath.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_VERDICT_HASH",
                "reason": "artifact unreadable or not JSON — the seal cannot be verified",
            },
            as_json=args.json,
        )
    if not isinstance(artifact, dict):
        return _verdict_emit(
            {**base, "status": "REFUSED_VERDICT_HASH", "reason": "artifact is not a JSON object"},
            as_json=args.json,
        )
    stored = artifact.get("verdict_hash")
    if not isinstance(stored, str) or _verdict_seal_hash(artifact) != stored:
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_VERDICT_HASH",
                "verdict_hash": stored if isinstance(stored, str) else None,
                "reason": (
                    "canonical-JSON seal verification FAILED — the artifact was "
                    "tampered with or corrupted"
                ),
            },
            as_json=args.json,
        )
    if args.expect != stored:
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_EXPECT_MISMATCH",
                "verdict_hash": stored,
                "reason": "--expect handoff does not match the sealed verdict hash",
            },
            as_json=args.json,
        )
    if artifact.get("status") != "ALLOWED":
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_VERDICT_HASH",
                "verdict_hash": stored,
                "reason": "sealed artifact is not an ALLOWED verdict — malformed seal",
            },
            as_json=args.json,
        )
    # A24 #1: the rules version is VALIDATED at recheck — an artifact sealed
    # under a superseded version refuses (re-plan); the version bump never
    # re-authorizes an old seal silently.
    if artifact.get("rules_version") != PUSH_VERDICT_RULES_VERSION:
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_STALE_RULES",
                "verdict_hash": stored,
                "reason": (
                    f"artifact sealed under rules version "
                    f"{artifact.get('rules_version')!r}, current is "
                    f"{PUSH_VERDICT_RULES_VERSION!r} — re-plan required"
                ),
            },
            as_json=args.json,
        )
    # pin re-resolution (G3: moved ref -> refusal; silent re-pin is forbidden)
    cur_sha = _verdict_sha(root, "rev-parse", "--verify", f"{artifact['ref']}^{{commit}}")
    if cur_sha is None or cur_sha != artifact.get("commit_sha"):
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_STALE_REV",
                "verdict_hash": stored,
                "reason": (
                    "source ref moved since sealing — re-plan required "
                    "(never silent re-pin)"
                ),
            },
            as_json=args.json,
        )
    # composition re-enumeration over the LIVE range state (pinned tip)
    remote = str(artifact.get("remote") or "")
    range_kind = artifact.get("range_kind")
    commit_sha = str(artifact.get("commit_sha") or "")
    if range_kind == "first-push":
        listed = _verdict_sha(root, "rev-list", commit_sha)
    else:
        branch = str(artifact.get("ref") or "")
        branch = (
            branch[len("refs/heads/"):]
            if branch.startswith("refs/heads/")
            else branch
        )
        tracking = _verdict_sha(
            root, "rev-parse", "--verify", f"refs/remotes/{remote}/{branch}"
        )
        if tracking is None:
            return _verdict_emit(
                {
                    **base,
                    "status": "REFUSED_STALE_REV",
                    "verdict_hash": stored,
                    "reason": (
                        "remote-tracking ref no longer resolves — remote state "
                        "changed (R8, fail-closed); re-plan"
                    ),
                },
                as_json=args.json,
            )
        listed = _verdict_sha(root, "rev-list", f"{tracking}..{commit_sha}")
    if listed is None:
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_READ_ERROR",
                "verdict_hash": stored,
                "reason": "git rev-list failed during re-enumeration",
            },
            as_json=args.json,
        )
    enum = _verdict_enumerate(root, listed.split(), commit_sha, want_data=False)
    if enum["error"] is not None:
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_READ_ERROR",
                "verdict_hash": stored,
                "reason": enum["error"],
            },
            as_json=args.json,
        )
    if enum["composition_map"] != artifact.get("composition_map"):
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_STALE_COMPOSITION",
                "verdict_hash": stored,
                "reason": (
                    "recomputed composition differs from the sealed map — "
                    "re-plan required"
                ),
            },
            as_json=args.json,
        )
    # G6: push-gate re-run at push time (post-content-gates), through the
    # engine primitive itself (lazy import: check_access has no cycle back).
    from scripts.check_access import _check_git_segment, parse_access_policy, push_gate_verdict

    policy = parse_access_policy(root / "policies" / "access.md")
    gate = push_gate_verdict(policy)
    if gate.get("decision") != "allow":
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_PUSH_POLICY",
                "verdict_hash": stored,
                "push_gate": gate,
                "reason": f"push-gate re-run at push time denies: {gate.get('reason')}",
            },
            as_json=args.json,
        )
    # A24 auditor finding #1: destination re-match AT PUSH TIME — the sealed
    # destination must STILL be the actual destination of the remote (the
    # push URL wins when set), and the CURRENT access policy must still admit
    # it. A changed / ambiguous / removed destination or a withdrawn allowlist
    # refuses the old seal. Position: AFTER the G6 posture re-run (the pinned
    # recheck sequence keeps its historical order) and BEFORE any PUSH_ALLOWED
    # authorization.
    sealed_url = str(artifact.get("remote_url") or "")
    current_url, destination_error = _verdict_destination(root, remote)
    if destination_error is not None or current_url != sealed_url:
        return _verdict_emit(
            {
                **base,
                "status": "REFUSED_DESTINATION_CHANGED",
                "verdict_hash": stored,
                "reason": (
                    destination_error
                    or "the remote's actual push destination changed since "
                    "sealing — re-plan required (never silent re-pin)"
                ),
            },
            as_json=args.json,
        )
    access_path = root / "policies" / "access.md"
    if access_path.is_file():
        _uncond, _reason = _check_git_segment(
            policy, ["git", "push", current_url or sealed_url]
        )
        if policy.parse_error or _reason:
            return _verdict_emit(
                {
                    **base,
                    "status": "REFUSED_ACCESS_POLICY",
                    "verdict_hash": stored,
                    "reason": (
                        "access policy re-match at push time denies the sealed "
                        f"destination: {policy.parse_error or _reason}"
                    ),
                },
                as_json=args.json,
            )
    return _verdict_emit(
        {
            "status": "PUSH_ALLOWED",
            "profile": "hive-push",
            "audit_mode": "push-verdict",
            "root": str(root),
            "verdict_path": str(apath),
            "verdict_hash": stored,
            "expect": args.expect,
            "commit_sha": commit_sha,
            "range_kind": range_kind,
            "composition_files": len(enum["composition_map"]),
            "push_gate": gate,
            "reason": (
                "sealed verdict re-verified (seal, expect, pin, composition) "
                "and the push-gate allows — push authorized for this exact "
                "composition"
            ),
        },
        as_json=args.json,
    )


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
    mode_group.add_argument(
        "--push-verdict",
        action="store_true",
        help=(
            "v1.3 C1/H1 git-mode push verdict (hive-push only): judge what a "
            "push would publish over the transfer RANGE (git objects, never "
            "the worktree) and seal an ALLOWED verdict artifact under "
            ".attic/runtime/ (R3). Create mode: --remote <name> [--ref "
            "<branch>] [--first-push] [--allow <prefix>]... [--out <path>]. "
            "Push-time re-judgment: --recheck <artifact> --expect <hash> "
            "(seal / pin / composition / push-gate). Local-audit modes keep "
            "their disk-read semantics unchanged."
        ),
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
    parser.add_argument(
        "--remote",
        default=None,
        help=(
            "git remote NAME (the addressee) — required with --push-verdict; "
            "resolved from git config at runtime, never hardcoded"
        ),
    )
    parser.add_argument(
        "--ref",
        default="HEAD",
        help=(
            "source ref for --push-verdict (default: HEAD; transfer mode "
            "expects a branch name for remote-tracking resolution)"
        ),
    )
    parser.add_argument(
        "--first-push",
        action="store_true",
        help=(
            "judge the FULL history (no remote-tracking baseline) — the first "
            "push of a branch"
        ),
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="PREFIX",
        help=(
            "operator-declared publication prefix for --push-verdict "
            "(repeatable; push-excluded prefixes are never admissible)"
        ),
    )
    parser.add_argument(
        "--out",
        default=None,
        help=(
            "verdict artifact path (default: <root>/.attic/runtime/"
            "hive-push-verdict-<UTC stamp>.json)"
        ),
    )
    parser.add_argument(
        "--recheck",
        default=None,
        metavar="ARTIFACT",
        help="re-judge a sealed verdict artifact at push time (requires --expect)",
    )
    parser.add_argument(
        "--expect",
        default=None,
        metavar="HASH",
        help="expected verdict hash — the push-step handoff (required with --recheck)",
    )
    parser.add_argument(
        "--strict-artifacts",
        action="store_true",
        help=(
            "Fail closed (rc=1, BLOCK_UNVERIFIED_ARTIFACTS) when cache files "
            "(__pycache__/*.pyc), backup files (.bak-*), or unscanned binaries "
            "are present in the scanned scope."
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

    # v1.3 C1/H1: the git-mode push-verdict lane branches off before the
    # local-audit target collection (additive lane — disk-read modes below
    # keep their exact semantics).
    if args.push_verdict:
        return _push_verdict_main(args, root)

    targets: list[tuple[str, bytes | None, str | None]] = []
    audit_mode = "path"
    dirty_tracked: int | None = None  # A19 T1.2(b): tracked-mode dirt signal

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
            # A19 T1.2(b): the dirt signal is STRICT to tracked mode (J3 —
            # the sweep lane and the walk fallback keep their exact shapes).
            if audit_mode == "tracked":
                dirty_tracked = _count_dirty_tracked(root)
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

    artifact_target = None
    if args.path:
        raw_t = Path(args.path)
        artifact_target = (raw_t if raw_t.is_absolute() else (root / raw_t)).resolve()
    unverified_artifacts = (
        []
        if args.staged
        else detect_unverified_artifacts(root, target_path=artifact_target, skipped=report["skipped"])
    )
    sanitization_complete = blocks == 0 and not unverified_artifacts

    if blocks:
        status = "BLOCK"
        rc = 1
    elif args.strict_artifacts and unverified_artifacts:
        status = "BLOCK_UNVERIFIED_ARTIFACTS"
        rc = 1
    elif reviews:
        status = "REVIEW"
        rc = 0
    else:
        status = "CLEAN"
        rc = 0

    if args.json:
        json_payload: dict[str, Any] = {
            "status": status,
            "profile": args.profile,
            "scanned_files": report["scanned_files"],
            "findings": findings,
            "skipped": report["skipped"],
            "unverified_artifacts": unverified_artifacts,
            "unverified_artifacts_count": len(unverified_artifacts),
            "sanitization_complete": sanitization_complete,
            "counts": {"BLOCK": blocks, "REVIEW": reviews},
            "audit_mode": audit_mode,
            "export_verification": bool(args.export_verification),
            "include_untracked": bool(args.include_untracked),
            "rc": rc,
        }
        if push_exclusions is not None:
            # Self-describing exclusion declaration in every hive-push report.
            json_payload["push_exclusions"] = push_exclusions
        if dirty_tracked is not None:
            # A19 T1.2(b): dirt-aware honesty signal (ruling h-43f7cdf00e99
            # §1 J3/J4) — informational, never a verdict input; present-
            # with-0 when determinable, omitted when git cannot answer.
            json_payload["dirty_tracked_files"] = dirty_tracked
        print(json.dumps(json_payload, indent=2, ensure_ascii=False))
        return rc

    for entry in report["skipped"]:
        reason = entry["reason"]
        print(
            f"[PRIVACY_INFO] File: {entry['file']} | Category: {reason} "
            f"| Action: SKIPPED-{reason}"
        )
    for art in unverified_artifacts:
        tag = "PRIVACY_BLOCK" if args.strict_artifacts else "PRIVACY_WARN"
        print(
            f"[{tag}] File: {art['file']} | Category: {art['category']} "
            f"| Reason: {art['reason']}"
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
