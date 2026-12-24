#!/usr/bin/env python3
"""Read-only workspace inspector for meta-pc-corp.

v1.3 U2 (packet h-fe9300062ed3): carries the ``structural_drift`` inventory
(read-only, lock-free, best-effort — never raises on corrupt state) and the
canonical structural-component / .gitignore-exclusion constants shared with
the ``update_attic`` migration surface.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, SCHEMA_VERSION, is_attic_delivery_excluded
    from scripts._workpolicy import (
        WORK_POLICY_RELPATH,
        parse_work_policy,
        resolve_work_policy,
    )
    from scripts.build_index import collect_book_state
    from scripts.check_access import parse_access_policy
    from scripts.check_boundaries import parse_boundaries
    # D3/O1 (adjudicated F6-A): the sanctioned read path for the agent book.
    from scripts.task_ledger import read_entries
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR, SCHEMA_VERSION, is_attic_delivery_excluded
    from scripts._workpolicy import (
        WORK_POLICY_RELPATH,
        parse_work_policy,
        resolve_work_policy,
    )
    from scripts.build_index import collect_book_state
    from scripts.check_access import parse_access_policy
    from scripts.check_boundaries import parse_boundaries
    # D3/O1 (adjudicated F6-A): the sanctioned read path for the agent book.
    from scripts.task_ledger import read_entries

CANONICAL_STATES = (
    "NONE",
    "FOREIGN_WORKSPACE",
    "HEALTHY_ACTIVE",
    "HEALTHY_NEW_HARNESS",
    "PARTIAL_CORRUPTED",
    "INCOMPATIBLE_SCHEMA",
)

_FOREIGN_MARKERS = (
    "AGENTS.md",
    "CLAUDE.md",
    ".cursorrules",
    ".windsurfrules",
    ".agents",
)

_EXIT_CODES = {
    "NONE": 0,
    "HEALTHY_ACTIVE": 0,
    "HEALTHY_NEW_HARNESS": 0,
    "FOREIGN_WORKSPACE": 1,
    "PARTIAL_CORRUPTED": 1,
    "INCOMPATIBLE_SCHEMA": 2,
}

# v1.3 U2 (packet h-fe9300062ed3): the canonical structural component set and
# the .gitignore exclusion mirror shared by this inventory and the migration
# surface (update_attic migrate-*). MIGRATION_GITIGNORE_LINES mirrors the
# non-comment exclusion lines of templates/gitignore.tmpl (READ-only source of
# truth — if the template evolves, update the mirror in the same wave).
STRUCTURAL_COMPONENTS = (
    "policies/work.md",
    "policies/privacy.md",
    "tasks/agent.md",
    "tasks/user.md",
    "personalization/README.md",
    "personalization/preferences.md",
)

MIGRATION_GITIGNORE_LINES = (
    "workspace/",
    ".attic/runtime/",
    ".attic/reports/",
    "tasks/",
    "personalization/",
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*.pfx",
    "*.p12",
    "__pycache__/",
    "*.pyc",
)

MIGRATION_INTENT_RELPATH = "policies/migration-intent.json"


def _empty_metrics() -> dict[str, object]:
    return {
        "knowledge_count": 0,
        "stale_recipes": [],
        "verified_tools": 0,
        "unverified_tools": 0,
        "invalid_tool_cards": 0,
        "draft_count": 0,
        "inbox_count": 0,
        "workflows_count": 0,
        "open_tasks": 0,
        "open_probes": 0,
        "agent_tasks": None,
    }


def _collect_metrics(target: Path, issues: list[str]) -> dict[str, object]:
    if not target.is_dir():
        return _empty_metrics()
    try:
        book = collect_book_state(target)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        issues.append(f"failed to collect book metrics: {exc}")
        return _empty_metrics()
    unverified_tools = list(book.get("unverified_tools", []))  # type: ignore[arg-type]
    invalid_tool_cards = list(book.get("invalid_tool_cards", []))  # type: ignore[arg-type]
    # Backlog §6: card-integrity findings surface honestly as issues
    # (informational; they never change the workspace state verdict).
    for item in unverified_tools:
        issues.append(
            f"unverified_modified: {item['path']} "
            f"(card declares {item['card_status']}, on-disk sha256 diverges)"
        )
    for item in invalid_tool_cards:
        issues.append(f"invalid tool card: {item['card']}: {item['error']}")
    # D2/R2 (adjudicated H7-A, packet h-c21f0e2eb3b5): the catalog real-state
    # marks surface as issues — detection rides H1; the catalog stays
    # operator-owned truth (tooling NEVER edits it).
    for item in list(book.get("catalog_marks", [])):  # type: ignore[union-attr]
        issues.append(
            f"catalog mark [{item['real_state']}]: {item['path']} "
            f"(declares {item['declared_status']})"
        )
    # D3/O1 (adjudicated F6-A, packet h-adea16f97d7b): the agent task book
    # enters diagnostics through the SANCTIONED read path (one read path, two
    # projections — the count feeds build_index F5; the detail lives here and
    # in the recovery projection). A MALFORMED/ERROR book is consumed
    # best-effort as an honest issue (structural-drift R5 discipline — never
    # raises). The USER book is NEVER read here (privacy boundary R6).
    agent_book = read_entries(target, book="agent")
    agent_tasks: dict[str, Any] | None
    if isinstance(agent_book, dict) and agent_book.get("status") == "OK":
        counts = agent_book.get("counts") or {}
        agent_tasks = {
            "open": int(counts.get("open", 0)),
            "in_flight": int(counts.get("in-flight", 0)),
            "done": int(counts.get("done", 0)),
            "total": int(counts.get("total", 0)),
            "checkpoint": _agent_checkpoint_projection(agent_book),
        }
    else:
        reason = str(agent_book.get("reason", "unreadable")) if isinstance(agent_book, dict) else "unreadable"
        status_name = str(agent_book.get("status", "ERROR")) if isinstance(agent_book, dict) else "ERROR"
        issues.append(f"agent task book {status_name}: {reason}")
        agent_tasks = None
    return {
        "knowledge_count": len(book.get("knowledge", [])),  # type: ignore[arg-type]
        "stale_recipes": list(book.get("stale_recipes", [])),  # type: ignore[arg-type]
        "verified_tools": len(book.get("verified_tools", [])),  # type: ignore[arg-type]
        "unverified_tools": len(unverified_tools),
        "invalid_tool_cards": len(invalid_tool_cards),
        "draft_count": len(book.get("draft_scripts", [])),  # type: ignore[arg-type]
        "inbox_count": len(book.get("inbox_items", [])),  # type: ignore[arg-type]
        "workflows_count": len(book.get("workflows", [])),  # type: ignore[arg-type]
        "open_tasks": int(book.get("open_tasks", 0)),  # type: ignore[arg-type]
        "open_probes": int(book.get("open_probes", 0)),  # type: ignore[arg-type]
        "agent_tasks": agent_tasks,
    }


def _is_readable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        path.read_text(encoding="utf-8")
        return True
    except (OSError, UnicodeDecodeError):
        return False


def _has_attic_scripts(target: Path) -> bool:
    scripts_dir = target / ATTIC_DIR / "scripts"
    if not scripts_dir.is_dir():
        return False
    try:
        return any(p.is_file() and p.suffix == ".py" for p in scripts_dir.iterdir())
    except OSError:
        return False


def _agent_checkpoint_projection(agent_book: dict[str, Any]) -> dict[str, str | None] | None:
    """D3/O1 (adjudicated F6-A/F2-A): the checkpoint projection — goal/next
    of the MOST RECENT open row (timestamp order; ties → later book
    position). Shared by the inspect metrics and the repair report (one
    projection, two consumers). ``None`` when no open row carries a
    checkpoint. The USER book is never a projection source (privacy R6)."""
    rows = agent_book.get("rows") or []
    latest: dict[str, Any] | None = None
    for row in rows:
        if row.get("status") != "open":
            continue
        if latest is None or str(row.get("timestamp", "")) >= str(latest.get("timestamp", "")):
            latest = row
    if latest is None or not latest.get("checkpoint"):
        return None
    cp = latest["checkpoint"]
    return {"goal": cp.get("goal"), "next": cp.get("next")}


def _workability_assessment(
    target_res: Path,
    source_repo: Path | None,
    local_run: bool,
) -> dict[str, Any]:
    """D3/O1 (adjudicated F1-C, packet h-adea16f97d7b): the ORTHOGONAL
    workability dimension — required module set completeness vs the source
    product tree, index reachability (the index is GENERATED — absence is
    detectable and rebuildable), and the OPT-IN local run smoke. The 6-state
    verdict stays BYTE-COMPATIBLE; this dimension never changes it (the R2
    H2-B architectural precedent). NEVER executes deployed content unless
    ``local_run`` is explicitly True (the H3 never-execute doctrine governs
    inspection: no default execution, ever)."""
    checks: dict[str, Any] = {}
    missing: list[str] = []

    # modules — required set completeness vs the source product tree (the
    # presence-only _has_attic_scripts is NOT sufficient; hash-drift depth
    # stays flagged F7 — not consumed here per the adjudicated wording).
    source_scripts: Path | None = None
    if source_repo is not None:
        candidate = Path(source_repo) / "scripts"
        if candidate.is_dir():
            source_scripts = candidate
    deployed_dir = target_res / ATTIC_DIR / "scripts"
    if source_scripts is None:
        checks["modules"] = {"state": "unknown", "missing": []}
    else:
        required = {p.name for p in source_scripts.glob("*.py") if p.is_file()}
        present = (
            {p.name for p in deployed_dir.glob("*.py") if p.is_file()}
            if deployed_dir.is_dir()
            else set()
        )
        missing_modules = sorted(required - present)
        checks["modules"] = {
            "state": "missing" if missing_modules else "ok",
            "missing": missing_modules,
        }
        missing.extend(missing_modules)

    # index — .attic/index.md is GENERATED: absence is a recovery finding,
    # never a verdict change.
    index_ok = (target_res / ATTIC_DIR / "index.md").is_file()
    checks["index"] = {"state": "ok" if index_ok else "missing"}
    if not index_ok:
        missing.append(f"{ATTIC_DIR}/index.md")

    # local_run — OPT-IN smoke ONLY (the H3 doctrine: inspection never runs
    # deployed code by default).
    if not local_run:
        checks["local_run"] = {"state": "not_probed", "reason": None}
    else:
        entry = deployed_dir / "inspect_attic.py"
        if not entry.is_file():
            checks["local_run"] = {"state": "not_probed", "reason": "deployed entry absent"}
        else:
            try:
                proc = subprocess.run(  # noqa: S603 — opt-in adjudicated smoke
                    [sys.executable, str(entry), "--help"],
                    capture_output=True,
                    timeout=30,
                )
                checks["local_run"] = {
                    "state": "ok" if proc.returncode == 0 else "failed",
                    "reason": None if proc.returncode == 0 else f"exit {proc.returncode}",
                }
            except (OSError, subprocess.SubprocessError) as exc:
                checks["local_run"] = {"state": "error", "reason": str(exc)}

    negatives = (
        checks["index"]["state"] == "missing"
        or checks["modules"]["state"] == "missing"
        or checks["local_run"]["state"] in ("failed", "error")
    )
    affirmatives = (
        checks["modules"]["state"] == "ok" or checks["local_run"]["state"] == "ok"
    )
    state = "degraded" if negatives else ("workable" if affirmatives else "unknown")
    recovery_hint = (
        "repair_attic.py --target <workspace> "
        "(rebuilds the index and redeploys missing .attic/scripts modules; "
        "never overwrites user pages)"
        if state == "degraded"
        else None
    )
    return {
        "state": state,
        "checks": checks,
        "missing": missing,
        "recovery_hint": recovery_hint,
    }


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _compare_deployed_code(
    target_res: Path, source_res: Path, issues: list[str]
) -> dict[str, object]:
    """Best-effort deployed ``.attic/scripts`` vs source ``scripts`` comparison."""
    deployed_dir = target_res / ATTIC_DIR / "scripts"
    source_dir = source_res / "scripts"
    if not deployed_dir.is_dir() or not source_dir.is_dir():
        issues.append("code-vs-source comparison skipped: deployed or source scripts dir missing")
        return {"compared": False, "drifted": [], "reason": "deployed or source scripts directory missing"}
    drifted: list[str] = []
    try:
        for src in sorted(source_dir.glob("*.py")):
            # A24 auditor finding #6a (report §6: ONE delivery composition for
            # init, update, INSPECT and repair): the dev-side tool is never
            # expected in a deployed book, so it never counts as drift (a
            # remnant in an older book is check_update's legacy_components
            # report, not inspect drift).
            if is_attic_delivery_excluded(src.name):
                continue
            dep = deployed_dir / src.name
            if not dep.is_file():
                drifted.append(src.name)
                continue
            if _sha256_file(dep) != _sha256_file(src):
                drifted.append(src.name)
    except OSError as exc:
        issues.append(f"code-vs-source comparison degraded: {exc}")
        return {"compared": False, "drifted": sorted(drifted), "reason": f"probe failed: {exc}"}
    return {"compared": True, "drifted": sorted(drifted), "reason": None}


def structural_drift_inventory(
    target: Path,
    *,
    source_repo: Path | None = None,
) -> dict[str, object]:
    """Read-only structural drift inventory (v1.3 U2 F6, packet h-fe9300062ed3).

    Surfaces what the code-only update surface never sees: missing structural
    files (policies + books), missing ``.gitignore`` exclusion lines, the
    write-policy gate state (including the inactive reason), the
    ump-ordering exposure (bare wildcard in access.md — DATA only; verdicts
    stay in ``update_attic check``), and best-effort deployed-code vs source
    comparison when ``source_repo`` is provided.

    R5 contract: lock-free and best-effort — NEVER raises on corrupt or
    missing state; every degraded probe lands as an honest entry in
    ``issues``.
    """
    target_res = Path(target)
    issues: list[str] = []

    missing_components: list[str] = []
    for rel in STRUCTURAL_COMPONENTS:
        try:
            if not (target_res / rel).is_file():
                missing_components.append(rel)
        except OSError as exc:
            issues.append(f"component probe failed for {rel}: {exc}")

    intent_declared: list[str] = []
    try:
        intent_path = target_res / MIGRATION_INTENT_RELPATH
        if intent_path.is_file():
            raw = json.loads(intent_path.read_text(encoding="utf-8"))
            comps = raw.get("components") if isinstance(raw, dict) else None
            if isinstance(comps, dict):
                intent_declared = sorted(
                    key for key, value in comps.items()
                    if value == "intentionally-absent" and key in STRUCTURAL_COMPONENTS
                )
            else:
                issues.append(f"{MIGRATION_INTENT_RELPATH}: 'components' missing or not an object")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        issues.append(f"{MIGRATION_INTENT_RELPATH} unreadable: {exc}")

    gitignore_missing: list[str] = []
    try:
        gitignore_path = target_res / ".gitignore"
        if gitignore_path.is_file():
            text = gitignore_path.read_text(encoding="utf-8")
        else:
            text = ""
            if target_res.is_dir():
                issues.append(".gitignore absent — all exclusion lines reported missing")
        present = {line.strip() for line in text.replace("\r\n", "\n").split("\n")}
        gitignore_missing = [ln for ln in MIGRATION_GITIGNORE_LINES if ln not in present]
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(f".gitignore unreadable: {exc}")

    write_policy_info: dict[str, object]
    try:
        work_path = target_res / WORK_POLICY_RELPATH
        if not work_path.is_file():
            write_policy_info = {
                "state": "inactive",
                "reason": "policies/work.md absent — gate inactive",
            }
        else:
            spec = parse_work_policy(work_path)
            resolved = resolve_work_policy(spec)
            if resolved is None:
                write_policy_info = {
                    "state": "inactive",
                    "reason": "policies/work.md absent — gate inactive",
                }
            elif resolved == "deny" and spec.policy_error is not None:
                write_policy_info = {
                    "state": "invalid",
                    "reason": f"invalid work policy (fails closed to deny): {spec.policy_error}",
                }
            else:
                write_policy_info = {
                    "state": str(resolved),
                    "reason": f"deployed Write Policy: {resolved}",
                }
    except (OSError, ValueError) as exc:
        write_policy_info = {"state": "invalid", "reason": f"work policy probe failed: {exc}"}
        issues.append(f"work policy probe degraded: {exc}")

    ump_exposure: dict[str, object]
    try:
        access_policy = parse_access_policy(target_res / "policies" / "access.md")
        if access_policy.parse_error is not None:
            ump_exposure = {
                "wildcard_present": False,
                "unknown_model_policy": None,
                "note": (
                    f"access policy invalid/unreadable ({access_policy.parse_error}) "
                    "— exposure unknown"
                ),
            }
        else:
            wildcard = "*" in (access_policy.allowed_models or [])
            ump_exposure = {
                "wildcard_present": wildcard,
                "unknown_model_policy": access_policy.unknown_model_policy,
                "note": (
                    "bare wildcard in allowed_models: unknown/absent models take the "
                    "unknown_model_policy verdict (v1.3 U2 F3 — the wildcard is not "
                    "a policy bypass)"
                    if wildcard
                    else "explicit model allowlist — no wildcard exposure"
                ),
            }
    except (OSError, ValueError) as exc:
        ump_exposure = {
            "wildcard_present": False,
            "unknown_model_policy": None,
            "note": f"access policy probe failed: {exc}",
        }
        issues.append("ump exposure probe degraded (never raises)")

    if source_repo is None:
        code_vs_source: dict[str, object] = {
            "compared": False,
            "drifted": [],
            "reason": "no source_repo provided",
        }
    else:
        code_vs_source = _compare_deployed_code(target_res, Path(source_repo), issues)

    return {
        "schema_version": 1,
        "missing_components": missing_components,
        "intent_declared": intent_declared,
        "gitignore_missing_lines": gitignore_missing,
        "write_policy": write_policy_info,
        "ump_exposure": ump_exposure,
        "code_vs_source": code_vs_source,
        "issues": issues,
    }


def inspect_workspace(
    target: Path,
    *,
    harness: str | None = None,
    source_repo: Path | None = None,
    local_run: bool = False,
) -> dict[str, object]:
    """Inspect ``target`` without performing any filesystem writes.

    D3/O1 (adjudicated F1-C/F3/F6-A, packet h-adea16f97d7b): the result
    carries the ORTHOGONAL ``workability`` dimension (the 6-state verdict
    stays byte-compatible), the ``agent_tasks`` metrics block, and the
    read-only non-empty-target note. ``source_repo`` enables the module
    completeness check; ``local_run`` is the OPT-IN execution smoke (the
    H3 never-execute doctrine governs the default path)."""
    target_res = Path(target).resolve()
    attic_dir = target_res / ATTIC_DIR
    attic_json_path = attic_dir / "attic.json"
    agents_path = target_res / "AGENTS.md"
    boundaries_path = target_res / "policies" / "boundaries.md"
    access_path = target_res / "policies" / "access.md"
    index_path = attic_dir / "index.md"

    instructions_ok = _is_readable_file(agents_path)
    boundary_spec = parse_boundaries(boundaries_path)
    boundaries_ok = boundary_spec.policy_error is None
    access_policy = parse_access_policy(access_path)
    access_ok = access_policy.parse_error is None
    index_ok = index_path.is_file()
    scripts_ok = _has_attic_scripts(target_res)

    readiness = {
        "instructions": instructions_ok,
        "boundaries": boundaries_ok,
        "access": access_ok,
        "index": index_ok,
        "scripts": scripts_ok,
    }

    issues: list[str] = []
    metrics = _collect_metrics(target_res, issues)
    schema_version: int | None = None
    registered_harnesses: list[str] = []
    state: str

    if attic_json_path.exists():
        data: object = None
        json_err: str | None = None
        try:
            data = json.loads(attic_json_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            json_err = f"invalid .attic/attic.json: {exc}"

        if json_err is not None:
            issues.append(json_err)
            state = "PARTIAL_CORRUPTED"
        elif not isinstance(data, dict) or "schema_version" not in data:
            issues.append(".attic/attic.json must be a JSON object containing schema_version")
            state = "PARTIAL_CORRUPTED"
        else:
            raw_ver = data["schema_version"]
            if (
                isinstance(raw_ver, bool)
                or not isinstance(raw_ver, int)
                or raw_ver > SCHEMA_VERSION
                or raw_ver < 1
            ):
                if isinstance(raw_ver, int) and not isinstance(raw_ver, bool):
                    schema_version = raw_ver
                issues.append(
                    f"incompatible schema_version {raw_ver!r}; supported range is 1..{SCHEMA_VERSION}"
                )
                state = "INCOMPATIBLE_SCHEMA"
            else:
                schema_version = raw_ver
                critical_issues: list[str] = []
                if not instructions_ok:
                    critical_issues.append("missing or unreadable AGENTS.md")
                if not boundaries_ok:
                    critical_issues.append(
                        f"invalid policies/boundaries.md: {boundary_spec.policy_error}"
                    )
                if not access_ok:
                    critical_issues.append(
                        f"invalid policies/access.md: {access_policy.parse_error}"
                    )
                raw_harnesses = data.get("harnesses")
                if not isinstance(raw_harnesses, list) or not all(
                    isinstance(h, str) for h in raw_harnesses
                ):
                    critical_issues.append(
                        "invalid 'harnesses' in .attic/attic.json (expected list of strings)"
                    )
                else:
                    registered_harnesses = list(raw_harnesses)

                if critical_issues:
                    issues.extend(critical_issues)
                    state = "PARTIAL_CORRUPTED"
                else:
                    clean_harness = harness.strip() if isinstance(harness, str) else ""
                    if clean_harness and clean_harness not in registered_harnesses:
                        state = "HEALTHY_NEW_HARNESS"
                    else:
                        state = "HEALTHY_ACTIVE"
    else:
        if attic_dir.exists() or boundaries_path.exists():
            if attic_dir.exists():
                issues.append("incomplete attic: .attic/ exists without .attic/attic.json")
            if boundaries_path.exists():
                issues.append(
                    "incomplete attic: policies/boundaries.md exists without .attic/attic.json"
                )
            state = "PARTIAL_CORRUPTED"
        else:
            foreign = [m for m in _FOREIGN_MARKERS if (target_res / m).exists()]
            if foreign:
                for marker in foreign:
                    issues.append(f"foreign workspace marker present: {marker}")
                state = "FOREIGN_WORKSPACE"
            else:
                state = "NONE"

    # D3/O1 (adjudicated F1-C): the orthogonal workability dimension —
    # findings land in the issues lane (the R2 lane-shape precedent). Lane
    # findings are suppressed for NON-attic targets (NONE / FOREIGN_WORKSPACE
    # — the dimension is about a workspace's workability, not about random
    # folders); the workability dict itself stays honest for every target.
    # v1.4 Bug 5a (h-453151f67faf; OPERATOR-ADJUDICATED design change —
    # «Смена дизайна: state», recorded like the A7 Bug-5c re-adjudication):
    # the h-fe9300062ed3 orthogonality is OVERTURNED for ONE dimension — the
    # state verdict now REFLECTS verifiably MISSING deployed modules (the
    # degradation below). Every other workability metric stays orthogonal.
    workability = _workability_assessment(target_res, source_repo, local_run)
    if workability["state"] == "degraded" and state not in ("NONE", "FOREIGN_WORKSPACE"):
        if workability["checks"]["index"]["state"] == "missing":
            issues.append(
                "workability: .attic/index.md missing (generated surface — "
                "rebuildable via repair_attic)"
            )
        missing_modules = workability["checks"]["modules"]["missing"]
        if missing_modules:
            issues.append(
                "workability: missing deployed module(s): " + ", ".join(missing_modules)
            )
        local_run_check = workability["checks"]["local_run"]
        if local_run_check["state"] in ("failed", "error"):
            issues.append(
                f"workability: local run smoke {local_run_check['state']}: "
                f"{local_run_check['reason']}"
            )

    # v1.4 Bug 5a (OPERATOR-ADJUDICATED «Смена дизайна: state»): the state
    # verdict degrades to PARTIAL_CORRUPTED (EXISTING vocabulary, exit 1 —
    # a NEW state value would be a contract addition: STOP-and-ask per the
    # release) when the modules check PROVES deployed modules missing against
    # a provided source tree. Evidence path (disclosed): the workability
    # MODULES check — honest-unknown (no --source-repo -> comparison not run)
    # NEVER degrades; the degradation is symmetric across both healthy
    # states (design choice, disclosed). The issues lane above already names
    # the missing modules.
    if (
        state in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS")
        and workability["checks"]["modules"]["state"] == "missing"
    ):
        issues.append(
            "state verdict degraded to PARTIAL_CORRUPTED — deployed modules "
            "verifiably missing against source_repo (v1.4 Bug 5a design)"
        )
        state = "PARTIAL_CORRUPTED"

    # D3/O1 (adjudicated F3): the read-only non-empty-target note — state
    # and rc stay unchanged (NONE for an unmarked target, markers or not).
    try:
        nonempty_unmarked = (
            state == "NONE" and target_res.is_dir() and any(target_res.iterdir())
        )
    except OSError:
        nonempty_unmarked = False
    if nonempty_unmarked:
        issues.append(
            "non-empty target without attic markers — deliberate deployment "
            "requires init consent (--confirm-nonempty)"
        )

    return {
        "state": state,
        "target": target_res.as_posix(),
        "harness": harness,
        "schema_version": schema_version,
        "registered_harnesses": registered_harnesses,
        "readiness": readiness,
        "metrics": metrics,
        "issues": issues,
        # D3/O1 (adjudicated F1-C): orthogonal workability dimension.
        "workability": workability,
        # v1.3 U2 F6: read-only structural drift inventory (best-effort,
        # lock-free, never raises — the drift dimension stays orthogonal to
        # the state verdict; absence-degradation rides the workability
        # modules check per Bug 5a). v1.4 Bug 5b (h-453151f67faf): the
        # caller's source_repo is now THREADED — code_vs_source actually
        # runs when --source-repo is given (it never did from inspect).
        "structural_drift": structural_drift_inventory(
            target_res, source_repo=source_repo
        ),
    }


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[INSPECT-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="inspect_attic",
        description="Read-only workspace state inspector for meta-pc-corp.",
    )
    parser.add_argument("--target", default=".", help="Target workspace directory (default: .)")
    parser.add_argument("--harness", default=None, help="Active harness name")
    parser.add_argument(
        "--source-repo",
        default=None,
        help="D3/O1 (F1-C): product tree for the module completeness check "
        "(absent → the modules check is honestly 'unknown')",
    )
    parser.add_argument(
        "--check-local-run",
        action="store_true",
        help="D3/O1 (F1-C): OPT-IN local run smoke (executes the deployed "
        "entry with --help). NEVER probed without this flag (H3 doctrine).",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Read-only flag (inspect_attic is always strictly read-only)",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    target_path = Path(args.target).resolve()
    if not target_path.is_dir():
        return _emit_error(f"target directory does not exist: {target_path.as_posix()}", as_json=args.json, rc=2)

    result = inspect_workspace(
        target_path,
        harness=args.harness,
        source_repo=Path(args.source_repo) if args.source_repo else None,
        local_run=bool(args.check_local_run),
    )
    rc = _EXIT_CODES.get(str(result["state"]), 2)

    if args.json:
        payload: dict[str, Any] = {**result, "rc": rc}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        readiness_str = ", ".join(
            f"{k}={'ok' if v else 'missing'}" for k, v in result["readiness"].items()  # type: ignore[union-attr]
        )
        print(f"[INSPECT] state={result['state']} target={result['target']} rc={rc}")
        print(f"  readiness: {readiness_str}")
        if result["issues"]:
            for issue in result["issues"]:  # type: ignore[attr-defined]
                print(f"  issue: {issue}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
