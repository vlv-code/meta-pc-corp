#!/usr/bin/env python3
"""Non-overwriting workspace repair (D3/O1, adjudicated F2-A, packet
h-adea16f97d7b) — the dedicated recovery surface named by the F1-C
workability ``recovery_hint``.

Actions (in order):
1. Rebuild ``.attic/index.md`` from the books via the EXISTING
   ``build_index()`` generator (lock + atomic — the index is a generated
   surface; its absence is detectable and rebuildable).
2. Redeploy MISSING ``.attic/scripts`` modules from the canonical product
   tree — COPY ONLY, never executed (the H3 never-execute doctrine).
   Existing deployed modules are NEVER overwritten (locally adapted
   scripts keep their exact bytes — that is the UPDATE path's domain, F8
   policy split, out of scope here).
3. Project the agent-book checkpoint (goal/next of the most recent open
   row) through the sanctioned read path (``task_ledger.read_entries`` —
   the shared projection with the inspect metrics).

The structured report lands in ``.attic/reports/repair-<stamp>.json``
(init-report shape). The USER book is NEVER read or projected (privacy
boundary R6); books are never written (read path only).

NON-OVERWRITE INVARIANT: user pages, books and existing deployed scripts
are hash-identical across a repair run (pinned deliverable). Mutations run
under the workspace ``attic_lock`` when an initialized attic exists
(``build_index`` re-enters the same lock through the per-process depth
registry).

Usage:
    python scripts/repair_attic.py --target <workspace> [--source <product-root>] [--confirm-write] [--json]
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        utc_now_iso,
    )
    from scripts.build_index import build_index
    from scripts.inspect_attic import _agent_checkpoint_projection
    from scripts.task_ledger import read_entries
    from scripts._workpolicy import authorize_write, write_log_fragment
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        attic_lock,
        find_attic_root,
        utc_now_iso,
    )
    from scripts.build_index import build_index
    from scripts.inspect_attic import _agent_checkpoint_projection
    from scripts.task_ledger import read_entries
    from scripts._workpolicy import authorize_write, write_log_fragment

REPORT_TYPE = "repair"


def _atomic_copy_bytes(src: Path, dest: Path) -> None:
    """Copy bytes atomically (tmp + replace) — deploy, never execute."""
    tmp = dest.with_name(dest.name + ".repair-tmp")
    tmp.write_bytes(src.read_bytes())
    tmp.replace(dest)


def _collect_missing_modules(scripts_src: Path, deployed_dir: Path) -> list[Path]:
    """The required set = the source product tree's ``scripts/*.py``; the
    missing set = required names absent from the deployed directory."""
    if not scripts_src.is_dir():
        return []
    present = (
        {p.name for p in deployed_dir.glob("*.py") if p.is_file()}
        if deployed_dir.is_dir()
        else set()
    )
    return sorted(
        (src for src in scripts_src.glob("*.py") if src.is_file() and src.name not in present),
        key=lambda p: p.name,
    )


def _agent_checkpoint(target: Path) -> dict[str, Any] | None:
    """The sanctioned-read projection (shared with the inspect metrics);
    a malformed/unreadable book projects None (best-effort, never raises)."""
    agent_book = read_entries(target, book="agent")
    if isinstance(agent_book, dict) and agent_book.get("status") == "OK":
        return _agent_checkpoint_projection(agent_book)
    return None


def repair_workspace(
    root: Path, *, source_repo: Path | None = None, confirm: bool = False
) -> dict[str, object]:
    """Repair a workspace WITHOUT overwriting anything existing.

    Bug 5c (h-31050a5808cf, A4 re-adjudication): the module-redeployment
    path — the file's ONLY Red-Zone write (``.attic/scripts/``) — is
    Write-Policy gated, fail-closed, general scope (the A4 vocabulary:
    ``confirm=True`` flag or ``ATTIC_ALLOW_WRITE=1``, never implicit). The
    index rebuild + the report write stay UNGATED (restorative/idempotent —
    operator disposition); a refusal returns BEFORE any mutation.
    """
    target_res = Path(root).resolve()
    if not target_res.is_dir():
        raise ValueError(f"target directory does not exist: {target_res.as_posix()}")
    # The canonical product tree = this file's own tree when no --source is
    # given (the product tooling runs from its own root — layer invariant).
    source_res = (
        Path(source_repo).resolve()
        if source_repo is not None
        else Path(__file__).resolve().parents[1]
    )
    scripts_src = source_res / "scripts"
    deployed_dir = target_res / ATTIC_DIR / "scripts"

    with (
        attic_lock(target_res)
        if (target_res / ATTIC_DIR).is_dir()
        else contextlib.nullcontext()
    ):
        # 1. Missing-module redeployment (COPY ONLY — never executed).
        missing = _collect_missing_modules(scripts_src, deployed_dir)
        redeployed: list[str] = []
        _fragment: dict[str, object] = {}
        if missing:
            # Bug 5c (P0 security; A4 re-adjudication h-31050a5808cf): the
            # Red-Zone write is gated HERE, fail-closed — general scope per
            # the A4 vocabulary. ADDITIVE recovery: only MISSING modules are
            # copied, never overwritten; copies are never executed. The gate
            # does NOT engage when nothing is missing (no-op stays
            # byte-identical). The index rebuild + the report write stay
            # UNGATED (restorative/idempotent — operator disposition).
            auth = authorize_write(target_res, confirm=confirm, scope="general")
            if not auth["allowed"]:
                return dict(auth["refusal"])
            _fragment = write_log_fragment(auth)
            deployed_dir.mkdir(parents=True, exist_ok=True)
            for src in missing:
                _atomic_copy_bytes(src, deployed_dir / src.name)
                redeployed.append(src.name)
        # 2. Index rebuild via the existing generator (lock + atomic).
        build_index(target_res, write=True)
        # 3. The agent-book checkpoint projection (sanctioned read path).
        checkpoint = _agent_checkpoint(target_res)

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    reports_dir = target_res / ATTIC_DIR / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_rel = f"{ATTIC_DIR}/reports/{REPORT_TYPE}-{stamp}.json"
    source_note = (
        None
        if scripts_src.is_dir()
        else "source scripts directory absent — module completeness unverifiable"
    )
    report_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "report_type": REPORT_TYPE,
        "generated_at": utc_now_iso(),
        "status": "OK",
        "target": target_res.as_posix(),
        "actions": {
            "index_rebuilt": True,
            "modules_missing_found": redeployed,
            "modules_redeployed": redeployed,
            "books_written": [],
            "note": source_note,
        },
        "checkpoint": checkpoint,
        "rc": 0,
        **_fragment,
    }
    atomic_write_text(reports_dir / f"{REPORT_TYPE}-{stamp}.json", json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n")
    return {
        "status": "OK",
        "target": target_res.as_posix(),
        "report_path": report_rel,
        "redeployed": redeployed,
        "index_rebuilt": True,
        "checkpoint": checkpoint,
        "rc": 0,
        **_fragment,
    }


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[REPAIR-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repair_attic",
        description="Non-overwriting workspace repair: rebuild the index, "
        "redeploy missing .attic/scripts modules (never executed), project "
        "the agent-book checkpoint.",
    )
    parser.add_argument("--target", default=None, help="Attic workspace root (default: nearest attic upward from cwd, else cwd)")
    parser.add_argument("--source", default=None, help="Canonical product tree (default: this tool's own product root)")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="Authorize the Write-Policy-gated .attic/scripts/ module "
        "redeployment per call (Bug 5c / A4 vocabulary: flag or "
        "ATTIC_ALLOW_WRITE=1; never implicit)",
    )
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.target:
        root = Path(args.target).resolve()
    else:
        root = find_attic_root() or Path.cwd().resolve()

    try:
        result = repair_workspace(
            root,
            source_repo=Path(args.source) if args.source else None,
            confirm=bool(args.confirm_write),
        )
    except ValueError as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return _emit_error(f"repair failed: {exc}", as_json=args.json, rc=2)

    rc = int(result.get("rc", 0))
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif rc == 0:
        print(
            f"[REPAIR] status=OK target={result['target']} "
            f"redeployed={len(result['redeployed'])} index=rebuilt "
            f"checkpoint={'yes' if result['checkpoint'] else 'none'} "
            f"report={result['report_path']}"
        )
    else:
        sys.stderr.write(
            f"[{result.get('status')}] {result.get('reason', 'repair refused')}\n"
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())