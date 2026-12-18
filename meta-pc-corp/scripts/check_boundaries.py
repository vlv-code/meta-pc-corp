#!/usr/bin/env python3
"""Zone boundary parser, classifier, and CLI for meta-pc-corp."""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import find_attic_root, normalize_relpath
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import find_attic_root, normalize_relpath

VALID_RED_POLICIES = frozenset({"ask", "force_ask", "deny"})
_AUDIT_SKIP_DIRS = frozenset({".git", ".superpowers", "__pycache__"})

_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.*)$")
_ZONE_HEADING_RE = re.compile(r"^(green|yellow|red)\s+zone\b", re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_HTML_POLICY_RE = re.compile(r"<!--\s*red-zone-policy\s*:\s*([^>]*?)\s*-->", re.IGNORECASE)
_HTML_COMMENT_STRIP_RE = re.compile(r"<!--.*?-->")
_LINE_POLICY_RE = re.compile(
    r"^\s*(?:\*\*|__)?Red-Zone\s+Policy(?:\*\*|__)?\s*:\s*(.*)$",
    re.IGNORECASE,
)


@dataclasses.dataclass
class BoundarySpec:
    """Parsed zone boundary globs and Red-Zone policy directive."""

    green: list[str]
    yellow: list[str]
    red: list[str]
    red_policy: str | None = None
    policy_error: str | None = None


def _normalize_glob(pattern: str) -> str:
    norm = pattern.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    if norm.endswith("/") and norm != "/":
        norm = norm + "**"
    return norm


def _segment_to_regex(seg: str) -> str:
    out: list[str] = []
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and seg[j] in ("!", "^"):
                j += 1
            if j < n and seg[j] == "]":
                j += 1
            while j < n and seg[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
                i += 1
            else:
                inner = seg[i + 1 : j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                elif inner.startswith("^"):
                    inner = r"\^" + inner[1:]
                out.append(f"[{inner}]")
                i = j + 1
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    norm = _normalize_glob(pattern)
    raw_parts = [part for part in norm.split("/") if part]
    parts: list[str] = []
    for part in raw_parts:
        if part == "**" and parts and parts[-1] == "**":
            continue
        parts.append(part)

    if not parts:
        return re.compile(r"^$")
    if parts == ["**"]:
        return re.compile(r"^.+$")

    pieces: list[str] = ["^"]
    last = len(parts) - 1
    for idx, part in enumerate(parts):
        if part == "**":
            if idx == 0:
                pieces.append("(?:.+/)?")
            elif idx == last:
                pieces.append("/.+")
            else:
                pieces.append("/(?:.+/)?")
        else:
            if idx > 0 and parts[idx - 1] != "**":
                pieces.append("/")
            pieces.append(_segment_to_regex(part))
    pieces.append("$")
    return re.compile("".join(pieces))


def _matches_any(relpath: str, globs: list[str]) -> bool:
    for pattern in globs:
        if _glob_to_regex(pattern).match(relpath):
            return True
    return False


def parse_boundaries(path: Path) -> BoundarySpec:
    """Parse ``policies/boundaries.md`` ignoring fenced code blocks."""
    target = Path(path)
    if not target.is_file():
        return BoundarySpec(
            green=[],
            yellow=[],
            red=[],
            red_policy=None,
            policy_error=f"missing boundaries file: {target}",
        )
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return BoundarySpec(
            green=[],
            yellow=[],
            red=[],
            red_policy=None,
            policy_error=f"unreadable boundaries file: {exc}",
        )

    zones: dict[str, list[str]] = {"green": [], "yellow": [], "red": []}
    directives: list[str] = []
    current_zone: str | None = None
    fence_char: str | None = None
    fence_len = 0

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if fence_char is not None:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == fence_char and len(close_m.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue

        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            fence_char = open_m.group(1)[0]
            fence_len = len(open_m.group(1))
            continue

        for html_m in _HTML_POLICY_RE.finditer(line):
            directives.append(html_m.group(1).strip())

        line_no_html = _HTML_COMMENT_STRIP_RE.sub("", line)
        dir_m = _LINE_POLICY_RE.match(line_no_html)
        if dir_m:
            raw_val = re.sub(r"\s+#.*$", "", dir_m.group(1)).strip()
            directives.append(raw_val)
            continue

        head_m = _HEADING_RE.match(line)
        if head_m:
            z_m = _ZONE_HEADING_RE.match(head_m.group(1).strip())
            current_zone = z_m.group(1).lower() if z_m else None
            continue

        if current_zone is not None:
            bul_m = _BULLET_RE.match(line)
            if bul_m:
                item = bul_m.group(1).strip()
                bt_m = _BACKTICK_RE.search(item)
                raw_glob = bt_m.group(1) if bt_m else re.split(r"\s+", item, maxsplit=1)[0]
                norm_glob = _normalize_glob(raw_glob)
                if norm_glob:
                    zones[current_zone].append(norm_glob)

    red_policy: str | None = None
    policy_error: str | None = None
    if len(directives) > 1:
        policy_error = f"duplicate or conflicting Red-Zone Policy directives ({len(directives)} found)"
    elif len(directives) == 1:
        candidate = directives[0].strip().lower()
        if candidate not in VALID_RED_POLICIES:
            policy_error = f"invalid Red-Zone Policy value: {directives[0]!r}"
        else:
            red_policy = candidate

    return BoundarySpec(
        green=zones["green"],
        yellow=zones["yellow"],
        red=zones["red"],
        red_policy=red_policy,
        policy_error=policy_error,
    )


def _normalize_relpath_candidate(relpath: str) -> str | None:
    if "\x00" in relpath:
        return None
    norm = relpath.strip().replace("\\", "/").rstrip("/")
    if not norm:
        return None
    parts: list[str] = []
    for seg in norm.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            return None
        parts.append(seg)
    if not parts:
        return None
    return "/".join(parts)


def classify_path(relpath: str, spec: BoundarySpec) -> str:
    """Classify ``relpath`` into ``green``, ``yellow``, ``red``, or ``black``."""
    norm = _normalize_relpath_candidate(relpath)
    if not norm:
        return "black"
    if _matches_any(norm, spec.red):
        return "red"
    if _matches_any(norm, spec.yellow):
        return "yellow"
    if _matches_any(norm, spec.green):
        return "green"
    return "black"


def resolve_red_policy(spec: BoundarySpec, cli_policy: str = "ask") -> str:
    """Resolve effective Red-Zone policy; fail closed to ``deny`` on error/invalid."""
    if spec.policy_error:
        return "deny"
    if spec.red_policy is not None:
        val = spec.red_policy.strip().lower()
        return val if val in VALID_RED_POLICIES else "deny"
    if cli_policy is None:
        return "ask"
    val = str(cli_policy).strip().lower()
    return val if val in VALID_RED_POLICIES else "deny"


def _walk_files(root: Path) -> list[str]:
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _AUDIT_SKIP_DIRS)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            found.append(normalize_relpath(full, root))
    return found


def _git_diff_files(root: Path, ref: str) -> list[str] | None:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", "diff", "--name-only", "-z", ref],
            cwd=str(root),
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return [p.decode("utf-8", "replace") for p in proc.stdout.split(b"\x00") if p]


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[BOUNDARY-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_boundaries",
        description="Boundary zone classifier and audit CLI for meta-pc-corp.",
    )
    parser.add_argument("--boundaries", default=None, help="Path to policies/boundaries.md")
    parser.add_argument("--root", default=None, help="Attic workspace root directory")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--path", help="Classify a relative or absolute path inside --root")
    mode.add_argument("--audit-tree", action="store_true", help="Audit workspace tree for unmapped files")
    mode.add_argument("--diff", metavar="REF", help="Check git diff --name-only <REF> against boundaries")
    parser.add_argument(
        "--allow-red-zone",
        action="store_true",
        help="Allow Red/Black-Zone paths for --path or --diff",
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

    if args.boundaries:
        bp = Path(args.boundaries)
        if not bp.is_absolute():
            candidate = root / bp
            bp = candidate if candidate.exists() else bp
    else:
        bp = root / "policies" / "boundaries.md"

    spec = parse_boundaries(bp)
    effective_policy = resolve_red_policy(spec)
    if spec.policy_error:
        return _emit_error(spec.policy_error, as_json=args.json, rc=2)

    override = bool(args.allow_red_zone or os.environ.get("ATTIC_ALLOW_RED_ZONE") == "1")

    if args.path is not None:
        try:
            rel = normalize_relpath(args.path, root)
        except ValueError as exc:
            return _emit_error(f"path traversal rejected: {exc}", as_json=args.json, rc=2)
        zone = classify_path(rel, spec)
        protected = zone in ("red", "black")
        allowed = (not protected) or override
        rc = 0 if allowed else 1
        payload: dict[str, Any] = {
            "path": rel,
            "zone": zone,
            "red_policy": effective_policy,
            "allowed": allowed,
            "override": override and protected,
            "rc": rc,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            note = " (override active)" if (override and protected) else ""
            print(f"[BOUNDARY] {rel} -> {zone} (red_policy={effective_policy}){note}")
        return rc

    if args.audit_tree:
        try:
            files = _walk_files(root)
        except ValueError as exc:
            return _emit_error(f"path traversal in workspace: {exc}", as_json=args.json, rc=2)
        counts = {"green": 0, "yellow": 0, "red": 0, "black": 0}
        black_files: list[str] = []
        for rel in files:
            zone = classify_path(rel, spec)
            counts[zone] += 1
            if zone == "black":
                black_files.append(rel)
        rc = 1 if black_files else 0
        payload = {
            "status": "FAIL" if black_files else "CLEAN",
            "scanned_files": len(files),
            "counts": counts,
            "black_files": black_files,
            "red_policy": effective_policy,
            "rc": rc,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"[AUDIT] scanned={len(files)} black={len(black_files)} status={payload['status']}")
            for bf in black_files:
                print(f"  [BLACK] {bf}")
        return rc

    # --diff mode
    changed = _git_diff_files(root, args.diff)
    if changed is None:
        return _emit_error(f"git diff failed for ref: {args.diff}", as_json=args.json, rc=2)

    entries: list[dict[str, str]] = []
    red_or_black: list[dict[str, str]] = []
    for raw_p in changed:
        try:
            rel = normalize_relpath(raw_p, root)
        except ValueError as exc:
            return _emit_error(f"path traversal in diff: {exc}", as_json=args.json, rc=2)
        zone = classify_path(rel, spec)
        item = {"path": rel, "zone": zone}
        entries.append(item)
        if zone in ("red", "black"):
            red_or_black.append(item)

    blocked = bool(red_or_black) and not override
    rc = 1 if blocked else 0
    status = "BLOCK" if blocked else "ALLOW"
    payload = {
        "status": status,
        "diff_ref": args.diff,
        "files": entries,
        "red_or_black": red_or_black,
        "red_policy": effective_policy,
        "override": override and bool(red_or_black),
        "rc": rc,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        note = " (override active)" if (override and red_or_black) else ""
        print(f"[DIFF] ref={args.diff} changed={len(entries)} protected={len(red_or_black)} status={status}{note}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
