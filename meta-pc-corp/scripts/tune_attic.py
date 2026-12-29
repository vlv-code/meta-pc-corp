#!/usr/bin/env python3
"""Friction analyzer and atomic, snapshot-backed Red-Zone batch tuner CLI.

Backlog §7 (Step 17) apply controls — design decisions (the contract):

- **Plan binding (``--confirm-sha256``).** The CLI apply surface requires
  ``--confirm-sha256 <plan_sha256>``: the SHA-256 of the plan file's RAW
  bytes (what ``sha256sum``/``certutil`` compute directly), binding operator
  approval to the exact file. The library verifies a supplied confirmation
  against the very bytes it parses (single read — no re-read race); a
  mismatch refuses as ``REFUSED_CONFIRM`` naming the actual plan hash.
  The confirmation is REQUIRED in the LIBRARY too (s2 enforcement,
  Assignment 4): a direct library call without one fails closed as
  ``REFUSED_CONFIRM`` — the former "bare calls stay backward compatible"
  posture is retired, and the Red-Zone e2e pin passes the hash (sanctioned
  edit #1, adjudicated).
- **TOCTOU guard (per-entry ``base_sha256``).** Plan entries may declare
  ``base_sha256``: the canonical (CRLF/CR -> LF normalized) SHA-256 of the
  target's expected pre-image — the same hashing primitive and convention
  as the tool lifecycle cards (``scripts/_toolcards.canonical_sha256``), so
  a tune apply that mutates a carded tool leaves its card diverged and
  ``unverified_modified`` surfaces naturally on the next index/recall/scan
  read (no new coupling beyond the shared primitive). Verification runs in
  pre-flight, BEFORE any snapshot or write: any drift — including a declared
  base for a missing/unreadable file — refuses the WHOLE plan as
  ``REFUSED_TOCTOU`` naming every drifted target (batch atomicity preserved;
  no partial application). Invalid hex is a malformed-plan ``ERROR``.
- **Red-Zone Policy gate.** The effective policy resolved from the deployed
  ``policies/boundaries.md`` (``resolve_red_policy``, fail-closed to deny on
  parse error) gates apply: ``deny`` refuses as ``REFUSED_RED_POLICY``
  unless ``ATTIC_ALLOW_RED_ZONE`` is exported and exactly ``"1"`` (the
  sanctioned operator override — explicit only, never implicit). Exercising
  the override is logged for honest visibility: the result and the apply
  report carry ``red_zone_override: true``, and the CLI status line marks it.
  A workspace without boundaries.md has no directive to enforce (the
  pre-existing red-target validation still fails closed there).
- **Recovery state machine (snapshot manifest).** ``manifest.json`` gains a
  ``state`` field: ``IN_PROGRESS`` (written before the first target edit)
  -> ``APPLIED`` (all edits written) or ``ROLLED_BACK`` (write-error rollback
  — ``failed_path`` recorded — or operator ``restore``, which marks it too).
  A crash between states leaves ``IN_PROGRESS`` legible on disk: re-apply
  refuses honestly (``REFUSED_EXISTS`` + ``manifest_state``) pointing at
  ``tune_attic restore --plan <manifest>`` as the recovery path (restore
  rewrites the pre-apply bytes from the snapshot and marks ``ROLLED_BACK``;
  re-apply then needs a fresh confirmation). Idempotent resume is
  deliberately NOT offered — honest refusal plus a tested recovery path is
  the simpler, safer contract.
"""
from __future__ import annotations

import argparse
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
        utc_now_iso,
        workspace_lock,
    )
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._toolcards import canonical_sha256
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index, collect_book_state
    from scripts.check_access import parse_access_policy
    from scripts.check_boundaries import (
        BoundarySpec,
        classify_path,
        parse_boundaries,
        resolve_red_policy,
    )
    from scripts.compact_memory import compact_experience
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
    from scripts._privacy import Finding, PrivacyRefusal, sanitize_or_refuse
    from scripts._toolcards import canonical_sha256
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.build_index import build_index, collect_book_state
    from scripts.check_access import parse_access_policy
    from scripts.check_boundaries import (
        BoundarySpec,
        classify_path,
        parse_boundaries,
        resolve_red_policy,
    )
    from scripts.compact_memory import compact_experience

_PLAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_RED_ZONE_OVERRIDE_ENV = "ATTIC_ALLOW_RED_ZONE"
_STATIC_ALLOWED_EXACT = frozenset({"AGENTS.md", ".gitignore"})
_FORBIDDEN_TUNING_EXACT = frozenset({
    ATTIC_DIR,
    ".claude",
    ".codex",
    ".cursor",
    ".gemini",
    ".github/hooks",
})
_FORBIDDEN_TUNING_PREFIXES = (
    f"{ATTIC_DIR}/",
    ".claude/",
    ".codex/",
    ".cursor/",
    ".gemini/",
    ".github/hooks/",
)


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


def _validate_plan_id(raw_id: object) -> str | None:
    if not isinstance(raw_id, str):
        return None
    cleaned = raw_id.strip()
    if not cleaned or ".." in cleaned or not _PLAN_ID_RE.match(cleaned):
        return None
    return cleaned


def _is_allowed_tuning_target(rel: str, boundary_spec: BoundarySpec | None) -> bool:
    rel_lower = rel.lower()
    if rel_lower in _FORBIDDEN_TUNING_EXACT or rel_lower.startswith(_FORBIDDEN_TUNING_PREFIXES):
        return False
    if rel in _STATIC_ALLOWED_EXACT or rel.startswith("policies/"):
        return True
    if boundary_spec is not None and boundary_spec.policy_error is None:
        return classify_path(rel, boundary_spec) == "red"
    return False


def _validate_policy_content(rel: str, content: str) -> str | None:
    if rel not in ("policies/boundaries.md", "policies/access.md", "policies/work.md"):
        return None
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_file = Path(tmp_dir) / Path(rel).name
        tmp_file.write_text(content, encoding="utf-8", newline="\n")
        if rel == "policies/boundaries.md":
            spec = parse_boundaries(tmp_file)
            if spec.policy_error:
                return spec.policy_error
            if not (spec.green or spec.yellow or spec.red):
                return "boundaries.md must define at least one zone rule"
        elif rel == "policies/access.md":
            pol = parse_access_policy(tmp_file)
            if pol.parse_error:
                return pol.parse_error
        elif rel == "policies/work.md":
            # A45-W2 (§3): the Maintenance Mode directive is validated BEFORE
            # the plan applies — a malformed/empty/repeated/contradictory/
            # unknown directive blocks the switch (a policy error is NEVER
            # consent; automatic authority is never installed by a broken
            # directive). The Write-Policy verdict itself keeps its existing
            # fail-closed resolve semantics (not expanded here).
            from scripts._workpolicy import parse_work_policy

            spec = parse_work_policy(tmp_file)
            if spec.mode_error:
                return spec.mode_error
    return None


def analyze_friction(root: Path) -> dict[str, object]:
    """Return read-only friction summary across book state, experience tables, and reports."""
    root_res = Path(root).resolve()
    state = collect_book_state(root_res)
    compaction = compact_experience(root_res, dry_run=True)
    comp_files = compaction.get("files", {})
    if not isinstance(comp_files, dict):
        comp_files = {}

    def _rows_for(rel: str) -> int:
        entry = comp_files.get(rel)
        if isinstance(entry, dict):
            return int(entry.get("total_rows", 0))
        return 0

    reports_dir = root_res / ATTIC_DIR / "reports"
    curate_count = 0
    tune_count = 0
    if reports_dir.is_dir():
        for entry in reports_dir.iterdir():
            if not entry.is_file() or entry.suffix.lower() != ".json":
                continue
            if entry.name.startswith("curate-"):
                curate_count += 1
            elif entry.name.startswith("tune-"):
                tune_count += 1

    return {
        "status": "OK",
        "inbox_count": len(state.get("inbox_items", [])),  # type: ignore[arg-type]
        "draft_count": len(state.get("draft_scripts", [])),  # type: ignore[arg-type]
        "stale_recipes": list(state.get("stale_recipes", [])),  # type: ignore[arg-type]
        "open_probes": int(state.get("open_probes", 0)),  # type: ignore[arg-type]
        "experience_counts": {
            "solutions": _rows_for("experience/solutions.md"),
            "failures": _rows_for("experience/failures.md"),
            "observations": _rows_for("experience/observations.md"),
        },
        "compaction": compaction,
        "report_counts": {
            "curate": curate_count,
            "tune": tune_count,
            "total": curate_count + tune_count,
        },
    }


def _load_json_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    target = Path(path)
    if not target.is_file():
        return None, f"file does not exist: {target}"
    try:
        raw = target.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"invalid JSON in {target}: {exc}"
    if not isinstance(data, dict):
        return None, f"JSON root must be an object in {target}"
    return data, None


def _rollback_entries(
    root_res: Path,
    snapshot_dir: Path,
    entries: list[dict[str, Any]],
) -> list[str]:
    rolled_back: list[str] = []
    for entry in reversed(entries):
        rel = str(entry["path"])
        dest = root_res / rel
        if entry["existed"]:
            snap_file = snapshot_dir / str(entry["snapshot_file"])
            raw_bytes = snap_file.read_bytes()
            try:
                text = raw_bytes.decode("utf-8").replace("\r\n", "\n")
                atomic_write_text(dest, text)
            except UnicodeDecodeError:
                _atomic_write_bytes(dest, raw_bytes)
        else:
            if dest.exists():
                dest.unlink()
        rolled_back.append(rel)
    return rolled_back


@workspace_lock
def apply_tune_plan(
    root: Path,
    plan_path: Path,
    *,
    confirm_sha256: str | None = None,
    write_log: dict[str, object] | None = None,
    confirm: bool = False,
) -> dict[str, object]:
    """Validate, snapshot, and atomically apply a batch Red-Zone tuning plan.

    ``confirm_sha256`` (REQUIRED, s2 library enforcement): must equal the
    SHA-256 of the plan file's raw bytes — verified against the exact bytes
    parsed here (single read, no re-read race). ``None`` (a bare call) fails
    closed as ``REFUSED_CONFIRM``; the CLI apply surface always supplies it
    (``--confirm-sha256`` is required). The RAW-bytes convention is the one
    ``sha256sum``/``certutil`` compute directly (the per-entry ``base_sha256``
    keeps the CANONICAL convention — see the module docstring).

    ``write_log`` (v1.2 §B / s2, optional keyword): a Write-Policy
    authorization fragment merged into the apply report for honest
    visibility; a pre-computed fragment passed by the caller is simply
    merged, byte-identical report when no fragment. History (re-adjudicated
    in A16): the Write-Policy directive gate stayed CLI-side under the
    Assignment-4 adjudication (the s2 library binding was the
    ``confirm_sha256`` operator hash); the operator ruling (a) — wave-6
    library-enforcement expansion, packet ``h-6c7833a566d6`` — supersedes
    that: the directive gate is now enforced HERE as well, fail-closed,
    before any plan read (JC-5 ordering; ``restore_tune_plan`` is the
    in-module precedent). The CLI keeps its own gate (two-layer,
    defense-in-depth) and passes ``confirm`` through; the s2
    ``confirm_sha256`` binding is UNTOUCHED. The e2e authorizes its apply
    mutation via the env override under sanctioned pin edit #4
    (``h-7304c7f1c362``).
    """
    root_res = Path(root).resolve()
    # s4 family, A16 expansion (wave 6, operator ruling (a) — supersedes the
    # Assignment-4 CLI-side adjudication): the Write-Policy directive gate is
    # enforced HERE, fail-closed — a bare call refuses before any plan read,
    # sha verification, or mutation (the CLI keeps its own gate and passes
    # confirm through; restore_tune_plan is the in-module precedent; the s2
    # confirm_sha256 binding is UNTOUCHED — sanction condition).
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])

    try:
        raw_plan = Path(plan_path).read_bytes()
    except OSError as exc:
        return {"status": "ERROR", "reason": f"cannot read plan file: {exc}"}
    plan_sha = hashlib.sha256(raw_plan).hexdigest()

    # s2 (library enforcement, Assignment 4): confirm_sha256 is REQUIRED — a
    # bare library call fails closed. The CLI apply surface always supplies it
    # (--confirm-sha256); the Red-Zone e2e pin passes it (sanctioned edit #1).
    if confirm_sha256 is None:
        return {
            "status": "REFUSED_CONFIRM",
            "plan_sha256": plan_sha,
            "reason": (
                "operator confirmation required: confirm_sha256 must equal the "
                "SHA-256 of the plan file's raw bytes — the operator binding is "
                "enforced in the LIBRARY, not only on the CLI (bare calls fail "
                "closed)"
            ),
        }
    provided = str(confirm_sha256).strip()
    if not _SHA256_HEX_RE.match(provided):
        return {
            "status": "REFUSED_CONFIRM",
            "reason": "--confirm-sha256 must be a 64-char hex digest",
        }
    if provided.lower() != plan_sha:
        return {
            "status": "REFUSED_CONFIRM",
            "plan_sha256": plan_sha,
            "reason": (
                "plan file hash does not match operator confirmation "
                "(tamper or wrong file)"
            ),
        }

    try:
        plan_data = json.loads(raw_plan.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"status": "ERROR", "reason": f"invalid JSON in plan file: {exc}"}
    if not isinstance(plan_data, dict):
        return {"status": "ERROR", "reason": "JSON root must be an object in plan file"}

    plan_id = _validate_plan_id(plan_data.get("plan_id"))
    if plan_id is None:
        return {
            "status": "ERROR",
            "reason": "plan_id must be a non-empty safe slug [A-Za-z0-9._-]",
        }

    raw_edits = plan_data.get("edits")
    if not isinstance(raw_edits, list) or not raw_edits:
        return {"status": "ERROR", "plan_id": plan_id, "reason": "edits must be a non-empty list"}

    boundaries_path = root_res / "policies" / "boundaries.md"
    boundary_spec = parse_boundaries(boundaries_path) if boundaries_path.is_file() else None

    # Backlog §7: Red-Zone Policy gate — a deployed `deny` refuses apply
    # unless the sanctioned operator override is explicitly exported; the
    # resolved policy fails closed to deny on a corrupt boundaries.md.
    red_zone_override = False
    if boundary_spec is not None:
        effective_policy = resolve_red_policy(boundary_spec)
        if effective_policy == "deny":
            if os.environ.get(_RED_ZONE_OVERRIDE_ENV) == "1":
                red_zone_override = True
            else:
                return {
                    "status": "REFUSED_RED_POLICY",
                    "plan_id": plan_id,
                    "red_policy": effective_policy,
                    "reason": (
                        "Red-Zone Policy: deny — apply refused; export "
                        "ATTIC_ALLOW_RED_ZONE=1 explicitly to override "
                        "(the exercise is logged in the result and report)"
                    ),
                }

    # Pre-flight validation BEFORE touching any file on disk
    normalized_edits: list[tuple[str, str]] = []
    seen_paths: set[str] = set()
    drifted: list[dict[str, str]] = []

    for idx, item in enumerate(raw_edits):
        if not isinstance(item, dict):
            return {
                "status": "ERROR",
                "plan_id": plan_id,
                "reason": f"edit[{idx}] must be an object",
            }
        raw_path = item.get("path")
        raw_content = item.get("content")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return {
                "status": "ERROR",
                "plan_id": plan_id,
                "reason": f"edit[{idx}].path must be a non-empty string",
            }
        if not isinstance(raw_content, str):
            return {
                "status": "ERROR",
                "plan_id": plan_id,
                "reason": f"edit[{idx}].content must be a string",
            }

        try:
            rel = normalize_relpath(raw_path, root_res)
        except ValueError as exc:
            return {
                "status": "REFUSED_PATH",
                "plan_id": plan_id,
                "path": raw_path,
                "reason": f"path traversal rejected: {exc}",
            }

        if rel in seen_paths:
            return {
                "status": "REFUSED_PATH",
                "plan_id": plan_id,
                "path": rel,
                "reason": f"duplicate target path in plan: {rel}",
            }
        seen_paths.add(rel)

        if not _is_allowed_tuning_target(rel, boundary_spec):
            return {
                "status": "REFUSED_PATH",
                "plan_id": plan_id,
                "path": rel,
                "reason": f"path is not an allowed Red-Zone tuning target: {rel}",
            }

        content_lf = raw_content.replace("\r\n", "\n").replace("\r", "\n")
        try:
            sanitize_or_refuse(content_lf, profile="corp-attic")
        except PrivacyRefusal as exc:
            return {
                "status": "REFUSED_PRIVACY",
                "plan_id": plan_id,
                "path": rel,
                "findings": _serialize_findings(exc.findings),
                "reason": str(exc),
            }

        policy_err = _validate_policy_content(rel, content_lf)
        if policy_err:
            return {
                "status": "REFUSED_POLICY",
                "plan_id": plan_id,
                "path": rel,
                "reason": f"policy validation failed for {rel}: {policy_err}",
            }

        # Backlog §7 TOCTOU guard: a declared base_sha256 must match the
        # on-disk canonical hash at apply time. All drift is collected and
        # refused below, before any snapshot or write (batch atomicity).
        raw_base = item.get("base_sha256")
        if raw_base is not None:
            if not isinstance(raw_base, str) or not _SHA256_HEX_RE.match(raw_base.strip()):
                return {
                    "status": "ERROR",
                    "plan_id": plan_id,
                    "path": rel,
                    "reason": f"edit[{idx}].base_sha256 must be a 64-char hex digest",
                }
            expected_base = raw_base.strip().lower()
            disk_hash = canonical_sha256(root_res / rel)
            if disk_hash is None or disk_hash != expected_base:
                drifted.append(
                    {
                        "path": rel,
                        "expected_sha256": expected_base,
                        "actual": disk_hash if disk_hash is not None else "missing-or-unreadable",
                    }
                )

        normalized_edits.append((rel, content_lf))

    if drifted:
        return {
            "status": "REFUSED_TOCTOU",
            "plan_id": plan_id,
            "drifted_paths": [entry["path"] for entry in drifted],
            "drift": drifted,
            "reason": (
                "plan base_sha256 drifted from the on-disk content for: "
                + ", ".join(entry["path"] for entry in drifted)
                + " — nothing was modified; re-author the plan against current bytes"
            ),
        }

    # Create snapshot BEFORE applying edits (fail closed if snapshot already exists)
    snapshot_rel = f"{ATTIC_DIR}/reports/snapshots/{plan_id}"
    snapshot_dir = root_res / snapshot_rel
    manifest_rel_path = snapshot_dir / "manifest.json"
    if manifest_rel_path.exists():
        existing_state: str | None = None
        prior_manifest, _prior_err = _load_json_dict(manifest_rel_path)
        if prior_manifest is not None:
            raw_state = prior_manifest.get("state")
            if isinstance(raw_state, str) and raw_state.strip():
                existing_state = raw_state.strip()
        result: dict[str, object] = {
            "status": "REFUSED_EXISTS",
            "plan_id": plan_id,
            "snapshot_dir": snapshot_rel,
            "reason": f"snapshot already exists for plan_id: {plan_id}",
        }
        if existing_state is not None:
            result["manifest_state"] = existing_state
        if existing_state == "IN_PROGRESS":
            # Crash-recovery legibility: the manifest says a previous apply
            # died mid-flight. The recovery path is restore, never resume.
            result["reason"] = (
                f"snapshot already exists for plan_id: {plan_id} in state "
                f"IN_PROGRESS (a previous apply likely crashed mid-flight) — "
                f"recover with: tune_attic restore --plan <manifest.json>, "
                f"then re-apply with a fresh --confirm-sha256"
            )
        return result
    snapshot_entries: list[dict[str, Any]] = []

    for rel, _ in normalized_edits:
        target_file = root_res / rel
        if target_file.is_file():
            snap_sub = f"files/{rel}"
            _atomic_write_bytes(snapshot_dir / snap_sub, target_file.read_bytes())
            snapshot_entries.append({"path": rel, "existed": True, "snapshot_file": snap_sub})
        else:
            snapshot_entries.append({"path": rel, "existed": False, "snapshot_file": None})

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "plan_id": plan_id,
        "created_at": utc_now_iso(),
        # Backlog §7 recovery state machine: IN_PROGRESS before the first
        # target edit; APPLIED / ROLLED_BACK after. A crash leaves IN_PROGRESS
        # legible on disk (see the REFUSED_EXISTS branch above).
        "state": "IN_PROGRESS",
        "entries": snapshot_entries,
    }
    atomic_write_text(
        manifest_rel_path,
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
    )

    # Apply edits atomically; roll back all prior edits on any write error
    applied_entries: list[dict[str, Any]] = []
    for idx, (rel, content_lf) in enumerate(normalized_edits):
        try:
            atomic_write_text(root_res / rel, content_lf)
            applied_entries.append(snapshot_entries[idx])
        except Exception as exc:  # noqa: BLE001 - intentional fail-safe rollback on any write failure
            rolled = _rollback_entries(root_res, snapshot_dir, applied_entries)
            manifest["state"] = "ROLLED_BACK"
            manifest["rolled_back_at"] = utc_now_iso()
            manifest["failed_path"] = rel
            manifest["error"] = str(exc)
            atomic_write_text(
                manifest_rel_path,
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            )
            return {
                "status": "ROLLED_BACK",
                "plan_id": plan_id,
                "failed_path": rel,
                "error": str(exc),
                "rolled_back_paths": rolled,
            }

    manifest["state"] = "APPLIED"
    manifest["applied_at"] = utc_now_iso()
    atomic_write_text(
        manifest_rel_path,
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
    )

    if (root_res / ATTIC_DIR).is_dir():
        build_index(root_res, write=True)

    applied_paths = [rel for rel, _ in normalized_edits]
    report_rel = f"{ATTIC_DIR}/reports/tune-apply-{plan_id}.json"
    report_payload = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "tune-apply",
        "plan_id": plan_id,
        "generated_at": utc_now_iso(),
        "applied_paths": applied_paths,
        "snapshot_dir": snapshot_rel,
        # Backlog §7 audit trail: the approved plan hash and whether the
        # sanctioned Red-Zone override was exercised.
        "plan_sha256": plan_sha,
        "red_zone_override": red_zone_override,
        # v1.2 §B (s2): Write-Policy authorization log (empty when the gate
        # is inactive or no authorization was exercised via the CLI surface).
        **(write_log or {}),
    }
    atomic_write_text(
        root_res / report_rel,
        json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n",
    )

    return {
        "status": "APPLIED",
        "plan_id": plan_id,
        "applied_paths": applied_paths,
        "snapshot_dir": snapshot_rel,
        "report_path": report_rel,
        "plan_sha256": plan_sha,
        "red_zone_override": red_zone_override,
    }


@workspace_lock
def restore_tune_plan(root: Path, plan_path: Path, *, confirm: bool = False) -> dict[str, object]:
    """Restore workspace files to their pre-apply snapshot for a tune plan or manifest.

    v1.4 A14 Phase-2 (C4-full, audit L38 «проверено»): the restore bypasses
    are plugged — (1) the snapshot directory is CONTAINED under
    ``.attic/reports/snapshots/`` (a forged manifest from an arbitrary disk
    directory can no longer drive the restore); (2) every restored payload
    is VALIDATED before ANY write (privacy gate + policy-content schema —
    validate-all-then-write atomicity, payload shapes mirroring apply).
    Non-UTF8 payloads are refused: they cannot be validated (fail closed —
    the pre-fix raw-bytes fallback carried unverifiable content straight
    into the Red Zone).

    Gate placement (v1.4 A15 JC-5 FINAL — the operator-menu decision on
    the A14 judgment call 5): the deployed-workspace Write-Policy
    directive gate is enforced IN THE LIBRARY (s4 in-library enforcement,
    mirrors ``migrate_ids``: ``authorize_write(confirm, scope="general")``
    — flag or env; a bare call under deny is REFUSED before any plan read
    or mutation) AND the CLI gate is KEPT — the two-layer end-state is the
    migrate_ids shape (CLI authorize_write -> confirm passthrough ->
    library authorize_write). History: the A14 interim shape kept the
    directive gate CLI-only because the Red-Zone e2e pinned the bare
    library call; JC-5 moved the gate library-side with the SANCTIONED
    single e2e pin edit (env-authorization wrapper, promote_draft
    precedent). The containment + validation layers are UNCHANGED — they
    cover the audit's forged/external-snapshot probe shape at every
    caller (locality: apply/promote/migrate semantics untouched).
    """
    root_res = Path(root).resolve()
    # JC-5 (A15): library-side Write-Policy directive gate — scope=general
    # (flag or env); the refusal names BOTH authorization paths and
    # precedes any mutation (the s4 enforcement pattern, mirrors
    # migrate_ids — two-layer with the CLI gate, kept as
    # defense-in-depth).
    auth = authorize_write(root_res, confirm=confirm, scope="general")
    if not auth["allowed"]:
        return dict(auth["refusal"])
    data, load_err = _load_json_dict(Path(plan_path))
    if load_err or data is None:
        return {"status": "ERROR", "reason": load_err or "invalid JSON"}

    plan_id = _validate_plan_id(data.get("plan_id"))
    if plan_id is None:
        return {"status": "ERROR", "reason": "missing or invalid plan_id"}

    if isinstance(data.get("entries"), list):
        manifest = data
        snapshot_dir = Path(plan_path).resolve().parent
    else:
        snapshot_dir = root_res / ATTIC_DIR / "reports" / "snapshots" / plan_id
        manifest_path = snapshot_dir / "manifest.json"
        manifest, m_err = _load_json_dict(manifest_path)
        if m_err or manifest is None:
            return {"status": "ERROR", "plan_id": plan_id, "reason": m_err or "missing manifest"}

    raw_entries = manifest.get("entries")
    if not isinstance(raw_entries, list):
        return {"status": "ERROR", "plan_id": plan_id, "reason": "invalid snapshot manifest entries"}

    boundaries_path = root_res / "policies" / "boundaries.md"
    boundary_spec = parse_boundaries(boundaries_path) if boundaries_path.is_file() else None

    snapshot_dir_resolved = snapshot_dir.resolve()
    # C4-full (2): containment — the audit's forged-manifest probe drove the
    # restore from an arbitrary directory; the snapshot tree lives strictly
    # under <root>/.attic/reports/snapshots (apply writes manifests there).
    canonical_snapshots = (root_res / ATTIC_DIR / "reports" / "snapshots").resolve()
    try:
        snapshot_dir_resolved.relative_to(canonical_snapshots)
    except ValueError:
        return {
            "status": "REFUSED_PATH",
            "plan_id": plan_id,
            "reason": "snapshot directory outside .attic/reports/snapshots (C4-full containment)",
        }
    validated_entries: list[dict[str, Any]] = []
    for entry in raw_entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            return {"status": "ERROR", "plan_id": plan_id, "reason": "malformed manifest entry"}
        try:
            rel = normalize_relpath(entry["path"], root_res)
        except ValueError as exc:
            return {
                "status": "REFUSED_PATH",
                "plan_id": plan_id,
                "path": str(entry.get("path")),
                "reason": f"path traversal in manifest: {exc}",
            }
        if not _is_allowed_tuning_target(rel, boundary_spec):
            return {
                "status": "REFUSED_PATH",
                "plan_id": plan_id,
                "path": rel,
                "reason": f"manifest path is not an allowed tuning target: {rel}",
            }
        snap_file: Path | None = None
        if entry.get("existed"):
            snap_rel = entry.get("snapshot_file")
            if not isinstance(snap_rel, str) or not snap_rel.strip():
                return {"status": "ERROR", "plan_id": plan_id, "reason": f"missing snapshot_file for {rel}"}
            snap_file = (snapshot_dir_resolved / snap_rel).resolve()
            try:
                snap_file.relative_to(snapshot_dir_resolved)
            except ValueError:
                return {"status": "REFUSED_PATH", "plan_id": plan_id, "reason": "snapshot traversal rejected"}
            if not snap_file.is_file():
                return {"status": "ERROR", "plan_id": plan_id, "reason": f"missing snapshot file: {snap_rel}"}
        validated_entries.append({"path": rel, "existed": bool(entry.get("existed")), "snap_file": snap_file})

    # C4-full (3): validate-all-then-write — every payload passes the privacy
    # gate + policy-content schema BEFORE any byte lands (batch atomicity;
    # the pre-fix loop wrote each entry unvalidated as it reached it).
    staged: list[tuple[str, str | None]] = []  # (rel, text | None=unlink)
    for entry in validated_entries:
        rel = str(entry["path"])
        if not entry["existed"]:
            staged.append((rel, None))
            continue
        snap_file = entry["snap_file"]
        assert isinstance(snap_file, Path)
        raw_bytes = snap_file.read_bytes()
        try:
            text = raw_bytes.decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return {
                "status": "REFUSED_ENCODING",
                "plan_id": plan_id,
                "path": rel,
                "reason": f"snapshot payload for {rel} is not UTF-8 text — cannot validate (fail closed)",
            }
        try:
            sanitize_or_refuse(text, profile="corp-attic")
        except PrivacyRefusal as exc:
            return {
                "status": "REFUSED_PRIVACY",
                "plan_id": plan_id,
                "path": rel,
                "findings": _serialize_findings(exc.findings),
                "reason": str(exc),
            }
        policy_err = _validate_policy_content(rel, text)
        if policy_err:
            return {
                "status": "REFUSED_POLICY",
                "plan_id": plan_id,
                "path": rel,
                "reason": f"policy validation failed for {rel}: {policy_err}",
            }
        staged.append((rel, text))
    restored_paths: list[str] = []
    for rel, text in staged:
        dest = root_res / rel
        if text is None:
            if dest.exists():
                dest.unlink()
        else:
            atomic_write_text(dest, text)
        restored_paths.append(rel)

    # Backlog §7 recovery state machine: a successful restore IS a rollback —
    # mark the manifest (best effort, reported honestly when it cannot be).
    manifest_state_updated = False
    manifest_path = snapshot_dir_resolved / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest_data, _m_err = _load_json_dict(manifest_path)
            if manifest_data is not None:
                manifest_data["state"] = "ROLLED_BACK"
                manifest_data["rolled_back_at"] = utc_now_iso()
                atomic_write_text(
                    manifest_path,
                    json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n",
                )
                manifest_state_updated = True
        except (OSError, UnicodeDecodeError, ValueError):
            manifest_state_updated = False

    if (root_res / ATTIC_DIR).is_dir():
        build_index(root_res, write=True)

    return {
        "status": "RESTORED",
        "plan_id": plan_id,
        "restored_paths": restored_paths,
        "manifest_state_updated": manifest_state_updated,
    }


def _emit_error(message: str, *, as_json: bool, rc: int = 2) -> int:
    if as_json:
        print(json.dumps({"status": "ERROR", "error": message, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        sys.stderr.write(f"[TUNE-ERROR] {message}\n")
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tune_attic",
        description="Friction analyzer and batch Red-Zone tuner for meta-pc-corp.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="Inspect workspace friction metrics (read-only)")
    p_analyze.add_argument("--root", default=None, help="Attic workspace root")
    p_analyze.add_argument("--json", action="store_true", help="Emit JSON output")

    p_apply = sub.add_parser("apply", help="Apply a JSON batch Red-Zone tune plan")
    p_apply.add_argument("--root", default=None, help="Attic workspace root")
    p_apply.add_argument("--plan", required=True, help="Path to JSON tune plan")
    p_apply.add_argument(
        "--confirm-sha256",
        required=True,
        metavar="PLAN_SHA256",
        help="SHA-256 (hex) of the plan file's raw bytes — binds operator "
        "approval to this exact plan; a mismatch refuses (backlog §7). "
        "Missing -> fail-closed usage error (rc=2).",
    )
    p_apply.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for this apply under `Write Policy: deny`; logged in the result and "
        "the apply report.",
    )
    p_apply.add_argument("--json", action="store_true", help="Emit JSON output")

    p_restore = sub.add_parser("restore", help="Restore a previously applied tune plan from snapshot")
    p_restore.add_argument("--root", default=None, help="Attic workspace root")
    p_restore.add_argument("--plan", required=True, help="Path to JSON tune plan or snapshot manifest.json")
    p_restore.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.4 C4-full): explicit "
        "consent for this restore under `Write Policy: deny`; the library "
        "gate decides (the refusal precedes any plan read/write).",
    )
    p_restore.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    root = Path(args.root).resolve() if args.root else (find_attic_root() or Path.cwd().resolve())
    if not root.is_dir():
        return _emit_error(f"root directory does not exist: {root}", as_json=args.json, rc=2)

    try:
        if args.command == "analyze":
            result = analyze_friction(root)
        elif args.command == "apply":
            # v1.2 §B (s2) + A16 (wave 6, operator ruling (a) — supersedes the
            # Assignment-4 CLI-side adjudication): TWO-LAYER enforcement (the
            # JC-5 / restore-branch shape) — the CLI gate stays (defense-in-
            # depth) and confirm passes through to the library directive gate
            # (a bare call under deny is REFUSED there). The s2
            # confirm_sha256 binding is UNTOUCHED.
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                write_log = write_log_fragment(auth)
                result = apply_tune_plan(
                    root,
                    Path(args.plan),
                    confirm_sha256=args.confirm_sha256,
                    write_log=write_log,
                    confirm=bool(args.confirm_write),
                )
                result.update(write_log)
        else:
            # v1.4 A15 JC-5: TWO-LAYER enforcement (the migrate_ids shape) —
            # the CLI gate stays (defense-in-depth) and the confirm flag is
            # passed through to the library directive gate
            # (restore_tune_plan — bare call under deny is REFUSED there).
            auth = authorize_write(root, confirm=bool(args.confirm_write))
            if not auth["allowed"]:
                result = dict(auth["refusal"])
            else:
                write_log = write_log_fragment(auth)
                result = restore_tune_plan(root, Path(args.plan), confirm=bool(args.confirm_write))
                result.update(write_log)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return _emit_error(str(exc), as_json=args.json, rc=2)

    status = str(result.get("status", "ERROR"))
    if status in ("OK", "APPLIED", "RESTORED"):
        rc = 0
    elif status.startswith("REFUSED_") or status == "ROLLED_BACK":
        rc = 1
    else:
        rc = 2

    if args.json:
        print(json.dumps({**result, "rc": rc}, indent=2, ensure_ascii=False))
    else:
        if rc == 0:
            override_note = (
                " red_zone_override=true" if result.get("red_zone_override") else ""
            )
            write_note = (
                f" write_override={result.get('write_authorization')}"
                if result.get("write_override")
                else ""
            )
            print(f"[TUNE] status={status}{override_note}{write_note}")
        else:
            msg = result.get("reason") or result.get("error") or status
            sys.stderr.write(f"[TUNE-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
