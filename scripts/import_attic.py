#!/usr/bin/env python3
"""Bulk import, corporate/personal classification, batch sanitization, and
journaled revocation CLI for meta-pc-corp (W4 / W5 / W6 / W7).

Solves the field-tested mass-onboarding workflow without manual shell loops or
dozens of single-file Edit calls:

- ``scan``: read-only inventory and 6-way classification of an external directory
  (``CORPORATE``, ``OPERATIONAL``, ``PERSONAL_WORKSPACE``, ``PERSONAL_PROJECT``,
  ``MIXED``, ``UNKNOWN``), consulting operator-saved rules in
  ``personalization/import-rules.md`` first, while surfacing caches, backups,
  binaries, and secret-bearing files (never echoing secret values).
- ``save-rules``: persists operator-confirmed classification rules into
  ``personalization/import-rules.md`` via ``pref_ledger.py``
  (requires explicit ``--personalization`` consent; never pushed to Hive).
- ``import``: read-only copy of an approved folder/kit into ``tools/drafts/`` or
  ``inbox/`` while automatically excluding caches (``__pycache__``, ``*.pyc``,
  ``venv``), backups (``*.bak*``, ``*.orig``, ``*.swp``), binaries/certificates,
  and secret-bearing files (unless sanitized in-memory via ``--sanitize-rules``
  before disk write). Originals are NEVER modified; a journal is written to
  ``.attic/reports/import-<stamp>.json``.
- ``revoke``: cleanly revokes a mistakenly imported kit (entire journal or
  ``--only-prefix``) with SHA-256 drift protection, leaving external originals
  untouched and rebuilding ``.attic/index.md``.
- ``sanitize-plan`` / ``sanitize-apply`` / ``sanitize-rollback``: batch text
  sanitization with preview, ``plan_hash`` binding, Python ``ast.parse`` syntax
  check, post-sanitization ``corp-attic`` privacy + unverified-artifact hygiene
  check (honest ``sanitization_complete``), and byte-exact snapshot rollback.

Zero external dependencies: Python 3.10+ stdlib only.
"""
from __future__ import annotations

import argparse
import ast
import datetime
import fnmatch
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, REFUSE_CATEGORIES, classify
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
    from scripts.check_boundaries import classify_path, parse_boundaries
    from scripts.check_privacy import classify_unverified_artifact, detect_unverified_artifacts
    from scripts.curate_inbox import _is_binary
    from scripts.pref_ledger import set_page as pref_set_page
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, REFUSE_CATEGORIES, classify
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
    from scripts.check_boundaries import classify_path, parse_boundaries
    from scripts.check_privacy import classify_unverified_artifact, detect_unverified_artifacts
    from scripts.curate_inbox import _is_binary
    from scripts.pref_ledger import set_page as pref_set_page

IMPORT_CATEGORIES = (
    "CORPORATE",
    "OPERATIONAL",
    "PERSONAL_WORKSPACE",
    "PERSONAL_PROJECT",
    "MIXED",
    "UNKNOWN",
)
CATEGORY_RECOMMENDED_ACTION: dict[str, str] = {
    "CORPORATE": "import_to_knowledge",
    "OPERATIONAL": "import_to_experience_or_drafts",
    "PERSONAL_WORKSPACE": "exclude",
    "PERSONAL_PROJECT": "exclude",
    "MIXED": "sanitize_and_rework",
    "UNKNOWN": "clarify_with_operator",
}
IMPORT_RULES_RELPATH = "personalization/import-rules.md"

_EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        ".venv",
        "venv",
        "target",
        ".superpowers",
    }
)
_EXCLUDED_DIR_SUFFIXES = ("-venv", "_venv", ".egg-info")
_BINARY_OR_MEDIA_EXTS = frozenset(
    {
        ".pyc", ".pyo", ".pyd", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a",
        ".pfx", ".p12", ".jks", ".der", ".crt", ".cer", ".key", ".csr", ".crl",
        ".zip", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".rar",
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf",
        ".wav", ".mp3", ".mp4", ".mkv", ".avi", ".mov",
        ".sqlite", ".db", ".dump",
    }
)

_PERSONAL_WORKSPACE_HINTS = (
    "hypr", "hyprland", "waybar", "alacritty", "kitty", "ghostty", "foot",
    "omarchy", "dotfiles", "mouse-accel", "libinput", "theme", "wallpaper",
    "dock", "bar-plugin", "keybind", "looknfeel",
)
_PERSONAL_PROJECT_HINTS = (
    "pet-project", "side-project", "playground", "tries", "sandbox",
    "tui", "game", "patch-local", "personal",
)
_OPERATIONAL_HINTS = (
    "incident", "triage", "forensic", "diag", "lockout", "outage", "audit",
    "autoban", "suricata", "winrm", "zabbix", "mikrotik", "routeros", "backup",
    "monitoring", "firewall", "vpn", "kerberos", "ntlm", "dhcp", "dns", "ad-",
)
_CORPORATE_HINTS = (
    "architecture", "gateway", "mail", "relay", "policy", "runbook", "sop",
    "infrastructure", "topology", "inventory", "standard", "convention",
    "vmware", "cluster", "domain", "exchange", "postfix", "iis",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))


def _norm_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(str(tmp_path), str(target))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _is_excluded_dir(name: str) -> bool:
    low = name.lower()
    if name in _EXCLUDED_DIR_NAMES or low in _EXCLUDED_DIR_NAMES:
        return True
    return any(low.endswith(sfx) for sfx in _EXCLUDED_DIR_SUFFIXES)


def _check_artifact_exclusion(rel: str, raw_bytes: bytes | None = None) -> tuple[str, str] | None:
    """Return ``(category, reason)`` if a file must be excluded from clean import."""
    norm = rel.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    for parent in parts[:-1]:
        if _is_excluded_dir(parent):
            return ("CACHE_OR_ENV_DIR", f"excluded cache/virtualenv/build directory ({parent})")
    art = classify_unverified_artifact(norm)
    if art is not None:
        return art
    ext = Path(norm).suffix.lower()
    if ext in _BINARY_OR_MEDIA_EXTS:
        return ("BINARY_OR_CRYPTO_ARTIFACT", f"excluded binary/media/archive/certificate file ({ext})")
    if raw_bytes is not None and _is_binary(raw_bytes):
        return ("BINARY_UNSCANNED", "excluded binary or non-UTF-8 file")
    return None


def load_import_rules(root: Path) -> list[dict[str, str]]:
    """Read operator-saved classification rules from ``personalization/import-rules.md``."""
    rules_path = Path(root).resolve() / IMPORT_RULES_RELPATH
    if not rules_path.is_file():
        return []
    try:
        text = rules_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    lines = text.replace("\r\n", "\n").splitlines()
    # Skip YAML frontmatter
    start = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start = idx + 1
                break
    rules: list[dict[str, str]] = []
    for raw in lines[start:]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("- "):
            line = line[2:].strip()
        body, _, note = line.partition("#")
        if "=" not in body:
            continue
        pattern, cat_raw = body.split("=", 1)
        pat = pattern.strip()
        cat = cat_raw.strip().upper()
        if pat and cat in IMPORT_CATEGORIES:
            rules.append({"pattern": pat, "category": cat, "note": note.strip()})
    return rules


def save_import_rules(
    root: Path,
    rules: list[dict[str, str]],
    *,
    confirm_personalization: bool = False,
) -> dict[str, Any]:
    """Persist classification decisions to ``personalization/import-rules.md`` via pref_ledger."""
    root_res = Path(root).resolve()
    existing = load_import_rules(root_res)
    merged: dict[str, dict[str, str]] = {r["pattern"]: r for r in existing}
    for item in rules:
        pat = str(item.get("pattern") or "").strip()
        cat = str(item.get("category") or "").strip().upper()
        note = str(item.get("note") or "").strip()
        if not pat:
            return {"status": "ERROR", "reason": "rule pattern cannot be empty", "rc": 2}
        if cat not in IMPORT_CATEGORIES:
            return {
                "status": "ERROR",
                "reason": f"invalid category {cat!r} (valid: {', '.join(IMPORT_CATEGORIES)})",
                "rc": 2,
            }
        merged[pat] = {"pattern": pat, "category": cat, "note": note}

    body_lines = [
        "---",
        "kind: personalization",
        f"last_verified: {today_iso()}",
        "---",
        "# Import Classification Rules",
        "",
        "# Saved operator decisions (pattern = CATEGORY # note). Local only, never pushed to Hive.",
    ]
    for pat in sorted(merged):
        r = merged[pat]
        suffix = f"  # {r['note']}" if r["note"] else ""
        body_lines.append(f"{r['pattern']} = {r['category']}{suffix}")
    content = "\n".join(body_lines) + "\n"

    res = pref_set_page(root_res, page="import-rules", content=content, confirm=confirm_personalization)
    res_out = dict(res)
    if res_out.get("status") == "OK":
        res_out["rules_count"] = len(merged)
        res_out["rc"] = 0
    else:
        res_out.setdefault("rc", 1 if str(res_out.get("status", "")).startswith(("REFUSED", "PRIVACY")) else 2)
    return res_out


def _match_saved_rule(name: str, rel: str, rules: list[dict[str, str]]) -> dict[str, str] | None:
    low_name = name.lower()
    low_rel = rel.lower()
    for rule in rules:
        pat = rule["pattern"].lower()
        if fnmatch.fnmatchcase(low_name, pat) or fnmatch.fnmatchcase(low_rel, pat):
            return rule
    return None


def _classify_item_heuristic(
    name: str,
    rel: str,
    sample_text: str,
    *,
    has_personal_paths: bool,
    has_work_markers: bool,
) -> tuple[str, str]:
    blob = f"{name} {rel}".lower()
    if any(tok in blob for tok in _PERSONAL_WORKSPACE_HINTS):
        return "PERSONAL_WORKSPACE", "matches personal desktop/editor/workstation settings hint"
    if any(tok in blob for tok in _PERSONAL_PROJECT_HINTS):
        return "PERSONAL_PROJECT", "matches personal side-project hint"
    is_op = any(tok in blob for tok in _OPERATIONAL_HINTS)
    is_corp = any(tok in blob for tok in _CORPORATE_HINTS)
    if (is_op or is_corp or has_work_markers) and has_personal_paths:
        return "MIXED", "operational/corporate material contains workstation-specific paths or account markers"
    if is_corp:
        return "CORPORATE", "matches corporate architecture/infrastructure/policy hint"
    if is_op:
        return "OPERATIONAL", "matches operational incident/tooling hint"
    if sample_text:
        sample_low = sample_text[:4000].lower()
        if any(tok in sample_low for tok in ("hyprland", "omarchy", "libinput", "waybar")):
            return "PERSONAL_WORKSPACE", "content references personal desktop configuration"
        if any(tok in sample_low for tok in ("incident", "postmortem", "runbook", "zabbix", "winrm", "suricata", "routeros", "smtp")):
            if has_personal_paths:
                return "MIXED", "operational content contains local user paths — sanitize before promotion"
            return "OPERATIONAL", "content references operational infrastructure or incident troubleshooting"
    return "UNKNOWN", "no clear corporate or personal signal — ask operator before importing"


def scan_import_source(root: Path, source_dir: Path) -> dict[str, Any]:
    """Read-only inventory & 6-way classification of an external directory."""
    root_res = Path(root).resolve()
    src_res = Path(source_dir).resolve()
    if not src_res.is_dir():
        return {"status": "ERROR", "reason": f"source directory does not exist: {src_res}", "rc": 2}

    saved_rules = load_import_rules(root_res)
    items: list[dict[str, Any]] = []
    excluded_artifacts: list[dict[str, str]] = []
    secret_bearing_files: list[dict[str, Any]] = []

    for entry in sorted(src_res.iterdir(), key=lambda p: p.name.lower()):
        if _is_excluded_dir(entry.name):
            excluded_artifacts.append(
                {"path": entry.name, "category": "CACHE_OR_ENV_DIR", "reason": "excluded directory"}
            )
            continue

        rel_top = entry.name
        is_dir = entry.is_dir()
        sample_chunks: list[str] = []
        text_files_count = 0
        item_excluded = 0
        has_personal_paths = False
        has_work_markers = False
        item_secrets: list[dict[str, Any]] = []

        candidates = [entry] if entry.is_file() else []
        if is_dir:
            for dirpath, dirnames, filenames in os.walk(entry):
                for d in list(dirnames):
                    if _is_excluded_dir(d):
                        sub_rel = normalize_relpath(Path(dirpath) / d, src_res)
                        excluded_artifacts.append(
                            {"path": sub_rel, "category": "CACHE_OR_ENV_DIR", "reason": f"excluded directory ({d})"}
                        )
                        item_excluded += 1
                dirnames[:] = sorted(d for d in dirnames if not _is_excluded_dir(d))
                for fname in sorted(filenames):
                    candidates.append(Path(dirpath) / fname)

        for fpath in candidates:
            rel = normalize_relpath(fpath, src_res)
            try:
                raw_b = fpath.read_bytes()
            except OSError:
                excluded_artifacts.append({"path": rel, "category": "UNREADABLE", "reason": "unreadable file"})
                item_excluded += 1
                continue
            excl = _check_artifact_exclusion(rel, raw_b)
            if excl is not None:
                excluded_artifacts.append({"path": rel, "category": excl[0], "reason": excl[1]})
                item_excluded += 1
                continue
            text = _norm_text(raw_b.decode("utf-8"))
            text_files_count += 1
            if len(sample_chunks) < 5:
                sample_chunks.append(text[:1000])
            # Run privacy classifier without echoing secrets
            port_findings = classify(text, profile="portable-export")
            for f in port_findings:
                if f.category in REFUSE_CATEGORIES:
                    item_secrets.append(
                        {"file": rel, "line": f.line, "category": f.category, "digest8": f.digest8}
                    )
                elif f.category in ("LOCAL_USER_PATH", "LOCAL_TEMP_PATH"):
                    has_personal_paths = True
                elif f.category in ("INTERNAL_IP", "INTERNAL_DNS", "HOSTNAME", "DOMAIN_ACCOUNT"):
                    has_work_markers = True

        if item_secrets:
            secret_bearing_files.extend(item_secrets)

        matched = _match_saved_rule(entry.name, rel_top, saved_rules)
        if matched is not None:
            cat = matched["category"]
            reason = f"matched saved rule '{matched['pattern']}'" + (f" ({matched['note']})" if matched["note"] else "")
            source_of_cat = "saved_rule"
        elif text_files_count == 0 and item_excluded > 0:
            cat = "PERSONAL_WORKSPACE"
            reason = "contains only excluded binary/cache/backup artifacts"
            source_of_cat = "artifact_filter"
        else:
            cat, reason = _classify_item_heuristic(
                entry.name,
                rel_top,
                "\n".join(sample_chunks),
                has_personal_paths=has_personal_paths,
                has_work_markers=has_work_markers,
            )
            source_of_cat = "heuristic"

        items.append(
            {
                "name": entry.name,
                "kind": "dir" if is_dir else "file",
                "category": cat,
                "classification_source": source_of_cat,
                "recommended_action": CATEGORY_RECOMMENDED_ACTION[cat],
                "reason": reason,
                "text_files": text_files_count,
                "excluded_artifacts": item_excluded,
                "has_personal_paths": has_personal_paths,
                "has_secrets": bool(item_secrets),
                "secret_count": len(item_secrets),
            }
        )

    by_category: dict[str, int] = {c: 0 for c in IMPORT_CATEGORIES}
    for it in items:
        by_category[it["category"]] += 1

    return {
        "status": "OK",
        "root": root_res.as_posix(),
        "saved_rules_loaded": len(saved_rules),
        "items": items,
        "by_category": by_category,
        "excluded_artifacts": excluded_artifacts,
        "secret_bearing_files": secret_bearing_files,
        "rc": 0,
    }


def _compile_sanitize_rules(raw_rules: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str | None]:
    if not isinstance(raw_rules, list) or not raw_rules:
        return [], "sanitize rules must be a non-empty JSON list"
    compiled: list[dict[str, Any]] = []
    for idx, rule in enumerate(raw_rules):
        if not isinstance(rule, dict):
            return [], f"rule #{idx} must be a JSON object"
        replace = rule.get("replace")
        if not isinstance(replace, str):
            return [], f"rule #{idx} must define string 'replace'"
        has_find = isinstance(rule.get("find"), str) and bool(rule["find"])
        has_regex = isinstance(rule.get("regex"), str) and bool(rule["regex"])
        if has_find == has_regex:
            return [], f"rule #{idx} must define exactly one of non-empty 'find' or 'regex'"
        flags = re.IGNORECASE if rule.get("case_insensitive") else 0
        if has_find:
            pattern = re.compile(re.escape(str(rule["find"])), flags)
            kind = "literal"
            key_digest = _sha256_text(str(rule["find"]))[:8]
        else:
            try:
                pattern = re.compile(str(rule["regex"]), flags)
            except re.error as exc:
                return [], f"rule #{idx} invalid regex: {exc}"
            kind = "regex"
            key_digest = _sha256_text(str(rule["regex"]))[:8]
        compiled.append(
            {
                "index": idx,
                "kind": kind,
                "pattern": pattern,
                "replace": replace,
                "digest8": key_digest,
                "sensitive": bool(rule.get("sensitive", False)),
            }
        )
    return compiled, None


def _apply_compiled_rules(text: str, compiled: list[dict[str, Any]]) -> tuple[str, int]:
    total = 0
    cur = text
    for rule in compiled:
        cur, count = rule["pattern"].subn(rule["replace"], cur)
        total += count
    return cur, total


@workspace_lock
def import_to_attic(
    root: Path,
    source_path: Path,
    *,
    dest_zone: str = "tools/drafts",
    dest_name: str | None = None,
    sanitize_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Copy an external file or directory cleanly into Green Zone (tools/drafts/ or inbox/).

    - Read-only on ``source_path`` (external originals NEVER modified).
    - Automatically skips caches (``__pycache__``, ``*.pyc``), backups (``*.bak*``),
      virtualenvs, and binary/crypto/media files.
    - Refuses raw secret-bearing files (``CREDENTIAL`` / ``PRIVATE_KEY`` / ``PRIVATE_PII``)
      unless ``sanitize_rules`` removes the secret IN MEMORY before any disk write.
    - Writes a revocation journal under ``.attic/reports/import-<stamp>.json``.
    """
    root_res = Path(root).resolve()
    src_res = Path(source_path).resolve()
    if not src_res.exists():
        return {"status": "ERROR", "reason": f"source path does not exist: {src_res}", "rc": 2}
    norm_zone = dest_zone.replace("\\", "/").strip("/")
    if norm_zone not in ("tools/drafts", "inbox"):
        return {
            "status": "REFUSED_BOUNDARY",
            "reason": f"import destination zone must be 'tools/drafts' or 'inbox', got {dest_zone!r}",
            "rc": 1,
        }

    compiled_rules: list[dict[str, Any]] = []
    if sanitize_rules is not None:
        compiled_rules, r_err = _compile_sanitize_rules(sanitize_rules)
        if r_err:
            return {"status": "ERROR", "reason": r_err, "rc": 2}

    name = (dest_name or src_res.name).strip()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return {"status": "REFUSED_PATH", "reason": f"invalid dest_name: {name!r}", "rc": 1}

    dest_base_rel = f"{norm_zone}/{name}"
    dest_base_path = root_res / dest_base_rel
    if dest_base_path.exists():
        return {
            "status": "REFUSED_EXISTS",
            "path": dest_base_rel,
            "reason": f"destination already exists: {dest_base_rel}",
            "rc": 1,
        }

    # Gather source files read-only
    candidates: list[tuple[Path, str]] = []
    excluded_artifacts: list[dict[str, str]] = []
    if src_res.is_file():
        candidates.append((src_res, src_res.name))
    else:
        for dirpath, dirnames, filenames in os.walk(src_res):
            for d in list(dirnames):
                if _is_excluded_dir(d):
                    sub_rel = normalize_relpath(Path(dirpath) / d, src_res)
                    excluded_artifacts.append(
                        {"path": sub_rel, "category": "CACHE_OR_ENV_DIR", "reason": f"excluded directory ({d})"}
                    )
            dirnames[:] = sorted(d for d in dirnames if not _is_excluded_dir(d))
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                candidates.append((full, normalize_relpath(full, src_res)))

    staged_writes: list[tuple[str, str, int]] = []
    refused_secret_files: list[dict[str, Any]] = []
    syntax_errors: list[dict[str, str]] = []
    sanitized_files_count = 0

    for full, rel_in_src in candidates:
        try:
            raw_b = full.read_bytes()
        except OSError:
            excluded_artifacts.append({"path": rel_in_src, "category": "UNREADABLE", "reason": "unreadable file"})
            continue
        excl = _check_artifact_exclusion(rel_in_src, raw_b)
        if excl is not None:
            excluded_artifacts.append({"path": rel_in_src, "category": excl[0], "reason": excl[1]})
            continue

        text = _norm_text(raw_b.decode("utf-8"))
        repl_count = 0
        if compiled_rules:
            text, repl_count = _apply_compiled_rules(text, compiled_rules)
            if repl_count > 0:
                sanitized_files_count += 1

        # Zero-Secrets gate BEFORE disk write!
        findings = classify(text, profile="corp-attic")
        blocks = [f for f in findings if f.severity == "BLOCK"]
        if blocks:
            refused_secret_files.append(
                {
                    "source_rel": rel_in_src,
                    "findings": [
                        {"category": f.category, "line": f.line, "digest8": f.digest8}
                        for f in blocks
                    ],
                }
            )
            continue

        if full.suffix.lower() == ".py":
            try:
                ast.parse(text)
            except (SyntaxError, ValueError) as exc:
                syntax_errors.append({"source_rel": rel_in_src, "error": str(exc)})

        dest_rel = dest_base_rel if src_res.is_file() else f"{dest_base_rel}/{rel_in_src}"
        staged_writes.append((dest_rel, text, repl_count))

    if not staged_writes:
        return {
            "status": "REFUSED_EMPTY_IMPORT",
            "dest": dest_base_rel,
            "excluded_artifacts": excluded_artifacts,
            "refused_secret_files": refused_secret_files,
            "reason": "no clean text files eligible for import after filtering caches, backups, binaries, and secrets",
            "rc": 1,
        }

    imported_entries: list[dict[str, Any]] = []
    for dest_rel, text, repl_count in staged_writes:
        atomic_write_text(root_res / dest_rel, text)
        imported_entries.append(
            {
                "path": dest_rel,
                "sha256": _sha256_text(text),
                "replacements": repl_count,
            }
        )

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    journal_rel = f"{ATTIC_DIR}/reports/import-{stamp}.json"
    seq = 2
    while (root_res / journal_rel).exists():
        journal_rel = f"{ATTIC_DIR}/reports/import-{stamp}-{seq}.json"
        seq += 1

    journal_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "import",
        "created_at": utc_now_iso(),
        "dest_root": dest_base_rel,
        "entries": imported_entries,
        "excluded_artifacts": excluded_artifacts,
        "refused_secret_files": refused_secret_files,
        "syntax_errors": syntax_errors,
    }
    atomic_write_text(
        root_res / journal_rel,
        json.dumps(journal_payload, indent=2, ensure_ascii=False) + "\n",
    )
    build_index(root_res, write=True)

    return {
        "status": "IMPORTED",
        "dest_root": dest_base_rel,
        "imported_count": len(imported_entries),
        "sanitized_files": sanitized_files_count,
        "excluded_count": len(excluded_artifacts),
        "excluded_artifacts": excluded_artifacts,
        "refused_secret_files": refused_secret_files,
        "syntax_errors": syntax_errors,
        "sanitization_complete": not refused_secret_files,
        "journal_path": journal_rel,
        "rc": 0,
    }


@workspace_lock
def revoke_import(
    root: Path,
    journal_path: Path,
    *,
    only_prefixes: list[str] | None = None,
    force: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """Revoke files brought in by an import journal (entire import or specific prefix)."""
    root_res = Path(root).resolve()
    j_path = Path(journal_path)
    if not j_path.is_absolute():
        j_path = root_res / j_path
    if not j_path.is_file():
        return {"status": "ERROR", "reason": f"import journal not found: {j_path}", "rc": 2}
    try:
        journal = json.loads(j_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"invalid import journal JSON: {exc}", "rc": 2}
    if not isinstance(journal, dict) or journal.get("report_type") != "import" or not isinstance(journal.get("entries"), list):
        return {"status": "ERROR", "reason": "malformed import journal", "rc": 2}

    norm_prefixes = [p.replace("\\", "/").rstrip("/") for p in (only_prefixes or []) if p and p.strip()]
    selected: list[dict[str, Any]] = []
    for entry in journal["entries"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        rel = entry["path"].replace("\\", "/")
        if not norm_prefixes or any(rel == pref or rel.startswith(pref + "/") for pref in norm_prefixes):
            selected.append(entry)

    # Check Write Policy if any targeted path lies outside Green Zone
    needs_write_auth = False
    for entry in selected:
        rel = str(entry["path"]).replace("\\", "/")
        if not (rel.startswith("tools/drafts/") or rel.startswith("inbox/")):
            needs_write_auth = True
            break
    write_log: dict[str, object] = {}
    if needs_write_auth:
        auth = authorize_write(root_res, confirm=confirm, scope="general")
        if not auth["allowed"]:
            return dict(auth["refusal"])
        write_log = write_log_fragment(auth)

    validated: list[str] = []
    for entry in selected:
        try:
            rel = normalize_relpath(str(entry["path"]), root_res)
        except ValueError as exc:
            return {"status": "REFUSED_PATH", "reason": f"path traversal in journal: {exc}", "rc": 1}
        if not (rel.startswith("tools/drafts/") or rel.startswith("inbox/")):
            return {
                "status": "REFUSED_BOUNDARY",
                "path": rel,
                "reason": f"import revoke only deletes tools/drafts/ or inbox/ files: {rel}",
                "rc": 1,
            }
        dest = root_res / rel
        if dest.is_file() and not force:
            cur_sha = _sha256_bytes(dest.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
            if cur_sha != entry.get("sha256"):
                return {
                    "status": "REFUSED_MODIFIED_AFTER_IMPORT",
                    "path": rel,
                    "reason": f"{rel} was modified after import — pass --force to revoke anyway",
                    "rc": 1,
                }
        validated.append(rel)

    removed: list[str] = []
    protected_dirs = {root_res / "tools" / "drafts", root_res / "tools", root_res / "inbox", root_res}
    for rel in validated:
        dest = root_res / rel
        if dest.is_file():
            dest.unlink()
            removed.append(rel)
            cur = dest.parent
            while cur not in protected_dirs:
                try:
                    cur.relative_to(root_res)
                    if cur.is_dir() and not any(cur.iterdir()):
                        cur.rmdir()
                        cur = cur.parent
                    else:
                        break
                except (ValueError, OSError):
                    break

    build_index(root_res, write=True)
    return {
        "status": "REVOKED",
        "removed_files": removed,
        "removed_count": len(removed),
        "partial_scope": norm_prefixes,
        "index_rebuilt": True,
        **write_log,
        "rc": 0,
    }


def _sanitize_plan_hash(plan_body: dict[str, Any]) -> str:
    stripped = {k: v for k, v in plan_body.items() if k != "plan_hash"}
    canonical = json.dumps(stripped, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_sanitizable_path(rel: str, root_res: Path) -> tuple[bool, str, str | None]:
    """Return ``(allowed, zone, error)``. Only Green & Yellow content paths allowed."""
    norm = rel.replace("\\", "/")
    allowed_prefixes = ("tools/drafts/", "inbox/", "knowledge/", "workflows/", "tools/scripts/", "tools/utilities/")
    if not any(norm.startswith(p) for p in allowed_prefixes):
        return False, "forbidden", f"batch sanitize is restricted to drafts/inbox/knowledge/workflows/tools: {norm}"
    bpath = root_res / "policies" / "boundaries.md"
    zone = "green" if norm.startswith(("tools/drafts/", "inbox/")) else "yellow"
    if bpath.is_file():
        spec = parse_boundaries(bpath)
        if spec.policy_error:
            return False, "black", f"boundaries error: {spec.policy_error}"
        zone = classify_path(norm, spec)
        if zone in ("red", "black"):
            return False, zone, f"cannot batch-sanitize {zone}-zone path: {norm}"
    return True, zone, None


def plan_batch_sanitize(
    root: Path,
    target_rel: str,
    raw_rules: list[dict[str, Any]],
) -> dict[str, Any]:
    """Read-only batch sanitization planner with syntax & privacy verification."""
    root_res = Path(root).resolve()
    try:
        rel_root = normalize_relpath(target_rel, root_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid target path: {exc}", "rc": 1}

    target_path = root_res / rel_root
    if not target_path.exists():
        return {"status": "ERROR", "reason": f"target does not exist: {rel_root}", "rc": 2}

    compiled, r_err = _compile_sanitize_rules(raw_rules)
    if r_err:
        return {"status": "ERROR", "reason": r_err, "rc": 2}

    files_to_scan: list[tuple[Path, str]] = []
    if target_path.is_file():
        files_to_scan.append((target_path, rel_root))
    else:
        for dirpath, dirnames, filenames in os.walk(target_path):
            dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__"))
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                files_to_scan.append((full, normalize_relpath(full, root_res)))

    edits: list[dict[str, Any]] = []
    preview_rows: list[dict[str, Any]] = []
    requires_confirm_write = False
    total_replacements = 0
    post_blocks = 0
    post_reviews = 0
    skipped_binary: list[dict[str, str]] = []

    for fpath, rel in files_to_scan:
        ok_z, zone, z_err = _is_sanitizable_path(rel, root_res)
        if not ok_z:
            return {"status": "REFUSED_BOUNDARY", "path": rel, "reason": z_err, "rc": 1}
        raw_b = fpath.read_bytes()
        if _is_binary(raw_b):
            skipped_binary.append({"file": rel, "reason": "BINARY"})
            continue
        before_text = _norm_text(raw_b.decode("utf-8"))
        after_text, repl_count = _apply_compiled_rules(before_text, compiled)

        if repl_count > 0 and fpath.suffix.lower() == ".py":
            try:
                ast.parse(after_text)
            except (SyntaxError, ValueError) as exc:
                return {
                    "status": "REFUSED_SYNTAX",
                    "path": rel,
                    "reason": f"sanitization broke Python syntax in {rel}: {exc}",
                    "rc": 1,
                }

        post_findings = classify(after_text, profile="corp-attic")
        f_blocks = sum(1 for f in post_findings if f.severity == "BLOCK")
        f_reviews = sum(1 for f in post_findings if f.severity == "REVIEW")
        post_blocks += f_blocks
        post_reviews += f_reviews

        if repl_count > 0:
            if zone != "green":
                requires_confirm_write = True
            total_replacements += repl_count
            before_sha = _sha256_text(before_text)
            after_sha = _sha256_text(after_text)
            edits.append(
                {
                    "path": rel,
                    "zone": zone,
                    "replacements": repl_count,
                    "before_sha256": before_sha,
                    "after_sha256": after_sha,
                    "content": after_text,
                }
            )
            preview_rows.append(
                {
                    "path": rel,
                    "replacements": repl_count,
                    "syntax_ok": True,
                    "privacy_blocks_after": f_blocks,
                    "privacy_reviews_after": f_reviews,
                }
            )

    unverified = detect_unverified_artifacts(root_res, target_path=target_path, skipped=skipped_binary)
    sanitization_complete = post_blocks == 0 and not unverified

    plan_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "plan_type": "batch_sanitize",
        "generated_at": utc_now_iso(),
        "root": root_res.as_posix(),
        "target": rel_root,
        "requires_confirm_write": requires_confirm_write,
        "files_modified": len(edits),
        "total_replacements": total_replacements,
        "post_privacy_blocks": post_blocks,
        "post_privacy_reviews": post_reviews,
        "unverified_artifacts": unverified,
        "sanitization_complete": sanitization_complete,
        "edits": edits,
    }
    p_hash = _sanitize_plan_hash(plan_payload)
    plan_payload["plan_hash"] = p_hash
    return {
        "status": "PLANNED" if edits else "NO_CHANGES",
        "plan_hash": p_hash,
        "target": rel_root,
        "files_modified": len(edits),
        "total_replacements": total_replacements,
        "requires_confirm_write": requires_confirm_write,
        "post_privacy_blocks": post_blocks,
        "post_privacy_reviews": post_reviews,
        "unverified_artifacts": unverified,
        "sanitization_complete": sanitization_complete,
        "preview": preview_rows,
        "plan": plan_payload,
        "rc": 0,
    }


@workspace_lock
def apply_batch_sanitize(
    root: Path,
    plan_data: dict[str, Any],
    *,
    confirm_hash: str,
    confirm: bool = False,
) -> dict[str, Any]:
    """Atomically apply a hashed batch sanitization plan with snapshot rollback."""
    root_res = Path(root).resolve()
    if not isinstance(plan_data, dict) or plan_data.get("plan_type") != "batch_sanitize":
        return {"status": "ERROR", "reason": "invalid batch_sanitize plan", "rc": 2}

    actual_hash = _sanitize_plan_hash(plan_data)
    if str(plan_data.get("plan_hash") or "") != actual_hash:
        return {"status": "REFUSED_PLAN_HASH", "reason": "sanitize plan hash mismatch", "rc": 1}
    if str(confirm_hash or "").strip() != actual_hash:
        return {"status": "REFUSED_HASH_MISMATCH", "expected": actual_hash, "reason": "--confirm-hash mismatch", "rc": 1}

    edits = plan_data.get("edits")
    if not isinstance(edits, list):
        return {"status": "ERROR", "reason": "malformed edits in sanitize plan", "rc": 2}
    if not edits:
        return {"status": "NO_CHANGES", "files_modified": 0, "rc": 0}

    needs_auth = bool(plan_data.get("requires_confirm_write"))
    for ed in edits:
        rel = normalize_relpath(str(ed["path"]), root_res)
        ok_z, zone, z_err = _is_sanitizable_path(rel, root_res)
        if not ok_z:
            return {"status": "REFUSED_BOUNDARY", "path": rel, "reason": z_err, "rc": 1}
        if zone != "green":
            needs_auth = True
        p = root_res / rel
        if not p.is_file():
            return {"status": "REFUSED_STALE_PLAN", "path": rel, "reason": f"file missing: {rel}", "rc": 1}
        cur_sha = _sha256_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
        if cur_sha != ed.get("before_sha256"):
            return {"status": "REFUSED_STALE_PLAN", "path": rel, "reason": f"file changed since sanitize-plan: {rel}", "rc": 1}

    write_log: dict[str, object] = {}
    if needs_auth:
        auth = authorize_write(root_res, confirm=confirm, scope="general")
        if not auth["allowed"]:
            return dict(auth["refusal"])
        write_log = write_log_fragment(auth)

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snap_rel = f"{ATTIC_DIR}/reports/sanitize-snapshots/{stamp}"
    journal_rel = f"{ATTIC_DIR}/reports/sanitize-{stamp}.json"
    seq = 2
    while (root_res / snap_rel).exists() or (root_res / journal_rel).exists():
        suffix = f"{stamp}-{seq}"
        snap_rel = f"{ATTIC_DIR}/reports/sanitize-snapshots/{suffix}"
        journal_rel = f"{ATTIC_DIR}/reports/sanitize-{suffix}.json"
        seq += 1

    snap_dir = root_res / snap_rel
    journal_entries: list[dict[str, Any]] = []
    for ed in edits:
        rel = normalize_relpath(str(ed["path"]), root_res)
        snap_sub = f"files/{rel}"
        _atomic_write_bytes(snap_dir / snap_sub, (root_res / rel).read_bytes())
        journal_entries.append(
            {
                "path": rel,
                "snapshot_file": snap_sub,
                "before_sha256": ed["before_sha256"],
                "after_sha256": ed["after_sha256"],
                "replacements": ed.get("replacements", 0),
            }
        )

    journal_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "batch_sanitize",
        "created_at": utc_now_iso(),
        "plan_hash": actual_hash,
        "snapshot_dir": snap_rel,
        "entries": journal_entries,
        **write_log,
    }
    atomic_write_text(
        root_res / journal_rel,
        json.dumps(journal_payload, indent=2, ensure_ascii=False) + "\n",
    )

    applied: list[dict[str, Any]] = []
    try:
        for idx, ed in enumerate(edits):
            rel = normalize_relpath(str(ed["path"]), root_res)
            atomic_write_text(root_res / rel, str(ed["content"]))
            applied.append(journal_entries[idx])
    except Exception as exc:  # noqa: BLE001
        for entry in reversed(applied):
            rel = str(entry["path"])
            raw = (snap_dir / str(entry["snapshot_file"])).read_bytes()
            atomic_write_text(root_res / rel, raw.decode("utf-8").replace("\r\n", "\n"))
        return {"status": "ROLLED_BACK", "error": str(exc), "journal_path": journal_rel, "rc": 1}

    # Post-apply verification: Python syntax + privacy + unverified artifacts
    target_rel = str(plan_data.get("target") or "")
    target_path = (root_res / target_rel) if target_rel else None
    post_blocks = 0
    post_reviews = 0
    syntax_checked = 0
    for ed in edits:
        rel = normalize_relpath(str(ed["path"]), root_res)
        txt = (root_res / rel).read_text(encoding="utf-8")
        if rel.lower().endswith(".py"):
            ast.parse(txt)
            syntax_checked += 1
        for f in classify(txt, profile="corp-attic"):
            if f.severity == "BLOCK":
                post_blocks += 1
            elif f.severity == "REVIEW":
                post_reviews += 1
    unverified = detect_unverified_artifacts(root_res, target_path=target_path)
    return {
        "status": "SANITIZED",
        "files_modified": len(edits),
        "total_replacements": int(plan_data.get("total_replacements", 0)),
        "python_syntax_checked": syntax_checked,
        "post_privacy_blocks": post_blocks,
        "post_privacy_reviews": post_reviews,
        "unverified_artifacts": unverified,
        "sanitization_complete": post_blocks == 0 and not unverified,
        "journal_path": journal_rel,
        **write_log,
        "rc": 0,
    }


@workspace_lock
def rollback_batch_sanitize(
    root: Path,
    journal_path: Path,
    *,
    confirm: bool = False,
) -> dict[str, Any]:
    """Restore byte-exact pre-sanitization files from a sanitize journal."""
    root_res = Path(root).resolve()
    j_path = Path(journal_path)
    if not j_path.is_absolute():
        j_path = root_res / j_path
    if not j_path.is_file():
        return {"status": "ERROR", "reason": f"sanitize journal not found: {j_path}", "rc": 2}
    journal = json.loads(j_path.read_text(encoding="utf-8"))
    if not isinstance(journal, dict) or journal.get("report_type") != "batch_sanitize":
        return {"status": "ERROR", "reason": "malformed sanitize journal", "rc": 2}

    snap_rel = normalize_relpath(str(journal.get("snapshot_dir") or ""), root_res)
    expected_prefix = f"{ATTIC_DIR}/reports/sanitize-snapshots/"
    if not snap_rel.startswith(expected_prefix) or len(snap_rel) <= len(expected_prefix):
        return {"status": "REFUSED_PATH", "reason": f"snapshot_dir must stay under {expected_prefix}", "rc": 1}
    snap_dir = (root_res / snap_rel).resolve()

    entries = journal.get("entries") or []
    needs_auth = False
    validated: list[tuple[str, Path]] = []
    for entry in entries:
        rel = normalize_relpath(str(entry["path"]), root_res)
        ok_z, zone, z_err = _is_sanitizable_path(rel, root_res)
        if not ok_z:
            return {"status": "REFUSED_BOUNDARY", "path": rel, "reason": z_err, "rc": 1}
        if zone != "green":
            needs_auth = True
        sf = (snap_dir / str(entry["snapshot_file"])).resolve()
        sf.relative_to(snap_dir)
        if not sf.is_file():
            return {"status": "ERROR", "reason": f"missing snapshot for {rel}", "rc": 2}
        validated.append((rel, sf))

    write_log: dict[str, object] = {}
    if needs_auth:
        auth = authorize_write(root_res, confirm=confirm, scope="general")
        if not auth["allowed"]:
            return dict(auth["refusal"])
        write_log = write_log_fragment(auth)

    restored: list[str] = []
    for rel, sf in validated:
        raw = sf.read_bytes()
        atomic_write_text(root_res / rel, raw.decode("utf-8").replace("\r\n", "\n"))
        restored.append(rel)

    return {"status": "RESTORED", "restored_files": restored, **write_log, "rc": 0}


def _emit(payload: dict[str, Any], *, as_json: bool) -> int:
    rc = int(payload.get("rc", 0))
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return rc
    status = str(payload.get("status", "ERROR"))
    print(f"[IMPORT-ATTIC] status={status}")
    if payload.get("reason"):
        sys.stderr.write(f"  reason: {payload['reason']}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        prog="import_attic",
        description="Inventory, classify, cleanly import, batch-sanitize, and revoke attic onboarding sets.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Read-only inventory and 6-way classification of a source directory")
    p_scan.add_argument("--root", default=None, help="Attic workspace root")
    p_scan.add_argument("--source", required=True, help="External source directory to inspect (read-only)")
    p_scan.add_argument("--json", action="store_true")

    p_sr = sub.add_parser("save-rules", help="Save confirmed classification rules into personalization/import-rules.md")
    p_sr.add_argument("--root", default=None, help="Attic workspace root")
    p_sr.add_argument("--rule", action="append", required=True, metavar="PATTERN=CATEGORY", help="Repeatable rule")
    p_sr.add_argument("--personalization", action="store_true", help="Explicit consent flag for personalization writes")
    p_sr.add_argument("--json", action="store_true")

    p_imp = sub.add_parser("import", help="Cleanly import a file or folder into tools/drafts/ or inbox/ (excludes caches/backups/binaries)")
    p_imp.add_argument("--root", default=None, help="Attic workspace root")
    p_imp.add_argument("--source", required=True, help="External source file or directory (read-only)")
    p_imp.add_argument("--dest-zone", default="tools/drafts", choices=("tools/drafts", "inbox"))
    p_imp.add_argument("--dest-name", default=None, help="Target file or folder name under dest-zone")
    p_imp.add_argument("--sanitize-rules", default=None, help="Optional JSON rules file applied in memory BEFORE writing to disk")
    p_imp.add_argument("--json", action="store_true")

    p_rev = sub.add_parser("revoke", help="Revoke an import by journal (entire import or --only-prefix)")
    p_rev.add_argument("--root", default=None, help="Attic workspace root")
    p_rev.add_argument("--journal", required=True, help="Path to .attic/reports/import-<stamp>.json")
    p_rev.add_argument("--only-prefix", action="append", default=[], metavar="PREFIX")
    p_rev.add_argument("--force", action="store_true")
    p_rev.add_argument("--confirm-write", action="store_true")
    p_rev.add_argument("--json", action="store_true")

    p_sp = sub.add_parser("sanitize-plan", help="Preview batch sanitization with syntax & privacy checks")
    p_sp.add_argument("--root", default=None, help="Attic workspace root")
    p_sp.add_argument("--path", required=True, help="Relative file or directory inside the attic")
    p_sp.add_argument("--rules", required=True, help="JSON file with list of {'find'|'regex', 'replace'} rules")
    p_sp.add_argument("--out", default=None, help="Optional output path to save hashed sanitize plan")
    p_sp.add_argument("--json", action="store_true")

    p_sa = sub.add_parser("sanitize-apply", help="Apply an approved hashed batch sanitization plan")
    p_sa.add_argument("--root", default=None, help="Attic workspace root")
    p_sa.add_argument("--plan", required=True, help="Path to sanitize plan JSON")
    p_sa.add_argument("--confirm-hash", required=True, help="Approved plan_hash")
    p_sa.add_argument("--confirm-write", action="store_true", help="Required if plan touches Yellow Zone")
    p_sa.add_argument("--json", action="store_true")

    p_srb = sub.add_parser("sanitize-rollback", help="Restore pre-sanitization snapshot from journal")
    p_srb.add_argument("--root", default=None, help="Attic workspace root")
    p_srb.add_argument("--journal", required=True, help="Path to .attic/reports/sanitize-<stamp>.json")
    p_srb.add_argument("--confirm-write", action="store_true")
    p_srb.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())

    if args.command == "scan":
        return _emit(scan_import_source(root, Path(args.source)), as_json=args.json)

    if args.command == "save-rules":
        parsed_rules: list[dict[str, str]] = []
        for raw_r in args.rule:
            if "=" not in raw_r:
                return _emit({"status": "ERROR", "reason": f"invalid --rule (expected PATTERN=CATEGORY): {raw_r!r}", "rc": 2}, as_json=args.json)
            pat, cat = raw_r.split("=", 1)
            parsed_rules.append({"pattern": pat.strip(), "category": cat.strip()})
        return _emit(
            save_import_rules(root, parsed_rules, confirm_personalization=bool(args.personalization)),
            as_json=args.json,
        )

    if args.command == "import":
        rules_data = None
        if args.sanitize_rules:
            try:
                loaded = json.loads(Path(args.sanitize_rules).read_text(encoding="utf-8"))
                rules_data = loaded.get("rules") if isinstance(loaded, dict) else loaded
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return _emit({"status": "ERROR", "reason": f"cannot read sanitize rules: {exc}", "rc": 2}, as_json=args.json)
        return _emit(
            import_to_attic(
                root,
                Path(args.source),
                dest_zone=args.dest_zone,
                dest_name=args.dest_name,
                sanitize_rules=rules_data,
            ),
            as_json=args.json,
        )

    if args.command == "revoke":
        return _emit(
            revoke_import(
                root,
                Path(args.journal),
                only_prefixes=list(args.only_prefix or []),
                force=bool(args.force),
                confirm=bool(args.confirm_write),
            ),
            as_json=args.json,
        )

    if args.command == "sanitize-plan":
        try:
            loaded = json.loads(Path(args.rules).read_text(encoding="utf-8"))
            rules_list = loaded.get("rules") if isinstance(loaded, dict) else loaded
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _emit({"status": "ERROR", "reason": f"cannot read rules file: {exc}", "rc": 2}, as_json=args.json)
        res = plan_batch_sanitize(root, args.path, rules_list if isinstance(rules_list, list) else [])
        if res["status"] == "PLANNED" and args.out:
            atomic_write_text(Path(args.out), json.dumps(res["plan"], indent=2, ensure_ascii=False) + "\n")
            res["plan_path"] = Path(args.out).resolve().as_posix()
        return _emit(res, as_json=args.json)

    if args.command == "sanitize-apply":
        try:
            plan_raw = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _emit({"status": "ERROR", "reason": f"cannot read plan file: {exc}", "rc": 2}, as_json=args.json)
        if isinstance(plan_raw, dict) and isinstance(plan_raw.get("plan"), dict) and "plan_type" not in plan_raw:
            plan_raw = plan_raw["plan"]
        return _emit(
            apply_batch_sanitize(root, plan_raw, confirm_hash=args.confirm_hash, confirm=bool(args.confirm_write)),
            as_json=args.json,
        )

    return _emit(
        rollback_batch_sanitize(root, Path(args.journal), confirm=bool(args.confirm_write)),
        as_json=args.json,
    )


if __name__ == "__main__":
    sys.exit(main())
