#!/usr/bin/env python3
"""Anonymized public Git metadata auditor for meta-pc-corp (W8 #4).

Inspects effective Git config (user.name / user.email), commit author and
committer email domains across refs, and annotated tagger email domains —
NEVER echoing raw email addresses or personal names in its output and NEVER
modifying history, refs, or tags.

Zero external dependencies: Python 3.10+ stdlib + git subprocess.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

SAFE_PUBLIC_DOMAINS = frozenset(
    {
        "users.noreply.github.com",
        "noreply.github.com",
        "localhost",
        "example.invalid",
        "example.org",
    }
)

INTERNAL_DOMAIN_SUFFIXES = (
    ".local",
    ".lan",
    ".internal",
    ".corp",
    ".intranet",
    ".home.arpa",
)


def _classify_email(raw_email: str) -> str:
    email = raw_email.strip().lower()
    if not email:
        return "empty"
    if "@" not in email:
        return "malformed_no_at"
    domain = email.rsplit("@", 1)[1].strip()
    if not domain:
        return "malformed_empty_domain"
    if domain in SAFE_PUBLIC_DOMAINS:
        return f"safe:{domain}"
    if any(domain.endswith(sfx) for sfx in INTERNAL_DOMAIN_SUFFIXES):
        return "internal_domain"
    return "external_non_noreply_domain"


def _is_flagged_class(cls: str) -> bool:
    return not cls.startswith("safe:")


def _git(repo: Path, *args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def audit_git_metadata(
    repo_root: Path,
    *,
    refs: list[str] | None = None,
    check_config: bool = True,
    strict_noreply: bool = False,
) -> dict[str, Any]:
    """Audit public Git metadata with strictly anonymized domain classifications."""
    repo = Path(repo_root).resolve()
    rc, top, err = _git(repo, "rev-parse", "--show-toplevel")
    if rc != 0:
        return {
            "status": "ERROR",
            "error": f"not a git repository: {err.strip() or repo.as_posix()}",
            "rc": 2,
        }

    findings: list[dict[str, Any]] = []
    config_report: dict[str, Any] = {"checked": check_config}
    if check_config:
        rc_em, em_out, _ = _git(repo, "config", "--get", "user.email")
        em_cls = _classify_email(em_out) if rc_em == 0 else "unset"
        rc_nm, nm_out, _ = _git(repo, "config", "--get", "user.name")
        name_set = rc_nm == 0 and bool(nm_out.strip())
        config_report.update({"user_name_set": name_set, "user_email_class": em_cls})
        if em_cls == "internal_domain" or (strict_noreply and em_cls not in ("unset",) and _is_flagged_class(em_cls)):
            findings.append(
                {
                    "scope": "git_config",
                    "category": em_cls,
                    "detail": "effective git user.email uses a non-public or internal domain class",
                }
            )

    if refs:
        target_refs = list(refs)
    else:
        rc_r, r_out, _ = _git(repo, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/tags")
        target_refs = [line.strip() for line in r_out.splitlines() if line.strip()] if rc_r == 0 else []

    ref_reports: dict[str, dict[str, Any]] = {}
    for ref in target_refs:
        rc_l, log_out, _ = _git(repo, "log", "--format=%ae|%ce", ref)
        if rc_l != 0:
            ref_reports[ref] = {"error": "unresolvable ref"}
            continue
        counts: dict[str, int] = {}
        commits = 0
        flagged_commits = 0
        for line in log_out.splitlines():
            commits += 1
            parts = line.split("|", 1)
            row_flagged = False
            for email in parts:
                cls = _classify_email(email)
                counts[cls] = counts.get(cls, 0) + 1
                if cls == "internal_domain" or (strict_noreply and _is_flagged_class(cls)):
                    row_flagged = True
            if row_flagged:
                flagged_commits += 1
        ref_reports[ref] = {
            "commits_scanned": commits,
            "flagged_commits": flagged_commits,
            "email_classes": dict(sorted(counts.items())),
        }
        if flagged_commits:
            findings.append(
                {
                    "scope": "commits",
                    "ref": ref,
                    "flagged_commits": flagged_commits,
                    "detail": "one or more commits carry a flagged email domain class (raw addresses omitted)",
                }
            )

    # Check annotated taggers
    rc_t, t_out, _ = _git(repo, "tag", "-l")
    tag_reports: dict[str, str] = {}
    if rc_t == 0:
        for tag in [ln.strip() for ln in t_out.splitlines() if ln.strip()]:
            rc_ty, ty_out, _ = _git(repo, "cat-file", "-t", tag)
            if rc_ty != 0 or ty_out.strip() != "tag":
                tag_reports[tag] = "lightweight"
                continue
            rc_c, raw_tag, _ = _git(repo, "cat-file", "tag", tag)
            tagger_cls = "absent"
            if rc_c == 0:
                for ln in raw_tag.splitlines():
                    if ln.startswith("tagger ") and "<" in ln and ">" in ln:
                        em = ln.split("<", 1)[1].split(">", 1)[0]
                        tagger_cls = _classify_email(em)
                        break
            tag_reports[tag] = tagger_cls
            if tagger_cls == "internal_domain" or (strict_noreply and _is_flagged_class(tagger_cls)):
                findings.append(
                    {
                        "scope": "tagger",
                        "tag": tag,
                        "category": tagger_cls,
                        "detail": "annotated tagger email carries a flagged domain class (raw address omitted)",
                    }
                )

    status = "CLEAN" if not findings else "FINDINGS"
    return {
        "status": status,
        "config": config_report,
        "refs": ref_reports,
        "tags": tag_reports,
        "findings": findings,
        "remediation": (
            "Configure a dedicated public user.name and a GitHub noreply email before "
            "creating new commits or tags; never rewrite existing public history automatically."
            if findings
            else None
        ),
        "rc": 0 if status == "CLEAN" else 1,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_git_metadata",
        description="Anonymized audit of public Git author, committer, tagger, and config metadata.",
    )
    parser.add_argument("--repo", default=".", help="Git repository path (default: .)")
    parser.add_argument("--ref", action="append", default=None, help="Specific ref(s) to scan (repeatable)")
    parser.add_argument("--skip-config", action="store_true", help="Skip effective git config user.email check")
    parser.add_argument(
        "--strict-noreply",
        action="store_true",
        help="Flag any non-noreply/non-localhost domain in addition to internal domains",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    result = audit_git_metadata(
        Path(args.repo),
        refs=args.ref,
        check_config=not args.skip_config,
        strict_noreply=bool(args.strict_noreply),
    )
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"[GIT-META] status={result['status']} findings={len(result.get('findings', []))}")
        for item in result.get("findings", []):
            print(f"  - {item.get('scope')}: {item.get('detail')}")
    return int(result.get("rc", 2))


if __name__ == "__main__":
    sys.exit(main())
