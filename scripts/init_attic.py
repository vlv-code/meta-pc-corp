#!/usr/bin/env python3
"""Non-destructive attic workspace initializer for meta-pc-corp."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        is_attic_delivery_excluded,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts.build_index import build_index
    from scripts.check_access import (
        DEFAULT_ACCESS_PROFILE,
        VALID_ACCESS_PROFILES,
        get_access_profile,
    )
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.inspect_attic import inspect_workspace
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import (
        ATTIC_DIR,
        SCHEMA_VERSION,
        atomic_write_text,
        is_attic_delivery_excluded,
        normalize_relpath,
        parse_frontmatter,
        today_iso,
        utc_now_iso,
        workspace_lock,
    )
    from scripts.build_index import build_index
    from scripts.check_access import (
        DEFAULT_ACCESS_PROFILE,
        VALID_ACCESS_PROFILES,
        get_access_profile,
    )
    from scripts._workpolicy import authorize_write, write_log_fragment
    from scripts.inspect_attic import inspect_workspace

_WORKSPACE_DIRS = (
    "policies",
    "knowledge/organization",
    "knowledge/infrastructure",
    "knowledge/environment",
    "knowledge/conventions",
    "tools/scripts",
    "tools/utilities",
    "tools/drafts",
    "experience",
    "workflows",
    "inbox",
    "workspace",
    "tasks",
    "tasks/archive",
    "personalization",
    "personalization/archive",
    "archive/experience",
    "archive/inbox",
    f"{ATTIC_DIR}/scripts",
    f"{ATTIC_DIR}/skills",
    f"{ATTIC_DIR}/reports",
    f"{ATTIC_DIR}/runtime",
)

_PROBE_TOOLS = (
    "git",
    "ssh",
    "jq",
    "curl",
    "docker",
    "kubectl",
    "ansible",
    "ldapsearch",
    "pwsh",
    "powershell",
    "rg",
    "python3",
    "python",
)

# D3/O1 (adjudicated F4-A, packet h-adea16f97d7b): the managed-block markers
# for knowledge/environment/host-profile.md — refresh regenerates ONLY the
# block; everything outside is preserved VERBATIM (the Fact-2 data-loss
# class is dead by construction).
_HOST_MANAGED_BEGIN = "<!-- HOST-MANAGED:BEGIN -->"
_HOST_MANAGED_END = "<!-- HOST-MANAGED:END -->"


def probe_host_environment() -> dict[str, object]:
    """Read-only workstation probe returning non-sensitive platform & tool metadata."""
    raw_shell = os.environ.get("SHELL") or os.environ.get("COMSPEC") or ""
    shell_name = Path(raw_shell.replace("\\", "/")).name if raw_shell.strip() else "unknown"
    found_tools = sorted(tool for tool in _PROBE_TOOLS if shutil.which(tool) is not None)
    return {
        "os_system": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "shell": shell_name or "unknown",
        "available_tools": found_tools,
    }


def _render_host_profile(host_info: dict[str, object], existing_text: str | None) -> str:
    """D3/O1 (adjudicated F4-A): managed-block rendering — the frontmatter +
    the HOST-MANAGED block are regenerated; the OUTSIDE region (free-text,
    notes, migrated legacy content) is preserved BYTE-EXACTLY. Migration for
    pre-block pages is NON-DESTRUCTIVE: the whole legacy body rides below
    the fresh block as the outside region (markers inserted, nothing
    discarded, no silent re-render). Same-day same-host re-runs are
    byte-stable (the date fields change daily — disclosed)."""
    today = today_iso()
    tools = host_info.get("available_tools", [])
    tools_str = ", ".join(f"`{t}`" for t in tools) if isinstance(tools, list) and tools else "(none detected)"

    head = [
        "---",
        "title: Host Environment Profile",
        "kind: source-recipe",
        'source: "local workstation probe"',
        'refresh_tool: ".attic/scripts/init_attic.py --probe-host"',
        "read_only: true",
        "ttl_days: 30",
        f"last_verified: {today}",
        "---",
        "",
        _HOST_MANAGED_BEGIN,
        "# Host Environment Profile",
        "",
        "> Auto-generated read-only `source-recipe` by `.attic/scripts/init_attic.py --probe-host`.",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| OS | `{host_info.get('os_system', '')} {host_info.get('os_release', '')}` |",
        f"| Machine | `{host_info.get('machine', '')}` |",
        f"| Python | `{host_info.get('python_version', '')}` |",
        f"| Shell | `{host_info.get('shell', 'unknown')}` |",
        f"| Available tools | {tools_str} |",
        _HOST_MANAGED_END,
    ]

    outside_tail = ""
    if existing_text:
        normalized = existing_text.replace("\r\n", "\n").replace("\r", "\n")
        end_key = _HOST_MANAGED_END + "\n"
        if end_key in normalized:
            # Marked page: the outside region rides BELOW the END line verbatim.
            outside_tail = normalized.split(end_key, 1)[1]
        elif _HOST_MANAGED_END in normalized:
            # END marker at EOF without a trailing newline.
            outside_tail = normalized.split(_HOST_MANAGED_END, 1)[1].lstrip("\n")
        else:
            # Migration (non-destructive): the whole legacy body — generated
            # table, user edits, notes — becomes the outside region.
            _legacy_meta, legacy_body = parse_frontmatter(existing_text)
            outside_tail = legacy_body.lstrip("\n")
    if outside_tail:
        head.append(outside_tail.rstrip("\n"))
    return "\n".join(head) + "\n"


def _walk_sorted_files(directory: Path) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    if not directory.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git"))
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            full = Path(dirpath) / name
            rel = normalize_relpath(full, directory)
            found.append((full, rel))
    found.sort(key=lambda item: item[1])
    return found


def _render_access_policy(template_text: str, profile_name: str) -> str:
    """Render the policy template frontmatter for a selected access profile.

    Only the YAML frontmatter block is replaced with the canonical profile
    rendering; the template body (guidance sections) is preserved verbatim.
    Raises ``ValueError`` when the template has no frontmatter block, so the
    caller can fail closed instead of deploying an unprofiled policy.
    """
    normalized = template_text.replace("\r\n", "\n")
    lines = normalized.split("\n")
    end_idx: int | None = None
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
    if end_idx is None:
        raise ValueError("access policy template has no YAML frontmatter block")

    profile = get_access_profile(profile_name)
    body = "\n".join(lines[end_idx + 1 :])

    def _inline_list(value: object) -> str:
        items = [str(item) for item in value] if isinstance(value, list) else []
        return "[" + ", ".join(items) + "]"

    header = [
        "---",
        f"# access_profile: {profile_name} (selected via init-attic --access-profile; default: {DEFAULT_ACCESS_PROFILE})",
        f"allowed_harnesses: {_inline_list(profile['allowed_harnesses'])}",
        f"allowed_models: {_inline_list(profile['allowed_models'])}",
        f"unknown_model_policy: {profile['unknown_model_policy']}",
        f"allowed_endpoints: {_inline_list(profile['allowed_endpoints'])}",
        f"git_remote_policy: {profile['git_remote_policy']}",
        f"allowed_git_remotes: {_inline_list(profile['allowed_git_remotes'])}",
        f"push_policy: {profile['push_policy']}",
        "---",
    ]
    return "\n".join(header) + "\n" + body


def _sync_text_or_bytes(
    src: Path,
    dest: Path,
    dest_rel: str,
    *,
    overwrite_if_changed: bool,
    dry_run: bool,
    planned_actions: list[str],
    created_files: list[str],
    updated_files: list[str],
    skipped_existing: list[str],
    content_override: str | None = None,
) -> None:
    try:
        src_text = src.read_text(encoding="utf-8").replace("\r\n", "\n")
        is_text = True
    except UnicodeDecodeError:
        src_text = ""
        is_text = False

    if content_override is not None and is_text:
        src_text = content_override.replace("\r\n", "\n")

    if dest.exists():
        if not overwrite_if_changed:
            skipped_existing.append(dest_rel)
            return
        if is_text:
            try:
                cur_text = dest.read_text(encoding="utf-8").replace("\r\n", "\n")
                same = cur_text == src_text
            except (OSError, UnicodeDecodeError):
                same = False
        else:
            try:
                same = dest.read_bytes() == src.read_bytes()
            except OSError:
                same = False
        if same:
            skipped_existing.append(dest_rel)
            return
        if dry_run:
            planned_actions.append(f"update {dest_rel}")
        else:
            if is_text:
                atomic_write_text(dest, src_text)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
            updated_files.append(dest_rel)
        return

    if dry_run:
        planned_actions.append(f"create {dest_rel}")
    else:
        if is_text:
            atomic_write_text(dest, src_text)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(src.read_bytes())
        created_files.append(dest_rel)


@workspace_lock
def _init_write_phase(
    target_path: Path,
    *,
    harness_name: str | None,
    templates_dir: Path,
    scripts_src_dir: Path,
    skills_src_dir: Path,
    access_content_override: str | None,
    state_before: str,
    dry_run: bool,
    probe_host: bool,
    nonempty_confirmed: bool,
    write_log: dict[str, object] | None,
    write_confirm: bool | None,
) -> dict[str, object]:
    """Mutation phase of init/re-init (v1.3 U2 JC3, packet h-fe9300062ed3).

    Serialized under the workspace lock for an initialized attic (the
    decorator passes bare roots through unlocked — first init scaffolds
    without locking). ``write_confirm`` carries the CLI surface's per-call
    consent fragment: when not None AND the CLI activation rule holds
    (re-init of a HEALTHY workspace, not dry-run), the Write-Policy gate is
    RE-CHECKED here — inside the lock, before any mutation — closing the
    gate-TOCTOU race (policy flipped between the CLI gate and the first
    write), the concurrent-mutator race and the concurrent-init race. Bare
    library calls (``write_confirm=None``) keep the backward-compatible
    contract (the gate stays CLI-side). Dry-run performs no mutation and
    stays open. Re-entrant by construction: ``build_index(write=True)``
    re-acquires the same lock through the per-process depth registry.
    """
    if (
        write_confirm is not None
        and not dry_run
        and state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS")
    ):
        auth = authorize_write(target_path, confirm=bool(write_confirm))
        if not auth["allowed"]:
            refusal = auth["refusal"] or {}
            return {
                "status": "REFUSED_WRITE_POLICY",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "reason": refusal.get("reason", "write policy denial"),
                "write_policy": refusal.get("write_policy"),
                "rc": 1,
            }

    planned_actions: list[str] = []
    created_files: list[str] = []
    updated_files: list[str] = []
    skipped_existing: list[str] = []

    # 1. Create workspace directories
    if not target_path.exists():
        if dry_run:
            planned_actions.append(f"mkdir {target_path.as_posix()}")
        else:
            target_path.mkdir(parents=True, exist_ok=True)
    for rel_dir in _WORKSPACE_DIRS:
        d = target_path / rel_dir
        if not d.exists():
            if dry_run:
                planned_actions.append(f"mkdir {rel_dir}/")
            else:
                d.mkdir(parents=True, exist_ok=True)

    # 2. Copy missing template files (never overwrite existing files)
    if templates_dir.is_dir():
        for src, rel in _walk_sorted_files(templates_dir):
            if rel.startswith("reports/"):
                continue
            dest_rel = ".gitignore" if rel == "gitignore.tmpl" else rel
            dest = target_path / dest_rel
            _sync_text_or_bytes(
                src,
                dest,
                dest_rel,
                overwrite_if_changed=False,
                dry_run=dry_run,
                planned_actions=planned_actions,
                created_files=created_files,
                updated_files=updated_files,
                skipped_existing=skipped_existing,
                content_override=(
                    access_content_override if dest_rel == "policies/access.md" else None
                ),
            )

    # 3. Copy Python stdlib .py scripts into .attic/scripts/
    target_scripts_dir = target_path / ATTIC_DIR / "scripts"
    if scripts_src_dir.is_dir() and scripts_src_dir.resolve() != target_scripts_dir.resolve():
        for src in sorted(scripts_src_dir.glob("*.py"), key=lambda p: p.name):
            if not src.is_file():
                continue
            # A24 auditor finding #6a (v1.4 HANDOFF.ru.md §6): ONE delivery
            # composition for init AND update — the dev-side tool never
            # deploys into a book (remnants in older books are REPORTED by
            # check_update legacy_components, never silently kept).
            if is_attic_delivery_excluded(src.name):
                continue
            dest_rel = f"{ATTIC_DIR}/scripts/{src.name}"
            dest = target_scripts_dir / src.name
            _sync_text_or_bytes(
                src,
                dest,
                dest_rel,
                overwrite_if_changed=True,
                dry_run=dry_run,
                planned_actions=planned_actions,
                created_files=created_files,
                updated_files=updated_files,
                skipped_existing=skipped_existing,
            )

    # 4. Proactively copy source_repo/skills/ into .attic/skills/ when present with skill folders
    target_skills_dir = target_path / ATTIC_DIR / "skills"
    if skills_src_dir.is_dir() and skills_src_dir.resolve() != target_skills_dir.resolve():
        skill_folders = [
            d for d in sorted(skills_src_dir.iterdir(), key=lambda p: p.name)
            if d.is_dir() and not d.name.startswith(".")
        ]
        if skill_folders:
            for folder in skill_folders:
                for src, rel in _walk_sorted_files(folder):
                    dest_rel = f"{ATTIC_DIR}/skills/{folder.name}/{rel}"
                    dest = target_skills_dir / folder.name / rel
                    _sync_text_or_bytes(
                        src,
                        dest,
                        dest_rel,
                        overwrite_if_changed=True,
                        dry_run=dry_run,
                        planned_actions=planned_actions,
                        created_files=created_files,
                        updated_files=updated_files,
                        skipped_existing=skipped_existing,
                    )

    # 5. Create or update .attic/attic.json
    attic_json_rel = f"{ATTIC_DIR}/attic.json"
    attic_json_path = target_path / attic_json_rel
    existing_attic: dict[str, Any] = {}
    attic_existed = attic_json_path.is_file()
    if attic_existed:
        try:
            loaded = json.loads(attic_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_attic = loaded
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            existing_attic = {}

    now_iso = utc_now_iso()
    raw_created = existing_attic.get("created_at")
    created_at = raw_created if isinstance(raw_created, str) and raw_created.strip() else now_iso
    raw_harnesses = existing_attic.get("harnesses")
    existing_harnesses = (
        [h.strip() for h in raw_harnesses if isinstance(h, str) and h.strip()]
        if isinstance(raw_harnesses, list)
        else []
    )
    # D3/O1 (adjudicated F4-A sentinel): the merge fires ONLY on an
    # EXPLICIT harness — --probe-host alone never registers (the generic
    # placeholder no longer sticks at the mechanism level).
    merged_harnesses = (
        sorted({*existing_harnesses, harness_name})
        if harness_name
        else sorted(existing_harnesses)
    )

    attic_payload = {
        **existing_attic,
        "schema_version": SCHEMA_VERSION,
        "profile": "corp-attic",
        "created_at": created_at,
        "updated_at": now_iso,
        "harnesses": merged_harnesses,
    }
    if dry_run:
        planned_actions.append(f"{'update' if attic_existed else 'create'} {attic_json_rel}")
    else:
        atomic_write_text(
            attic_json_path,
            json.dumps(attic_payload, indent=2, ensure_ascii=False) + "\n",
        )
        if attic_existed:
            updated_files.append(attic_json_rel)
        else:
            created_files.append(attic_json_rel)

    # 6. Optional host environment probe
    if probe_host:
        hp_rel = "knowledge/environment/host-profile.md"
        hp_path = target_path / hp_rel
        hp_existed = hp_path.is_file()
        existing_hp_text: str | None = None
        if hp_existed:
            try:
                existing_hp_text = hp_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                existing_hp_text = None
        if dry_run:
            planned_actions.append(f"{'update' if hp_existed else 'create'} {hp_rel}")
        else:
            host_info = probe_host_environment()
            hp_text = _render_host_profile(host_info, existing_hp_text)
            atomic_write_text(hp_path, hp_text)
            if hp_existed:
                updated_files.append(hp_rel)
            else:
                created_files.append(hp_rel)

    # 7. Build .attic/index.md
    index_rel = f"{ATTIC_DIR}/index.md"
    index_existed = (target_path / index_rel).is_file()
    if dry_run:
        planned_actions.append(f"build {index_rel}")
        planned_actions.append(f"write {ATTIC_DIR}/reports/init-<timestamp>.json")
        return {
            "status": "DRY_RUN",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "planned_actions": planned_actions,
            "rc": 0,
        }

    build_index(target_path, write=True)
    if index_existed:
        updated_files.append(index_rel)
    else:
        created_files.append(index_rel)

    # 8. Inspect post-init state & write structured init report
    after = inspect_workspace(target_path, harness=harness_name)
    state_after = str(after["state"])

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_rel = f"{ATTIC_DIR}/reports/init-{stamp}.json"
    report_payload = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "init",
        "generated_at": now_iso,
        "status": "OK",
        "mode": "init" if state_before == "NONE" else "reinit",
        "harness": harness_name,
        "state_before": state_before,
        "state_after": state_after,
        "created": created_files,
        "updated": updated_files,
        "skipped": skipped_existing,
        "warnings": list(after.get("issues", [])),  # type: ignore[arg-type]
        # D3/O1 (adjudicated F3): the deliberate-deployment consent log.
        "nonempty_target_confirmed": bool(nonempty_confirmed),
        # v1.2 §B (s2): Write-Policy authorization log (empty when the gate
        # is inactive or no authorization was exercised via the CLI surface).
        **(write_log or {}),
    }
    atomic_write_text(
        target_path / report_rel,
        json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n",
    )

    return {
        "status": "OK",
        "target": target_path.as_posix(),
        "harness": harness_name,
        "state_before": state_before,
        "state_after": state_after,
        "created_files": created_files,
        "updated_files": updated_files,
        "skipped_existing": skipped_existing,
        "report_path": report_rel,
        "rc": 0,
    }


def init_workspace(
    target: Path,
    *,
    harness: str | None = None,
    probe_host: bool = False,
    dry_run: bool = False,
    force_foreign: bool = False,
    nonempty_consent: bool = False,
    source_repo: Path | None = None,
    access_profile: str = DEFAULT_ACCESS_PROFILE,
    write_log: dict[str, object] | None = None,
    write_confirm: bool | None = None,
) -> dict[str, object]:
    """Initialize or idempotently update a meta-pc-corp attic workspace.

    D3/O1 (adjudicated F4-A/F3-B+A, packet h-adea16f97d7b): ``harness``
    defaults to the None sentinel — the registration merge fires ONLY on an
    EXPLICIT harness (the generic placeholder never sticks on re-runs;
    FIRST-init behavior: nothing is registered without an explicit name —
    disclosed). ``nonempty_consent`` is the deliberate-deployment consent
    for a NON-EMPTY unmarked NONE target (absent → REFUSED_NONEMPTY_TARGET;
    given → deploys and the consent is logged in the init report).

    ``write_log`` (v1.2 §B / s2, optional keyword): Write-Policy authorization
    fragment merged into the init report for honest visibility. The Write-Policy
    GATE lives on the CLI surface with the activation rule (re-init of an
    initialized workspace is subject to the policy; an UNinitialized target is
    exempt — init scaffolds the policy itself); bare library calls keep the
    backward-compatible contract and produce byte-identical reports.

    ``write_confirm`` (v1.3 U2 JC3, optional keyword): the CLI surface's
    per-call consent fragment. When not None, the mutation phase re-checks
    the Write-Policy gate INSIDE the workspace lock before the first write
    (TOCTOU closure, activation rule mirrored); ``None`` keeps the
    historical library contract (gate stays CLI-side).
    """
    target_path = Path(target).resolve()
    # D3/O1 (F4-A sentinel): None stays None — nothing is registered absent
    # an EXPLICIT harness name.
    harness_name = harness.strip() if isinstance(harness, str) and harness.strip() else None

    # Fail closed on unknown access profiles BEFORE any workspace write.
    try:
        get_access_profile(access_profile)
    except ValueError as exc:
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "error": str(exc),
            "rc": 2,
        }

    if target_path.exists() and not target_path.is_dir():
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "error": f"target exists and is not a directory: {target_path.as_posix()}",
            "rc": 2,
        }

    before = inspect_workspace(target_path, harness=harness_name)
    state_before = str(before["state"])

    if state_before == "INCOMPATIBLE_SCHEMA":
        return {
            "status": "REFUSED_INCOMPATIBLE_SCHEMA",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "issues": before["issues"],
            "reason": "workspace has incompatible attic schema_version",
            "rc": 2,
        }

    if state_before == "FOREIGN_WORKSPACE" and not force_foreign:
        return {
            "status": "REFUSED_FOREIGN_WORKSPACE",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "issues": before["issues"],
            "reason": "foreign workspace markers detected; pass force_foreign=True / --force-foreign to proceed",
            "rc": 1,
        }

    # D3/O1 (adjudicated F3-B+A, packet h-adea16f97d7b): NONE + NON-EMPTY +
    # unmarked target → deliberate deployment REQUIRES explicit consent
    # (shape mirrors the --force-foreign/--confirm-write family — H8
    # precedent: reuse primitive shapes, no new machinery). The marked-foreign
    # path above and the empty-target path stay UNTOUCHED.
    nonempty_confirmed = False
    if state_before == "NONE" and target_path.is_dir():
        try:
            target_nonempty = any(target_path.iterdir())
        except OSError:
            target_nonempty = False
        if target_nonempty and not nonempty_consent:
            return {
                "status": "REFUSED_NONEMPTY_TARGET",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "state_before": state_before,
                "issues": before["issues"],
                "reason": (
                    "target directory is non-empty without attic markers; "
                    "deliberate deployment requires explicit consent "
                    "(pass nonempty_consent=True / --confirm-nonempty)"
                ),
                "rc": 1,
            }
        nonempty_confirmed = target_nonempty

    repo_root = (
        Path(source_repo).resolve()
        if source_repo is not None
        else Path(__file__).resolve().parents[1]
    )
    templates_dir = repo_root / "templates"
    scripts_src_dir = repo_root / "scripts"
    skills_src_dir = repo_root / "skills"

    allow_self_refresh = (
        source_repo is None
        and state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS")
        and repo_root == (target_path / ATTIC_DIR).resolve()
    )
    if not templates_dir.is_dir() and not allow_self_refresh:
        return {
            "status": "ERROR",
            "target": target_path.as_posix(),
            "harness": harness_name,
            "state_before": state_before,
            "error": f"templates directory not found in source_repo: {templates_dir.as_posix()}",
            "rc": 2,
        }

    # Render the selected access profile over the policy template (fail closed:
    # an unrenderable profile or frontmatter-less template aborts before writes).
    access_content_override: str | None = None
    access_src = templates_dir / "policies" / "access.md"
    if templates_dir.is_dir() and access_src.is_file():
        try:
            access_content_override = _render_access_policy(
                access_src.read_text(encoding="utf-8").replace("\r\n", "\n"),
                access_profile,
            )
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return {
                "status": "ERROR",
                "target": target_path.as_posix(),
                "harness": harness_name,
                "error": f"cannot render access profile {access_profile!r}: {exc}",
                "rc": 2,
            }

    # v1.3 U2 JC3 (packet h-fe9300062ed3): the mutation phase runs inside
    # `_init_write_phase`, serialized under the workspace lock for re-init of
    # an initialized attic (bare-root first-init passes through unlocked —
    # the decorator's documented contract). The Write-Policy gate re-check
    # runs INSIDE the lock (closing the CLI gate-TOCTOU, concurrent-mutator
    # and concurrent-init races); the CLI surface passes `write_confirm`,
    # bare library calls keep the backward-compatible contract (None = no
    # re-check, gate stays CLI-side).
    return _init_write_phase(
        target_path,
        harness_name=harness_name,
        templates_dir=templates_dir,
        scripts_src_dir=scripts_src_dir,
        skills_src_dir=skills_src_dir,
        access_content_override=access_content_override,
        state_before=state_before,
        dry_run=dry_run,
        probe_host=probe_host,
        nonempty_confirmed=nonempty_confirmed,
        write_log=write_log,
        write_confirm=write_confirm,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="init_attic",
        description="Non-destructive initializer for meta-pc-corp attic workspaces.",
    )
    parser.add_argument("--target", default=".", help="Target workspace directory (default: .)")
    parser.add_argument(
        "--harness",
        default=None,
        help="Harness identifier — registered ONLY when explicitly passed "
        "(D3/O1 F4-A sentinel: absent → nothing is registered; the generic "
        "placeholder never sticks on re-runs)",
    )
    parser.add_argument(
        "--confirm-nonempty",
        action="store_true",
        help="D3/O1 (F3): explicit consent to deploy into a NON-EMPTY target "
        "without attic markers (deliberate deployment; logged in the init report)",
    )
    parser.add_argument(
        "--probe-host",
        action="store_true",
        help="Generate/refresh knowledge/environment/host-profile.md from local workstation probe",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show planned actions without performing any filesystem writes",
    )
    parser.add_argument(
        "--force-foreign",
        action="store_true",
        help="Allow initialization alongside foreign workspace markers without overwriting them",
    )
    parser.add_argument(
        "--access-profile",
        default=DEFAULT_ACCESS_PROFILE,
        choices=list(VALID_ACCESS_PROFILES),
        help=(
            "Access policy profile deployed to policies/access.md "
            f"(default: {DEFAULT_ACCESS_PROFILE})"
        ),
    )
    parser.add_argument(
        "--confirm-write",
        action="store_true",
        help="Per-call Write-Policy authorization (v1.2 §B): explicit consent "
        "for re-initializing an initialized workspace under `Write Policy: "
        "deny`; logged in the result and the init report.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    # v1.2 §B (s2): Write-Policy ACTIVATION rule — re-init of an INITIALIZED
    # workspace is subject to the policy; an UNinitialized (fresh) target is
    # EXEMPT because init scaffolds policies/work.md itself (otherwise
    # initialization deadlocks). Dry-run performs no mutation and stays open.
    write_log: dict[str, object] = {}
    if not args.dry_run:
        target_res = Path(args.target).resolve()
        if target_res.is_dir():
            state_before = str(
                inspect_workspace(target_res, harness=args.harness)["state"]
            )
            if state_before in ("HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS"):
                auth = authorize_write(target_res, confirm=bool(args.confirm_write))
                if not auth["allowed"]:
                    refusal = auth["refusal"]
                    if args.json:
                        print(json.dumps({**refusal, "rc": 1}, indent=2, ensure_ascii=False))
                    else:
                        sys.stderr.write(f"[REFUSED_WRITE_POLICY] {refusal['reason']}\n")
                    return 1
                write_log = write_log_fragment(auth)

    try:
        result = init_workspace(
            Path(args.target),
            harness=args.harness,
            probe_host=bool(args.probe_host),
            dry_run=bool(args.dry_run),
            force_foreign=bool(args.force_foreign),
            nonempty_consent=bool(args.confirm_nonempty),
            access_profile=args.access_profile,
            write_log=write_log or None,
            # v1.3 U2 JC3: CLI-surface consent fragment — the mutation phase
            # re-checks the Write-Policy gate INSIDE the workspace lock.
            write_confirm=bool(args.confirm_write),
        )
        if str(result.get("status")) == "OK":
            result.update(write_log)
    except OSError as exc:
        result = {
            "status": "ERROR",
            "target": Path(args.target).resolve().as_posix(),
            "error": str(exc),
            "rc": 2,
        }

    status = str(result.get("status", "ERROR"))
    if status in ("OK", "DRY_RUN"):
        rc = 0
    elif status in (
        "REFUSED_FOREIGN_WORKSPACE",
        "REFUSED_NONEMPTY_TARGET",
        # v1.4 Bug 6b: the JC3 in-lock Write-Policy recheck refusal is part of
        # the rc=1 family — the previous else-branch masked it as rc=2.
        "REFUSED_WRITE_POLICY",
    ):
        # D3/O1 (F3): the non-empty-target refusal mirrors the foreign family.
        rc = 1
    else:
        rc = 2

    if args.json:
        if status.startswith("REFUSED") and isinstance(result.get("rc"), int):
            # v1.4 Bug 6b: refusal payloads carry the library's authoritative
            # rc — the CLI map never overwrites it.
            payload = dict(result)
        else:
            payload = {**result, "rc": rc}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        if status == "DRY_RUN":
            print(f"[INIT-DRY-RUN] target={result['target']} state_before={result['state_before']}")
            for action in result.get("planned_actions", []):  # type: ignore[attr-defined]
                print(f"  plan: {action}")
        elif status == "OK":
            print(
                f"[INIT] status=OK target={result['target']} "
                f"{result['state_before']}->{result['state_after']} "
                f"created={len(result['created_files'])} "  # type: ignore[arg-type]
                f"updated={len(result['updated_files'])} "  # type: ignore[arg-type]
                f"skipped={len(result['skipped_existing'])} "  # type: ignore[arg-type]
                f"report={result['report_path']}"
            )
        else:
            msg = result.get("reason") or result.get("error") or status
            sys.stderr.write(f"[INIT-{status}] {msg}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
