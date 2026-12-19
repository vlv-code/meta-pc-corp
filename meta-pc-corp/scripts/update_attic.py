#!/usr/bin/env python3
"""Managed framework updater (.attic/scripts/ and .attic/skills/) with journaled restore."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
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
        utc_now_iso,
        workspace_lock,
    )
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        find_attic_root,
        normalize_relpath,
        utc_now_iso,
        workspace_lock,
    )
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index

_SKIP_WALK_DIRS = frozenset({"__pycache__", ".git"})


def _is_managed_relpath(relpath: str) -> bool:
    """Strictly allow ONLY .attic/scripts/*.py and .attic/skills/**."""
    if "\x00" in relpath:
        return False
    parts = relpath.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if parts[0] != ATTIC_DIR:
        return False
    if len(parts) == 3 and parts[1] == "scripts" and parts[2].endswith(".py"):
        return True
    if len(parts) >= 3 and parts[1] == "skills":
        if "__pycache__" in parts or parts[-1].endswith(".pyc"):
            return False
        return True
    return False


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


def _read_normalized_payload(path: Path) -> tuple[bool, str, bytes]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
        return True, text, text.encode("utf-8")
    except UnicodeDecodeError:
        return False, "", raw


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _collect_managed_sources(source_repo: Path) -> list[tuple[Path, str]]:
    """Collect (src_path, target_relpath) pairs exclusively for managed framework files."""
    src_root = Path(source_repo).resolve()
    items: list[tuple[Path, str]] = []

    scripts_dir = src_root / "scripts"
    if not scripts_dir.is_dir():
        raise ValueError(f"source_repo/scripts directory not found: {scripts_dir}")

    for src in sorted(scripts_dir.glob("*.py"), key=lambda p: p.name):
        if not src.is_file():
            continue
        dest_rel = f"{ATTIC_DIR}/scripts/{src.name}"
        if _is_managed_relpath(dest_rel):
            items.append((src, dest_rel))

    skills_dir = src_root / "skills"
    if skills_dir.is_dir():
        skill_folders = [
            d
            for d in sorted(skills_dir.iterdir(), key=lambda p: p.name)
            if d.is_dir() and not d.name.startswith(".")
        ]
        for folder in skill_folders:
            for dirpath, dirnames, filenames in os.walk(folder):
                dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
                for name in sorted(filenames):
                    if name.endswith(".pyc"):
                        continue
                    full = Path(dirpath) / name
                    rel_in_folder = normalize_relpath(full, folder)
                    dest_rel = f"{ATTIC_DIR}/skills/{folder.name}/{rel_in_folder}"
                    if _is_managed_relpath(dest_rel):
                        items.append((full, dest_rel))

    items.sort(key=lambda pair: pair[1])
    return items


def _plan_managed_diff(
    target_res: Path,
    source_repo: Path,
) -> tuple[list[tuple[Path, str, bool, str, bytes]], list[str], list[str], int]:
    """Compare source_repo managed files against target/.attic/ without modifying disk."""
    sources = _collect_managed_sources(source_repo)
    plan: list[tuple[Path, str, bool, str, bytes]] = []
    changed_files: list[str] = []
    added_files: list[str] = []
    unchanged_count = 0

    for src_path, dest_rel in sources:
        if not _is_managed_relpath(dest_rel):
            raise ValueError(f"inviolable guard rejected non-managed path: {dest_rel}")
        is_text, text_val, norm_bytes = _read_normalized_payload(src_path)
        src_hash = _sha256_bytes(norm_bytes)
        dest_path = target_res / dest_rel
        if not dest_path.is_file():
            added_files.append(dest_rel)
            plan.append((src_path, dest_rel, is_text, text_val, norm_bytes))
        else:
            _, _, cur_bytes = _read_normalized_payload(dest_path)
            if _sha256_bytes(cur_bytes) != src_hash:
                changed_files.append(dest_rel)
                plan.append((src_path, dest_rel, is_text, text_val, norm_bytes))
            else:
                unchanged_count += 1

    return plan, changed_files, added_files, unchanged_count


def check_update(target: Path, source_repo: Path) -> dict[str, object]:
    """Read-only SHA-256 comparison of managed framework files."""
    target_res = Path(target).resolve()
    if not (target_res / ATTIC_DIR).is_dir():
        return {"status": "ERROR", "reason": f"target is not an attic workspace: {target_res}"}
    try:
        _, changed_files, added_files, unchanged_count = _plan_managed_diff(target_res, source_repo)
    except (ValueError, OSError) as exc:
        return {"status": "ERROR", "reason": str(exc)}

    status = "UPDATE_AVAILABLE" if (changed_files or added_files) else "UP_TO_DATE"
    return {
        "status": status,
        "changed_files": changed_files,
        "added_files": added_files,
        "unchanged_count": unchanged_count,
    }


def _rollback_applied(
    target_res: Path,
    snapshot_dir: Path,
    applied_entries: list[dict[str, Any]],
) -> None:
    for entry in reversed(applied_entries):
        rel = str(entry["path"])
        if not _is_managed_relpath(rel):
            continue
        dest = target_res / rel
        if entry["existed"]:
            snap_file = snapshot_dir / str(entry["snapshot_file"])
            raw = snap_file.read_bytes()
            try:
                atomic_write_text(dest, raw.decode("utf-8").replace("\r\n", "\n"))
            except UnicodeDecodeError:
                _atomic_write_bytes(dest, raw)
        else:
            if dest.exists():
                dest.unlink()


@workspace_lock
def apply_update(
    target: Path,
    source_repo: Path,
    *,
    write_log: dict[str, object] | None = None,
) -> dict[str, object]:
    """Snapshot, journal, and atomically update ONLY .attic/scripts/ and .attic/skills/.

    ``write_log`` (v1.2 §B / s2, optional keyword): Write-Policy authorization
    fragment merged into the journal for honest visibility; bare calls keep
    byte-identical journals.
    """
    target_res = Path(target).resolve()
    if not (target_res / ATTIC_DIR).is_dir():
        return {"status": "ERROR", "reason": f"target is not an attic workspace: {target_res}"}

    try:
        plan, changed_files, added_files, _ = _plan_managed_diff(target_res, source_repo)
    except (ValueError, OSError) as exc:
        return {"status": "ERROR", "reason": str(exc)}

    if not plan:
        return {
            "status": "UP_TO_DATE",
            "updated_files": [],
            "added_files": [],
            "journal_path": None,
        }

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot_rel = f"{ATTIC_DIR}/reports/update-snapshots/{stamp}"
    journal_rel = f"{ATTIC_DIR}/reports/update-{stamp}.json"
    seq = 2
    while (target_res / snapshot_rel).exists() or (target_res / journal_rel).exists():
        suffix = f"{stamp}-{seq}"
        snapshot_rel = f"{ATTIC_DIR}/reports/update-snapshots/{suffix}"
        journal_rel = f"{ATTIC_DIR}/reports/update-{suffix}.json"
        seq += 1

    snapshot_dir = target_res / snapshot_rel
    journal_entries: list[dict[str, Any]] = []
    for _, dest_rel, _, _, _ in plan:
        if not _is_managed_relpath(dest_rel):
            return {"status": "REFUSED_PATH", "reason": f"non-managed path blocked: {dest_rel}"}
        dest_path = target_res / dest_rel
        if dest_path.is_file():
            snap_sub = f"files/{dest_rel}"
            _atomic_write_bytes(snapshot_dir / snap_sub, dest_path.read_bytes())
            journal_entries.append({"path": dest_rel, "existed": True, "snapshot_file": snap_sub})
        else:
            journal_entries.append({"path": dest_rel, "existed": False, "snapshot_file": None})

    journal_payload = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "update",
        "created_at": utc_now_iso(),
        "snapshot_dir": snapshot_rel,
        "updated_files": changed_files,
        "added_files": added_files,
        "entries": journal_entries,
        # v1.2 §B (s2): Write-Policy authorization log (empty when the gate
        # is inactive or no authorization was exercised via the CLI surface).
        **(write_log or {}),
    }
    atomic_write_text(
        target_res / journal_rel,
        json.dumps(journal_payload, indent=2, ensure_ascii=False) + "\n",
    )

    applied_entries: list[dict[str, Any]] = []
    for idx, (_, dest_rel, is_text, text_val, norm_bytes) in enumerate(plan):
        dest_path = target_res / dest_rel
        try:
            if is_text:
                atomic_write_text(dest_path, text_val)
            else:
                _atomic_write_bytes(dest_path, norm_bytes)
            applied_entries.append(journal_entries[idx])
        except Exception as exc:  # noqa: BLE001 - intentional atomic batch rollback
            _rollback_applied(target_res, snapshot_dir, applied_entries)
            return {
                "status": "ROLLED_BACK",
                "failed_path": dest_rel,
                "error": str(exc),
                "journal_path": journal_rel,
            }

    build_index(target_res, write=True)

    return {
        "status": "UPDATED",
        "updated_files": changed_files,
        "added_files": added_files,
        "journal_path": journal_rel,
    }


@workspace_lock
def restore_update(target: Path, journal_path: Path) -> dict[str, object]:
    """Restore managed framework files from an update journal and remove newly added files."""
    target_res = Path(target).resolve()
    j_path = Path(journal_path)
    if not j_path.is_file():
        return {"status": "ERROR", "reason": f"journal file not found: {j_path}"}

    try:
        journal = json.loads(j_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"invalid journal JSON: {exc}"}

    if not isinstance(journal, dict) or not isinstance(journal.get("entries"), list):
        return {"status": "ERROR", "reason": "malformed update journal"}

    snap_rel = journal.get("snapshot_dir")
    if not isinstance(snap_rel, str) or not snap_rel.strip():
        return {"status": "ERROR", "reason": "journal missing snapshot_dir"}
    try:
        norm_snap_rel = normalize_relpath(snap_rel, target_res)
    except ValueError as exc:
        return {"status": "REFUSED_PATH", "reason": f"invalid snapshot_dir: {exc}"}
    expected_prefix = f"{ATTIC_DIR}/reports/update-snapshots/"
    if not norm_snap_rel.startswith(expected_prefix) or len(norm_snap_rel) <= len(expected_prefix):
        return {
            "status": "REFUSED_PATH",
            "reason": f"snapshot_dir must be confined under {expected_prefix}",
        }
    snapshot_dir = (target_res / norm_snap_rel).resolve()

    validated: list[dict[str, Any]] = []
    for entry in journal["entries"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            return {"status": "ERROR", "reason": "malformed journal entry"}
        try:
            rel = normalize_relpath(entry["path"], target_res)
        except ValueError as exc:
            return {"status": "REFUSED_PATH", "reason": f"path traversal in journal: {exc}"}
        if not _is_managed_relpath(rel):
            return {
                "status": "REFUSED_PATH",
                "path": rel,
                "reason": f"inviolable guard blocked non-managed path in journal: {rel}",
            }
        snap_file: Path | None = None
        if entry.get("existed"):
            s_file_rel = entry.get("snapshot_file")
            if not isinstance(s_file_rel, str) or not s_file_rel.strip():
                return {"status": "ERROR", "reason": f"missing snapshot_file for {rel}"}
            snap_file = (snapshot_dir / s_file_rel).resolve()
            try:
                snap_file.relative_to(snapshot_dir)
            except ValueError:
                return {"status": "REFUSED_PATH", "reason": "snapshot traversal rejected"}
            if not snap_file.is_file():
                return {"status": "ERROR", "reason": f"snapshot file missing: {s_file_rel}"}
        validated.append({"path": rel, "existed": bool(entry.get("existed")), "snap_file": snap_file})

    restored_files: list[str] = []
    removed_files: list[str] = []
    for entry in validated:
        rel = str(entry["path"])
        dest = target_res / rel
        if entry["existed"]:
            snap_file = entry["snap_file"]
            assert isinstance(snap_file, Path)
            raw = snap_file.read_bytes()
            try:
                atomic_write_text(dest, raw.decode("utf-8").replace("\r\n", "\n"))
            except UnicodeDecodeError:
                _atomic_write_bytes(dest, raw)
            restored_files.append(rel)
        else:
            if dest.exists():
                dest.unlink()
            removed_files.append(rel)

    if (target_res / ATTIC_DIR).is_dir():
        build_index(target_res, write=True)

    return {
        "status": "RESTORED",
        "restored_files": restored_files,
        "removed_files": removed_files,
    }


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[UPDATE-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="update_attic",
        description="Safe framework updater for .attic/scripts/ and .attic/skills/.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name, help_text in (
        ("check", "Check for managed framework updates"),
        ("apply", "Apply managed framework updates with snapshot and journal"),
    ):
        p = sub.add_parser(cmd_name, help=help_text)
        p.add_argument("--source", required=True, help="Source meta-pc-corp repository directory")
        p.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
        p.add_argument("--json", action="store_true", help="Emit JSON output")
        if cmd_name == "apply":
            p.add_argument(
                "--confirm-write",
                action="store_true",
                help="Per-call Write-Policy authorization (v1.2 §B): explicit "
                "consent for this apply under `Write Policy: deny`; logged in "
                "the result and the update journal.",
            )

    p_rest = sub.add_parser("restore", help="Restore managed framework files from an update journal")
    p_rest.add_argument("--journal", required=True, help="Path to .attic/reports/update-<stamp>.json")
    p_rest.add_argument("--target", "--root", dest="target", default=None, help="Target attic workspace")
    p_rest.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    target = Path(args.target).resolve() if args.target else (find_attic_root() or Path.cwd().resolve())
    if not target.is_dir():
        return _emit_error(f"target directory does not exist: {target}", as_json=args.json, rc=2)

    try:
        if args.command == "check":
            result = check_update(target, Path(args.source))
        elif args.command == "apply":
            # v1.2 §B (s2): Write-Policy gate on the CLI apply surface, BEFORE
            # any mutation (activation: engages when policies/work.md exists).
            # Library calls without the fragment keep the backward-compatible
            # contract (bare apply_update is ungated, like the tune surface).
            auth = authorize_write(target, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                write_log = write_log_fragment(auth)
                result = apply_update(target, Path(args.source), write_log=write_log)
                result.update(write_log)
        else:
            result = restore_update(target, Path(args.journal))
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)

    status = str(result.get("status", "ERROR"))
    if status in ("UP_TO_DATE", "UPDATED", "RESTORED"):
        rc = 0
    elif status == "UPDATE_AVAILABLE" or status.startswith("REFUSED_") or status == "ROLLED_BACK":
        rc = 1
    else:
        rc = 2

    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        if rc == 0 or status == "UPDATE_AVAILABLE":
            print(f"[UPDATE] status={status}")
        else:
            msg = result.get("reason") or result.get("error") or status
            sys.stderr.write(f"[UPDATE-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
