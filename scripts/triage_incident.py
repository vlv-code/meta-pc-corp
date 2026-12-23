#!/usr/bin/env python3
"""Epistemic incident triage ledger CLI for experience/tasks.md."""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, atomic_write_text, find_attic_root, today_iso, workspace_lock
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR, atomic_write_text, find_attic_root, today_iso, workspace_lock
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index

TASKS_RELPATH = "experience/tasks.md"

_CANONICAL_TASKS_HEADER = (
    "# Active Tasks & Diagnostic Probes\n\n"
    "Track open operational tasks and epistemic incident diagnosis using these status tags:\n\n"
    "```markdown\n"
    "- [ ] [PROBE] <hypothesis or diagnostic check to run>\n"
    "- [ ] [EVIDENCE] <observed stdout/stderr or artifact confirmation>\n"
    "- [ ] [FIX] <remediation step grounded in confirmed evidence>\n"
    "- [x] [CLOSED] <resolved item with verification note>\n"
    "```\n\n"
    "## Active\n"
)

_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
_TASK_LINE_RE = re.compile(r"^(\s*[-*]\s+)\[([ xX])\]\s+(.*)$")
_DIAG_TAG_RE = re.compile(r"^\[(PROBE|EVIDENCE|FIX|CLOSED)\]\s+(DIAG-(\d+))\b")
_GENERIC_TAG_RE = re.compile(r"^\[(PROBE|EVIDENCE|FIX|CLOSED)\]\b")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NEWLINES_RE = re.compile(r"[\r\n]+")


def _validate_date(date_str: str | None) -> str:
    if date_str is None:
        return today_iso()
    cleaned = date_str.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise ValueError(f"date_str must be ISO YYYY-MM-DD, got {date_str!r}")
    datetime.date.fromisoformat(cleaned)
    return cleaned


def _clean_text(field: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    collapsed = _NEWLINES_RE.sub(" ", value.strip()).strip()
    if not collapsed:
        raise ValueError(f"{field} must be a non-empty string")
    return collapsed


def _normalize_probe_id(probe_id: str) -> str:
    if not isinstance(probe_id, str) or not probe_id.strip():
        raise ValueError("probe_id must be a non-empty string")
    return probe_id.strip().upper()


def _serialize_findings(findings: list[Finding]) -> list[dict[str, object]]:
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


def _annotate_fences(text: str) -> list[tuple[str, bool]]:
    """Return list of (line, in_fence) pairs for normalized LF text."""
    annotated: list[tuple[str, bool]] = []
    fence_char: str | None = None
    fence_len = 0
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for line in normalized.split("\n"):
        if fence_char is not None:
            annotated.append((line, True))
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == fence_char and len(close_m.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue
        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            fence_char = open_m.group(1)[0]
            fence_len = len(open_m.group(1))
            annotated.append((line, True))
            continue
        annotated.append((line, False))
    return annotated


def _parse_tasks_state(text: str) -> dict[str, Any]:
    annotated = _annotate_fences(text)
    probes_raw: dict[str, dict[str, Any]] = {}
    max_diag_num = 0
    open_probes = 0
    open_fixes = 0
    untagged_open_probes = 0
    untagged_open_fixes = 0
    plain_open_tasks = 0

    for line, in_fence in annotated:
        if in_fence:
            continue
        task_m = _TASK_LINE_RE.match(line)
        if not task_m:
            continue
        checked = task_m.group(2).lower() == "x"
        rest = task_m.group(3).strip()

        diag_m = _DIAG_TAG_RE.match(rest)
        if diag_m:
            tag = diag_m.group(1)
            pid = diag_m.group(2).upper()
            num = int(diag_m.group(3))
            if num > max_diag_num:
                max_diag_num = num
            entry = probes_raw.setdefault(
                pid,
                {
                    "has_probe": False,
                    "has_evidence": False,
                    "has_fix": False,
                    "has_closed": False,
                    "open_count": 0,
                    "open_probe_lines": 0,
                    "open_fix_lines": 0,
                },
            )
            if tag == "PROBE":
                entry["has_probe"] = True
                if not checked:
                    open_probes += 1
                    entry["open_probe_lines"] += 1
            elif tag == "EVIDENCE":
                entry["has_evidence"] = True
            elif tag == "FIX":
                entry["has_fix"] = True
                if not checked:
                    open_fixes += 1
                    entry["open_fix_lines"] += 1
            elif tag == "CLOSED":
                entry["has_closed"] = True
            if not checked:
                entry["open_count"] += 1
            continue

        gen_m = _GENERIC_TAG_RE.match(rest)
        if gen_m:
            tag = gen_m.group(1)
            if not checked:
                if tag == "PROBE":
                    open_probes += 1
                    untagged_open_probes += 1
                elif tag == "FIX":
                    open_fixes += 1
                    untagged_open_fixes += 1
        elif not checked:
            plain_open_tasks += 1

    probes_summary: dict[str, dict[str, object]] = {}
    unverified_items = untagged_open_probes + untagged_open_fixes + plain_open_tasks
    for pid, entry in probes_raw.items():
        status = (
            "closed"
            if (entry["has_closed"] or (entry["has_probe"] and entry["open_count"] == 0))
            else "open"
        )
        if status == "open" and not entry["has_evidence"]:
            unverified_items += int(entry["open_probe_lines"])
        unverified_items += int(entry["open_fix_lines"])
        probes_summary[pid] = {
            "status": status,
            "has_evidence": bool(entry["has_evidence"]),
            "has_fix": bool(entry["has_fix"]),
        }

    return {
        "annotated": annotated,
        "max_diag_num": max_diag_num,
        "open_probes": open_probes,
        "open_fixes": open_fixes,
        "unverified_items": unverified_items,
        "probes": probes_summary,
    }


def _read_tasks_or_header(tasks_path: Path) -> str:
    if tasks_path.is_file():
        existing = tasks_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        if existing.strip():
            return existing
    return _CANONICAL_TASKS_HEADER


def _append_task_row(tasks_path: Path, base_text: str, row: str) -> None:
    stripped = base_text.rstrip("\n")
    atomic_write_text(tasks_path, f"{stripped}\n{row}\n")


def _refresh_index_if_present(root_res: Path, refresh_index: bool) -> None:
    if refresh_index and (root_res / ATTIC_DIR).is_dir():
        build_index(root_res, write=True)


@workspace_lock
def open_probe(
    root: Path,
    *,
    hypothesis: str,
    discriminator: str,
    date_str: str | None = None,
    refresh_index: bool = True,
    confirm: bool = False,
) -> dict[str, object]:
    """Allocate the next DIAG-NNN probe and append it to experience/tasks.md."""
    # s4 family, A16 expansion (wave 6, operator ruling (a)): the Write-Policy
    # gate is enforced HERE, fail-closed — a bare call refuses before any book
    # read or mutation (the CLI keeps its own gate and passes confirm through;
    # promote_probe is the in-module precedent).
    root_res = Path(root).resolve()
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    hyp_clean = _clean_text("hypothesis", hypothesis)
    disc_clean = _clean_text("discriminator", discriminator)
    eff_date = _validate_date(date_str)

    sanitize_or_refuse(f"{hypothesis}\n{discriminator}", profile="corp-attic")

    tasks_path = root_res / TASKS_RELPATH
    base_text = _read_tasks_or_header(tasks_path)
    state = _parse_tasks_state(base_text)
    probe_id = f"DIAG-{int(state['max_diag_num']) + 1:03d}"

    row = f"- [ ] [PROBE] {probe_id} | {eff_date} | hypothesis: {hyp_clean} | discriminator: {disc_clean}"
    _, findings = sanitize_or_refuse(row, profile="corp-attic")
    _append_task_row(tasks_path, base_text, row)
    _refresh_index_if_present(root_res, refresh_index)

    return {
        "status": "OK",
        "probe_id": probe_id,
        "file": TASKS_RELPATH,
        "row": row,
        "review_findings": _serialize_findings(findings),
        **_fragment,
    }


@workspace_lock
def record_evidence(
    root: Path,
    *,
    probe_id: str,
    evidence: str,
    date_str: str | None = None,
    refresh_index: bool = True,
    confirm: bool = False,
) -> dict[str, object]:
    """Append an observed [EVIDENCE] line for an open DIAG-NNN probe."""
    # s4 family, A16 expansion (wave 6): the Write-Policy gate is enforced
    # HERE, fail-closed — the refusal precedes the probe-existence read (the
    # CLI keeps its own gate and passes confirm through; promote precedent).
    root_res = Path(root).resolve()
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    pid = _normalize_probe_id(probe_id)
    ev_clean = _clean_text("evidence", evidence)
    eff_date = _validate_date(date_str)

    sanitize_or_refuse(evidence, profile="corp-attic")

    tasks_path = root_res / TASKS_RELPATH
    if not tasks_path.is_file():
        return {"status": "UNKNOWN_PROBE", "probe_id": pid, "file": TASKS_RELPATH}

    base_text = tasks_path.read_text(encoding="utf-8")
    state = _parse_tasks_state(base_text)
    probe_info = state["probes"].get(pid)
    if probe_info is None:
        return {"status": "UNKNOWN_PROBE", "probe_id": pid, "file": TASKS_RELPATH}
    if probe_info["status"] == "closed":
        return {"status": "ALREADY_CLOSED", "probe_id": pid, "file": TASKS_RELPATH}

    row = f"- [ ] [EVIDENCE] {pid} | {eff_date} | evidence: {ev_clean}"
    _, findings = sanitize_or_refuse(row, profile="corp-attic")
    _append_task_row(tasks_path, base_text, row)
    _refresh_index_if_present(root_res, refresh_index)

    return {
        "status": "OK",
        "probe_id": pid,
        "file": TASKS_RELPATH,
        "row": row,
        "review_findings": _serialize_findings(findings),
        **_fragment,
    }


@workspace_lock
def promote_probe(
    root: Path,
    *,
    probe_id: str,
    fix_plan: str,
    date_str: str | None = None,
    refresh_index: bool = True,
    confirm: bool = False,
) -> dict[str, object]:
    """Promote an open probe to [FIX] only if [EVIDENCE] already exists for it."""
    # s4 (library enforcement, Assignment 4): the Write-Policy gate is enforced
    # HERE, fail-closed — a bare call refuses before any book read or mutation
    # (the CLI keeps its own gate-before-lock and passes confirm through).
    root_res = Path(root).resolve()
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    pid = _normalize_probe_id(probe_id)
    fix_clean = _clean_text("fix_plan", fix_plan)
    eff_date = _validate_date(date_str)

    sanitize_or_refuse(fix_plan, profile="corp-attic")

    tasks_path = root_res / TASKS_RELPATH
    if not tasks_path.is_file():
        return {"status": "UNKNOWN_PROBE", "probe_id": pid, "file": TASKS_RELPATH}

    base_text = tasks_path.read_text(encoding="utf-8")
    state = _parse_tasks_state(base_text)
    probe_info = state["probes"].get(pid)
    if probe_info is None:
        return {"status": "UNKNOWN_PROBE", "probe_id": pid, "file": TASKS_RELPATH}
    if probe_info["status"] == "closed":
        return {"status": "ALREADY_CLOSED", "probe_id": pid, "file": TASKS_RELPATH}
    if not probe_info["has_evidence"]:
        return {
            "status": "BLOCKED_NO_EVIDENCE",
            "probe_id": pid,
            "file": TASKS_RELPATH,
            "reason": f"probe {pid} has no recorded [EVIDENCE] row",
        }

    row = f"- [ ] [FIX] {pid} | {eff_date} | fix: {fix_clean}"
    _, findings = sanitize_or_refuse(row, profile="corp-attic")
    _append_task_row(tasks_path, base_text, row)
    _refresh_index_if_present(root_res, refresh_index)

    return {
        "status": "PROMOTED",
        "probe_id": pid,
        "file": TASKS_RELPATH,
        "row": row,
        "review_findings": _serialize_findings(findings),
        **_fragment,
    }


@workspace_lock
def close_probe(
    root: Path,
    *,
    probe_id: str,
    resolution: str,
    date_str: str | None = None,
    refresh_index: bool = True,
    confirm: bool = False,
) -> dict[str, object]:
    """Check off open DIAG-NNN lines and append a [CLOSED] resolution row."""
    # s4 family, A16 expansion (wave 6): the Write-Policy gate is enforced
    # HERE, fail-closed — the refusal precedes the probe-existence read (the
    # CLI keeps its own gate and passes confirm through; promote precedent).
    root_res = Path(root).resolve()
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    _fragment = write_log_fragment(auth)

    pid = _normalize_probe_id(probe_id)
    res_clean = _clean_text("resolution", resolution)
    eff_date = _validate_date(date_str)

    sanitize_or_refuse(resolution, profile="corp-attic")

    tasks_path = root_res / TASKS_RELPATH
    if not tasks_path.is_file():
        return {"status": "UNKNOWN_PROBE", "probe_id": pid, "file": TASKS_RELPATH}

    base_text = tasks_path.read_text(encoding="utf-8")
    state = _parse_tasks_state(base_text)
    probe_info = state["probes"].get(pid)
    if probe_info is None:
        return {"status": "UNKNOWN_PROBE", "probe_id": pid, "file": TASKS_RELPATH}
    if probe_info["status"] == "closed":
        return {"status": "ALREADY_CLOSED", "probe_id": pid, "file": TASKS_RELPATH}

    updated_lines: list[str] = []
    closed_count = 0
    for line, in_fence in state["annotated"]:
        if not in_fence:
            task_m = _TASK_LINE_RE.match(line)
            if task_m and task_m.group(2) == " ":
                diag_m = _DIAG_TAG_RE.match(task_m.group(3).strip())
                if diag_m and diag_m.group(2).upper() == pid:
                    updated_lines.append(f"{task_m.group(1)}[x] {task_m.group(3)}")
                    closed_count += 1
                    continue
        updated_lines.append(line)

    while updated_lines and updated_lines[-1] == "":
        updated_lines.pop()

    closed_row = f"- [x] [CLOSED] {pid} | {eff_date} | resolution: {res_clean}"
    _, findings = sanitize_or_refuse(closed_row, profile="corp-attic")
    updated_lines.append(closed_row)
    new_text = "\n".join(updated_lines) + "\n"
    sanitize_or_refuse(new_text, profile="corp-attic")
    atomic_write_text(tasks_path, new_text)
    _refresh_index_if_present(root_res, refresh_index)

    return {
        "status": "CLOSED",
        "probe_id": pid,
        "file": TASKS_RELPATH,
        "row": closed_row,
        "closed_lines": closed_count,
        "review_findings": _serialize_findings(findings),
        **_fragment,
    }


def check_tasks(root: Path) -> dict[str, object]:
    """Read-only inspection of experience/tasks.md ignoring fenced code blocks."""
    root_res = Path(root).resolve()
    tasks_path = root_res / TASKS_RELPATH
    if not tasks_path.is_file():
        return {
            "status": "OK",
            "open_probes": 0,
            "open_fixes": 0,
            "unverified_items": 0,
            "probes": {},
        }

    text = tasks_path.read_text(encoding="utf-8")
    state = _parse_tasks_state(text)
    return {
        "status": "OK",
        "open_probes": state["open_probes"],
        "open_fixes": state["open_fixes"],
        "unverified_items": state["unverified_items"],
        "probes": state["probes"],
    }


def _emit_error(status: str, message: str, *, as_json: bool, rc: int) -> int:
    if as_json:
        print(
            json.dumps(
                {"status": status, "error": message, "rc": rc},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        sys.stderr.write(f"[{status}] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="triage_incident",
        description="Epistemic diagnostic probe and evidence ledger for experience/tasks.md.",
    )
    parser.add_argument("--root", dest="top_root", default=None, help="Attic workspace root directory")
    parser.add_argument("--json", dest="top_json", action="store_true", help="Emit JSON output")

    subparsers = parser.add_subparsers(dest="command", required=True)

    def _add_common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--root", dest="sub_root", default=None, help="Attic workspace root directory")
        sub.add_argument("--json", dest="sub_json", action="store_true", help="Emit JSON output")

    p_probe = subparsers.add_parser("probe", help="Open a new DIAG-NNN diagnostic probe")
    _add_common(p_probe)
    p_probe.add_argument("--hypothesis", required=True, help="Failure hypothesis")
    p_probe.add_argument("--discriminator", required=True, help="Command or check that distinguishes it")
    p_probe.add_argument("--date", default=None, help="Entry date YYYY-MM-DD (default: today UTC)")
    p_probe.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this probe opening under `Write Policy: deny`; logged in the result.",
    )

    p_ev = subparsers.add_parser("record-evidence", help="Record observed evidence for an open probe")
    _add_common(p_ev)
    p_ev.add_argument("--id", required=True, dest="probe_id", help="Probe ID (e.g., DIAG-001)")
    p_ev.add_argument("--evidence", required=True, help="Observed stdout/stderr or artifact confirmation")
    p_ev.add_argument("--date", default=None, help="Entry date YYYY-MM-DD (default: today UTC)")
    p_ev.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this evidence record under `Write Policy: deny`; logged in the result.",
    )

    p_prom = subparsers.add_parser("promote", help="Promote an evidence-backed probe to [FIX]")
    _add_common(p_prom)
    p_prom.add_argument("--id", required=True, dest="probe_id", help="Probe ID (e.g., DIAG-001)")
    p_prom.add_argument("--fix", required=True, dest="fix_plan", help="Remediation plan")
    p_prom.add_argument("--date", default=None, help="Entry date YYYY-MM-DD (default: today UTC)")
    p_prom.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this promotion under `Write Policy: deny`; logged in the result.",
    )

    p_close = subparsers.add_parser("close-probe", help="Close a probe and check off its open lines")
    _add_common(p_close)
    p_close.add_argument("--id", required=True, dest="probe_id", help="Probe ID (e.g., DIAG-001)")
    p_close.add_argument("--resolution", required=True, help="Final resolution note")
    p_close.add_argument("--date", default=None, help="Entry date YYYY-MM-DD (default: today UTC)")
    p_close.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this probe closure under `Write Policy: deny`; logged in the result.",
    )

    p_chk = subparsers.add_parser("check-tasks", help="Inspect open probes, fixes, and unverified items")
    _add_common(p_chk)

    args = parser.parse_args(argv)
    as_json = bool(args.top_json or args.sub_json)
    root_arg = args.sub_root or args.top_root

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = Path(root_arg).resolve() if root_arg else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit_error("ERROR", f"root directory does not exist: {root}", as_json=as_json, rc=2)

    try:
        if args.command == "probe":
            # v1.2 §B (s2) discipline, A16 expansion (wave 6): Write-Policy
            # gate BEFORE any mutation (the library now enforces the same gate
            # fail-closed; confirm passes through — the promote branch is the
            # in-module precedent).
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                probe_log = write_log_fragment(auth)
                result = open_probe(
                    root,
                    hypothesis=args.hypothesis,
                    discriminator=args.discriminator,
                    date_str=args.date,
                    confirm=bool(args.confirm_write),
                )
                result.update(probe_log)
        elif args.command == "record-evidence":
            # A16 expansion (wave 6): same two-layer shape as the probe branch.
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                evidence_log = write_log_fragment(auth)
                result = record_evidence(
                    root,
                    probe_id=args.probe_id,
                    evidence=args.evidence,
                    date_str=args.date,
                    confirm=bool(args.confirm_write),
                )
                result.update(evidence_log)
        elif args.command == "promote":
            # v1.2 §B (s2): Write-Policy gate BEFORE any mutation (promote is
            # the packet-listed mutating subcommand, spec §2.2). Authorized
            # sessions pass through to the existing evidence discipline
            # (BLOCKED_NO_EVIDENCE still fails closed).
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                promote_log = write_log_fragment(auth)
                result = promote_probe(
                    root,
                    probe_id=args.probe_id,
                    fix_plan=args.fix_plan,
                    date_str=args.date,
                    confirm=bool(args.confirm_write),
                )
                result.update(promote_log)
        elif args.command == "close-probe":
            # A16 expansion (wave 6): same two-layer shape as the probe branch.
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                close_log = write_log_fragment(auth)
                result = close_probe(
                    root,
                    probe_id=args.probe_id,
                    resolution=args.resolution,
                    date_str=args.date,
                    confirm=bool(args.confirm_write),
                )
                result.update(close_log)
        else:
            result = check_tasks(root)
    except PrivacyRefusal as exc:
        if as_json:
            payload: dict[str, Any] = {
                "status": "PRIVACY_REFUSAL",
                "error": str(exc),
                "findings": _serialize_findings(exc.findings),
                "rc": 1,
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"{exc}\n")
        return 1
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error("ERROR", str(exc), as_json=as_json, rc=2)

    status = str(result.get("status", "ERROR"))
    rc = 0 if status in ("OK", "PROMOTED", "CLOSED") else 1

    if as_json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        if args.command == "check-tasks":
            print(
                f"[TRIAGE] status=OK open_probes={result['open_probes']} "
                f"open_fixes={result['open_fixes']} unverified={result['unverified_items']}"
            )
        elif rc == 0:
            print(f"[TRIAGE] status={status} probe_id={result.get('probe_id', '')}")
        else:
            msg = result.get("reason") or f"probe {result.get('probe_id', '')} -> {status}"
            sys.stderr.write(f"[TRIAGE-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
