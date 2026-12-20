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
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import ATTIC_DIR, SCHEMA_VERSION
    from scripts._workpolicy import (
        WORK_POLICY_RELPATH,
        parse_work_policy,
        resolve_work_policy,
    )
    from scripts.build_index import collect_book_state
    from scripts.check_access import parse_access_policy
    from scripts.check_boundaries import parse_boundaries
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import ATTIC_DIR, SCHEMA_VERSION
    from scripts._workpolicy import (
        WORK_POLICY_RELPATH,
        parse_work_policy,
        resolve_work_policy,
    )
    from scripts.build_index import collect_book_state
    from scripts.check_access import parse_access_policy
    from scripts.check_boundaries import parse_boundaries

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


def inspect_workspace(target: Path, *, harness: str | None = None) -> dict[str, object]:
    """Inspect ``target`` without performing any filesystem writes."""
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

    return {
        "state": state,
        "target": target_res.as_posix(),
        "harness": harness,
        "schema_version": schema_version,
        "registered_harnesses": registered_harnesses,
        "readiness": readiness,
        "metrics": metrics,
        "issues": issues,
        # v1.3 U2 F6: read-only structural drift inventory (best-effort,
        # lock-free, never raises — orthogonal to the state verdict).
        "structural_drift": structural_drift_inventory(target_res),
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

    result = inspect_workspace(target_path, harness=args.harness)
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
