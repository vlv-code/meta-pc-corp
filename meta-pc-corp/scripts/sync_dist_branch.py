#!/usr/bin/env python3
"""Dist-branch sync — publication-channel machinery for the meta-pc-corp product.

E1/D1 (packet h-def9be0a1ba9, operator-adjudicated VERBATIM). Pattern study:
meta-project's ``.github/workflows/sync-dist.yml`` + ``scripts/sync_dist_branch.py``
(READ-ONLY reference — adapted, not copied: archive-driven nested-subproject
source, curated exclusion filter, LF binding, branch/remote refusals).

Adjudicated design:
- F1-(a2): target = a ``dist`` branch ALONGSIDE main — work stays on main; the
  dist branch receives ONLY sync commits (archive-driven restore-commits,
  restore-NOT-merge; sync commits are NEVER merges, so no dev-history leakage
  by construction). The dist branch is NOT created by this script: branch
  creation is a repo-topology action requiring the operator word. The first
  real sync runs when the remote + activation word exist.
- F2-(b): the DIST set excludes ``docs/`` + ``tests/`` (curated user package).
  CI-battery composition semantics (disclosed): the battery composes from the
  FULL pinned-rev tree WITHOUT the exclusion (the decision parenthetical
  «при выключении — тесты в CI на том же составе» — the exclusion applies to
  the DIST set only); ``build_archive`` returns both sets.
- X1 EOL-policy BINDING: the archive build ALWAYS uses
  ``git -c core.autocrlf=false archive`` (deterministic LF); the build REFUSES
  on any CR byte (raw-parity vs the git objects).
- F5: the sync commit message pins the SOURCE SHA (version pin — adjudicated
  commit-message-SHA-only; no dist-manifest rev file). Failure paths refuse
  fail-closed: file-list / plugin-identity / managed-floor violations raise
  REFUSED_SOURCE_COMPOSITION before anything is written.
- F4 PENDING (honest — double surface with the skipped acceptance test
  ``test_f1_pending_real_address_download_and_live_update``): the real-address
  download + live-update legs are ENVIRONMENT-BLOCKED. PENDING UNBLOCK
  CONDITION: repository remote appears + operator word (activation). The
  --push leg refuses fail-closed while no remote exists (REFUSED_NO_REMOTE,
  checked BEFORE any mutation); dry-run is the DEFAULT; the inert CI text
  never invokes push machinery until activation.

Maintainer's tool for the development repository — like the pattern's
dist_battery: dist-only, no role in a downstream/deployed tree (NOT a managed
attic script; the EXPECTED_MANAGED_* floors tolerate it as an extra).
Zero external dependencies: Python 3.10+ stdlib + git subprocess.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Any

_PRODUCT_ROOT = Path(__file__).resolve().parents[1]
if str(_PRODUCT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PRODUCT_ROOT))

PENDING_UNBLOCK_CONDITION = "repository remote appears + operator word (activation)"

# F2-(b): curated exclusion — top-level dirs OUT of the DIST set (the user
# package). Fail-closed whitelist shape per the pattern's DIST_PATHS precedent,
# adapted to an archive-set exclusion filter (the product archive is already
# product-only by construction — Fact 3, packet h-744628ed8db7).
DIST_EXCLUDE_TOPLEVEL = ("docs/", "tests/")

# v1.4 item 8 (operator adjudication): curated SCRIPT-level exclusion —
# sync_dist_branch.py is the DIST-MAP BUILDER itself (maintainer tooling for
# the development repo: it requires .git + wrapper-layer context the user
# package deliberately lacks). The script STAYS in the dev tree; only the
# user package excludes it. build_index.py STAYS (imported by the init /
# repair flows) and repair_attic.py STAYS (adjudicated F2 feature).
DIST_EXCLUDE_SCRIPTS = ("scripts/sync_dist_branch.py",)

TARGET_BRANCH_DEFAULT = "dist"
PRODUCT_SUBTREE = "meta-pc-corp"

_RC_OK = 0
_RC_REFUSED = 2


class SyncDistError(Exception):
    """Fail-closed refusal carrying a status + reason (CLI rc 2)."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _git(repo_root: Path, *args: str, binary: bool = False) -> Any:
    if binary:
        # subprocess.run: passing encoding/errors FORCES text mode — the
        # binary path must not set them (the X1 byte-parity pin relies on it).
        proc = subprocess.run(["git", *args], cwd=str(repo_root), capture_output=True)
        err = (proc.stderr or b"").decode("utf-8", "replace")
        out = (proc.stdout or b"").decode("utf-8", "replace")
    else:
        proc = subprocess.run(
            ["git", *args], cwd=str(repo_root), capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        err, out = proc.stderr or "", proc.stdout or ""
    if proc.returncode != 0:
        raise SyncDistError(
            "REFUSED_GIT",
            f"git {args[0]} failed: {(err or out).strip()[:300]}",
        )
    return proc.stdout if binary else proc.stdout.strip()


def _repo_root(explicit: str | None) -> Path:
    if explicit:
        root = Path(explicit).resolve()
        if not (root / ".git").exists():
            raise SyncDistError("REFUSED_NO_REPO", f"no .git at --repo-root {root}")
        return root
    root = Path(__file__).resolve().parents[2]
    if not (root / ".git").exists():
        raise SyncDistError(
            "REFUSED_NO_REPO",
            "not a git repository — this is a maintainer tool for the development repo",
        )
    return root


def build_archive(
    source: str, *, repo_root: Path
) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """X1 BINDING: ``git -c core.autocrlf=false archive <source>:meta-pc-corp``.

    Returns (full_set, dist_set) — every value the raw git-object bytes; the
    dist_set carries the F2-(b) exclusion filter applied. Refuses on any CR
    byte (LF guarantee), on traversal-shaped paths, and on an empty source.
    """
    raw = _git(
        repo_root, "-c", "core.autocrlf=false", "archive",
        f"{source}:{PRODUCT_SUBTREE}", binary=True,
    )
    full: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                rel = member.name
                if rel.startswith("/") or ".." in Path(rel).parts:
                    raise SyncDistError(
                        "REFUSED_TRAVERSAL", f"archive path outside the tree: {rel}"
                    )
                data = tf.extractfile(member).read()
                if b"\r" in data:
                    raise SyncDistError(
                        "REFUSED_LF_BINDING",
                        f"CR byte in {rel} — LF binding violation (X1)",
                    )
                full[rel] = data
    except tarfile.TarError as exc:
        raise SyncDistError("REFUSED_ARCHIVE", f"unreadable archive: {exc}") from exc
    if not full:
        raise SyncDistError(
            "REFUSED_EMPTY_SOURCE", f"archive is empty for source {source!r}"
        )
    dist = {
        rel: data for rel, data in full.items()
        if not rel.startswith(DIST_EXCLUDE_TOPLEVEL)
        and rel not in DIST_EXCLUDE_SCRIPTS
    }
    return full, dist


def _managed_floor() -> set[str]:
    from scripts._delivery import EXPECTED_MANAGED_SCRIPTS

    return set(EXPECTED_MANAGED_SCRIPTS)


def validate_dist_set(dist: dict[str, bytes]) -> list[str]:
    """F5/W8 file-list check: plugin identity + INSTALL.md + managed floor + adapters + no wrapper roles.

    Returns honest error lines (empty = valid). Run BEFORE any write.
    """
    errors: list[str] = []
    for rel in sorted(dist):
        if rel.startswith(".agents/"):
            errors.append(f"wrapper service role in the dist set: {rel}")
    for name in (
        "plugin.json", "INSTALL.md", "gemini-extension.json",
        ".claude-plugin/marketplace.json", ".cursor-plugin/marketplace.json",
        "hooks/hooks.json", "hooks/install.py", "hooks/dispatch.py",
        "adapters/opencode/bridge.py", "adapters/opencode/plugin.js",
        "README.md", "README.ru.md",
    ):
        if name not in dist:
            errors.append(f"plugin identity or required runtime absent from the dist set: {name}")
    hooks_install_raw = dist.get("hooks/install.py")
    if hooks_install_raw is not None:
        if b'OWNER_MARKER = "meta-pc-corp"' not in hooks_install_raw:
            errors.append("hooks/install.py does not belong to meta-pc-corp (possible wrapper leak)")
    pj_raw = dist.get("plugin.json")
    if pj_raw is not None:
        try:
            pj = json.loads(pj_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"plugin.json unparsable: {exc}")
            pj = None
        if pj is not None:
            if pj.get("name") != "meta-pc-corp":
                errors.append("plugin.json name is not 'meta-pc-corp'")
            if "$schema" not in pj:
                errors.append("plugin.json lacks $schema")
    for m in (".claude-plugin/marketplace.json", ".cursor-plugin/marketplace.json"):
        if m in dist:
            try:
                manifest = json.loads(dist[m].decode("utf-8"))
                if manifest.get("plugins", [{}])[0].get("source") != "./":
                    errors.append(f"{m}: plugin source is not './'")
            except (UnicodeDecodeError, json.JSONDecodeError, IndexError) as exc:
                errors.append(f"{m} unparsable: {exc}")
    hooks_json = dist.get("hooks/hooks.json")
    if hooks_json is not None and b"${CLAUDE_PLUGIN_ROOT}" not in hooks_json:
        errors.append("hooks/hooks.json lacks the ${CLAUDE_PLUGIN_ROOT} plugin-root refs")
    managed = {
        rel[len("scripts/"):] for rel in dist
        if rel.startswith("scripts/") and rel.endswith(".py")
    }
    missing = _managed_floor() - managed
    if missing:
        errors.append(f"managed floor incomplete: missing {sorted(missing)}")
    return errors


def _branch_exists(repo_root: Path, branch: str) -> bool:
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=str(repo_root), capture_output=True,
    )
    return proc.returncode == 0


def _has_remote(repo_root: Path) -> bool:
    proc = subprocess.run(
        ["git", "remote"], cwd=str(repo_root), capture_output=True, text=True,
    )
    return bool(proc.stdout.strip())


def _sync_commit(
    repo_root: Path, dist: dict[str, bytes], target: str, source: str, source_sha: str
) -> dict[str, Any]:
    """Archive-driven restore-commit on the target branch.

    Precise staging (add the dist paths; record deletions of stale tracked
    paths) keeps untracked/ignored strays out of the dist tree by
    construction. A no-op sync commits nothing (the pattern's no-op semantics).
    """
    current = _git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    if current != target:
        _git(repo_root, "checkout", "-q", target)
    tracked = [rel for rel in _git(repo_root, "ls-files").splitlines() if rel]
    stale = [rel for rel in tracked if rel not in dist]
    for rel, data in dist.items():
        dest = repo_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    for rel in stale:
        try:
            (repo_root / rel).unlink()
        except OSError:
            pass  # the staged deletion below records the intent
    if stale:
        _git(repo_root, "add", "-u", "--", *stale)
    if dist:
        _git(repo_root, "add", "-A", "--", *sorted(dist))
    status_lines = [
        line for line in _git(repo_root, "diff", "--cached", "--name-status").splitlines()
        if line.strip()
    ]
    if not status_lines:
        return {
            "commit": None, "noop": True, "updates": 0, "deletions": 0,
            "dist_files": len(dist), "stale_removed": 0,
        }
    message = (
        f"sync-dist: mirror {source} dist content into {target}\n"
        "\n"
        f"Source: {source} @ {source_sha}\n"
        f"Dist files: {len(dist)}\n"
        f"Excluded top-level: {', '.join(DIST_EXCLUDE_TOPLEVEL)} (F2-b)\n"
        f"PENDING (F4): real-address publication — {PENDING_UNBLOCK_CONDITION}\n"
    )
    _git(
        repo_root,
        "-c", "user.name=sync-dist", "-c", "user.email=sync-dist@localhost",
        "commit", "-q", "-m", message,
    )
    commit = _git(repo_root, "rev-parse", "--short", "HEAD")
    updates = sum(1 for line in status_lines if not line.startswith("D"))
    deletions = sum(1 for line in status_lines if line.startswith("D"))
    return {
        "commit": commit, "noop": False, "updates": updates, "deletions": deletions,
        "dist_files": len(dist), "stale_removed": len(stale),
    }


def build_release_zip(dist: dict[str, bytes], out_zip: Path) -> dict[str, Any]:
    """Build a standalone product release archive with ONE outer folder + SHA-256 checksum (W8 #3)."""
    pj = json.loads(dist["plugin.json"].decode("utf-8"))
    version = str(pj.get("version") or "0.0.0")
    top_dir = f"meta-pc-corp-{version}"
    out_path = Path(out_zip).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(dist):
            info = zipfile.ZipInfo(f"{top_dir}/{rel}", date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, dist[rel])
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    sha_path = out_path.with_name(out_path.name + ".sha256")
    sha_path.write_text(f"{digest}  {out_path.name}\n", encoding="utf-8", newline="\n")
    return {
        "zip_path": out_path.as_posix(),
        "sha256_path": sha_path.as_posix(),
        "sha256": digest,
        "top_dir": top_dir,
        "files": len(dist),
        "version": version,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sync_dist_branch",
        description=(
            "Dist-branch sync: mirror the product dist set of a pinned rev into"
            " the dist branch (dry-run by default; push leg inert until activation)."
        ),
    )
    parser.add_argument(
        "--source", required=True,
        help="Pinned source rev (branch name or SHA) of the development repository",
    )
    parser.add_argument(
        "--target", default=TARGET_BRANCH_DEFAULT,
        help=f"Target dist branch (default: {TARGET_BRANCH_DEFAULT})",
    )
    parser.add_argument("--execute", action="store_true", help="Apply the sync (default: dry-run report only)")
    parser.add_argument("--commit", action="store_true", help="Commit the restored result (implies --execute)")
    parser.add_argument(
        "--push", action="store_true",
        help="Push the target branch after commit (implies --commit; INERT until a remote + operator word)",
    )
    parser.add_argument("--repo-root", default=None, help="Repository root (default: the development repo above this script)")
    parser.add_argument(
        "--build-release-zip",
        default=None,
        help="Write a validated single-folder product release archive (.zip + .sha256) without modifying git branches",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    execute = args.execute or args.commit or args.push

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    try:
        repo_root = _repo_root(args.repo_root)
        source_sha = _git(repo_root, "rev-parse", args.source)
        # Push prerequisite FIRST: the --push leg is inert until activation —
        # refuse BEFORE any mutation (fail-closed, honest PENDING).
        if args.push and not _has_remote(repo_root):
            raise SyncDistError(
                "REFUSED_NO_REMOTE",
                f"push leg PENDING — unblock condition: {PENDING_UNBLOCK_CONDITION}; "
                "no remote exists in this repository",
            )
        full, dist = build_archive(args.source, repo_root=repo_root)
        errors = validate_dist_set(dist)
        if errors:
            raise SyncDistError("REFUSED_SOURCE_COMPOSITION", "; ".join(errors))
        target_branch_exists = _branch_exists(repo_root, args.target)
        plan: dict[str, Any] = {
            "status": "OK",
            "source": args.source,
            "source_sha": source_sha,
            "target": args.target,
            "target_branch_exists": target_branch_exists,
            "full_set_files": len(full),
            "dist_set_files": len(dist),
            "excluded_toplevel": list(DIST_EXCLUDE_TOPLEVEL),
            "dry_run": not execute,
            "rc": _RC_OK,
        }
        if args.build_release_zip:
            zip_info = build_release_zip(dist, Path(args.build_release_zip))
            plan["release_archive"] = zip_info
        if execute:
            if not target_branch_exists:
                raise SyncDistError(
                    "REFUSED_NO_TARGET_BRANCH",
                    f"target branch '{args.target}' does not exist — branch creation is"
                    " a repo-topology action requiring the operator word (F1-a2); the"
                    " first real sync runs when the remote + activation word exist",
                )
            plan.update(_sync_commit(repo_root, dist, args.target, args.source, source_sha))
            plan["status"] = "SYNCED" if plan.get("commit") else "OK"
            if args.push and plan.get("commit"):
                # The push leg is INERT until activation: the remote precondition
                # above already refused when no remote exists, and an explicit
                # --push flag is required on top — push machinery NEVER runs by
                # default (dry-run is the default; this path is unreachable
                # while the repo has no remote, which is the PENDING condition).
                _git(repo_root, "push", "origin", args.target)
                plan["pushed"] = True
        if args.json:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
        else:
            tag = plan["status"]
            print(
                f"[{tag}] sync-dist {plan['source']} -> {plan['target']}"
                f" (full={plan['full_set_files']} dist={plan['dist_set_files']}"
                f" excluded={', '.join(plan['excluded_toplevel'])}"
                f" dry_run={plan['dry_run']})"
            )
            if plan.get("commit"):
                print(f"  commit {plan['commit']}: updates={plan['updates']} deletions={plan['deletions']}")
        return _RC_OK
    except SyncDistError as exc:
        payload = {"status": exc.status, "reason": exc.reason, "rc": _RC_REFUSED}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"[SYNC-DIST-REFUSED] {exc.status}: {exc.reason}\n")
        return _RC_REFUSED
    except (OSError, subprocess.SubprocessError) as exc:
        payload = {"status": "ERROR", "reason": str(exc), "rc": _RC_REFUSED}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"[SYNC-DIST-ERROR] {exc}\n")
        return _RC_REFUSED


if __name__ == "__main__":
    sys.exit(main())