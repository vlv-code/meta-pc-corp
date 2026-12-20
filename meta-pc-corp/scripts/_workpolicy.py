"""Write-Policy resolver + gate (v1.2 §B / s2): read-only by default.

Single source of truth for the machine-readable ``policies/work.md``
directive block, the explicit-authorization vocabulary (per-call
``--confirm-write`` flag + exact-value ``ATTIC_ALLOW_WRITE=1`` env — the
Step 17 ``ATTIC_ALLOW_RED_ZONE`` precedent: never implicit), and the
refusal/log payloads shared by the CLI mutator gates, the hooks decision
class, and (from s3/s5 on) ``task_ledger.py`` / ``pref_ledger.py``.

Design posture (spec §2.1–§2.3):

- Fail-closed parsing mirrors ``resolve_red_policy`` (check_boundaries.py):
  fenced code blocks and HTML comments never activate; a duplicate,
  conflicting, malformed, or directive-less work.md FAILS CLOSED to
  ``deny``; only ``deny`` is a valid directive value today.
- Activation rule: the gate engages when the file EXISTS. Absent → the
  workspace is policy-free: ``active`` is False, results stay
  byte-identical (empty log fragment). ``init_attic`` on an UNinitialized
  target is EXEMPT (it scaffolds the policy itself); re-init of an
  initialized workspace is subject to the policy — the caller decides
  activation, this module decides the verdict.
- Authorization vocabulary: ``general`` scope accepts the flag OR the env;
  ``user-book`` scope (s3) is explicit-flag-ONLY (the env override
  deliberately does not apply); ``agent-book`` scope (s3) is
  pre-sanctioned (mandatory tracking is its own authorization);
  ``personalization-book`` scope (s5) follows the user-book flag-only
  discipline (explicit user instruction only).
- Refusals name BOTH authorization paths and are emitted BEFORE any
  mutation; every authorization is logged via ``write_log_fragment`` in
  the result and (where a report surface exists) the report — the
  honest-visibility posture of the Red-Zone override logging.

Zero runtime dependencies; Python 3.10+ stdlib only.
"""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

__all__ = [
    "VALID_WRITE_POLICIES",
    "VALID_WRITE_SCOPES",
    "WORK_WRITE_ENV",
    "WORK_WRITE_FLAG",
    "WORK_POLICY_RELPATH",
    "WorkPolicySpec",
    "parse_work_policy",
    "resolve_work_policy",
    "authorize_write",
    "write_log_fragment",
    "classify_bash_mutation",
]

#: The only valid directive value today (fail-closed: anything else is an error).
VALID_WRITE_POLICIES = frozenset({"deny"})

#: Authorization scopes (spec §2.3 + §5.4): general CLI mutators, the s3
#: task-book seam (agent book pre-sanctioned, user book flag-only), plus the
#: s5 personalization seam — explicit-instruction-only, same flag-only
#: discipline as the user book (the env override deliberately insufficient).
VALID_WRITE_SCOPES = ("general", "agent-book", "user-book", "personalization-book")

WORK_WRITE_ENV = "ATTIC_ALLOW_WRITE"
WORK_WRITE_FLAG = "--confirm-write"
WORK_POLICY_RELPATH = Path("policies") / "work.md"

_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
_HTML_POLICY_RE = re.compile(
    r"<!--\s*write-policy\s*:\s*([^>]*?)\s*-->", re.IGNORECASE
)
_HTML_COMMENT_STRIP_RE = re.compile(r"<!--.*?-->")
_LINE_POLICY_RE = re.compile(
    r"^\s*(?:\*\*|__)?Write\s+Policy(?:\*\*|__)?\s*:\s*(.*)$",
    re.IGNORECASE,
)


@dataclasses.dataclass
class WorkPolicySpec:
    """Parsed ``policies/work.md`` directive (boundaries.md-style discipline)."""

    write_policy: str | None = None
    policy_error: str | None = None


def parse_work_policy(path: Path) -> WorkPolicySpec:
    """Parse the work.md directive block, ignoring fenced code blocks.

    A MISSING file is the inactive state (no error): the gate engages only
    when the file exists. An existing file without a live directive, with
    duplicates/conflicts, or with an invalid value fails closed
    (``policy_error`` set — ``resolve_work_policy`` maps it to ``deny``).
    """
    target = Path(path)
    if not target.is_file():
        return WorkPolicySpec(write_policy=None, policy_error=None)
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return WorkPolicySpec(write_policy=None, policy_error=f"unreadable work policy file: {exc}")

    directives: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if fence_char is not None:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == fence_char and len(close_m.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue
        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            fence_char = open_m.group(1)[0]
            fence_len = len(open_m.group(1))
            continue
        for html_m in _HTML_POLICY_RE.finditer(line):
            directives.append(html_m.group(1).strip())
        line_no_html = _HTML_COMMENT_STRIP_RE.sub("", line)
        dir_m = _LINE_POLICY_RE.match(line_no_html)
        if dir_m:
            directives.append(re.sub(r"\s+#.*$", "", dir_m.group(1)).strip())
            continue

    if len(directives) > 1:
        return WorkPolicySpec(
            write_policy=None,
            policy_error=f"duplicate or conflicting Write Policy directives ({len(directives)} found)",
        )
    if not directives:
        return WorkPolicySpec(write_policy=None, policy_error="missing Write Policy directive")
    candidate = directives[0].strip().lower()
    if candidate not in VALID_WRITE_POLICIES:
        return WorkPolicySpec(write_policy=None, policy_error=f"invalid Write Policy value: {directives[0]!r}")
    return WorkPolicySpec(write_policy=candidate, policy_error=None)


def resolve_work_policy(spec: WorkPolicySpec) -> str | None:
    """Resolve the effective Write Policy; fail closed to ``deny`` on error.

    Returns ``None`` when the policy file is absent (gate inactive).
    """
    if spec.policy_error is not None:
        return "deny"
    return spec.write_policy


# v1.3 U2 INFO-1: scope-aware flag defaults for scoped refusal reasons.
# Mirrors the dedicated per-call flags the book CLIs expose (task_ledger
# ``--user-book``, pref_ledger ``--personalization``); general/agent-book
# keep the historic ``--confirm-write`` wording.
_SCOPED_FLAG_DEFAULTS = {
    "user-book": "--user-book",
    "personalization-book": "--personalization",
}


def authorize_write(
    root: Path,
    *,
    confirm: bool = False,
    scope: str = "general",
    flag_name: str | None = None,
) -> dict[str, object]:
    """Gate decision for one mutation under the deployed Write Policy.

    Returns a dict with ``allowed``, ``active``, ``write_policy``,
    ``authorization`` (``"flag"`` / ``"env"`` / ``"pre-sanctioned"`` / None),
    ``policy_error`` and ``refusal`` (payload naming BOTH authorization
    paths, emitted BEFORE any mutation). Scope semantics (spec §2.3/§5.4):
    ``general`` = flag or env; ``agent-book`` = pre-sanctioned;
    ``user-book`` = explicit flag only (env deliberately insufficient);
    ``personalization-book`` (s5) = explicit flag only, same discipline.

    ``flag_name`` (s3 addition; v1.3 U2 INFO-1: scope-aware default): the
    name of the scope's dedicated per-call flag as it appears in the refusal
    reason. ``None`` (the default) resolves per scope — ``user-book`` ->
    ``--user-book``, ``personalization-book`` -> ``--personalization``
    (mirroring the flags ``task_ledger``/``pref_ledger`` pass explicitly);
    ``general``/``agent-book`` keep ``--confirm-write``. An explicit value
    always wins.
    """
    if scope not in VALID_WRITE_SCOPES:
        raise ValueError(f"unknown write scope: {scope!r}")
    if flag_name is None:
        # v1.3 U2 INFO-1: a scoped refusal must name the flag that actually
        # authorizes that scope (the bare --confirm-write default was a
        # landmine for scoped callers).
        flag_name = _SCOPED_FLAG_DEFAULTS.get(scope, WORK_WRITE_FLAG)
    spec = parse_work_policy(Path(root) / WORK_POLICY_RELPATH)
    effective = resolve_work_policy(spec)
    if effective is None:
        # Gate inactive: policy-free workspace — byte-identical results.
        return {
            "allowed": True,
            "active": False,
            "write_policy": None,
            "authorization": None,
            "policy_error": None,
            "refusal": None,
        }

    authorization: str | None = None
    if scope == "agent-book":
        authorization = "pre-sanctioned"
    elif confirm:
        authorization = "flag"
    elif scope not in ("user-book", "personalization-book") and os.environ.get(WORK_WRITE_ENV) == "1":
        authorization = "env"

    if authorization is not None:
        return {
            "allowed": True,
            "active": True,
            "write_policy": effective,
            "authorization": authorization,
            "policy_error": spec.policy_error,
            "refusal": None,
        }

    if scope == "user-book":
        reason = (
            f"Write Policy: {effective} — user-book write refused before any "
            f"mutation; the user book requires an explicit per-call "
            f"{flag_name} (the env override deliberately does NOT apply "
            f"to the user book)"
        )
    elif scope == "personalization-book":
        reason = (
            f"Write Policy: {effective} — personalization write refused before "
            f"any mutation; the personalization section requires an explicit "
            f"per-call {flag_name} (explicit user instruction; the env "
            f"override deliberately does NOT apply)"
        )
    else:
        reason = (
            f"Write Policy: {effective} — mutation refused before any write; "
            f"authorize per call with {WORK_WRITE_FLAG}, or export "
            f"{WORK_WRITE_ENV} with the exact value 1 (never implicit); "
            f"Green Zone stays free-write"
        )
    return {
        "allowed": False,
        "active": True,
        "write_policy": effective,
        "authorization": None,
        "policy_error": spec.policy_error,
        "refusal": {
            "status": "REFUSED_WRITE_POLICY",
            "write_policy": effective,
            "reason": reason,
            "rc": 1,
        },
    }


def write_log_fragment(auth: dict[str, object]) -> dict[str, object]:
    """Result/report log fragment for an authorization exercise (or {}).

    Empty when the gate is inactive — policy-free workspaces keep
    byte-identical results. When active, carries the honest-visibility
    keys: the deployed policy, whether an override was exercised, and its
    source (flag / env / pre-sanctioned).
    """
    if not auth.get("active"):
        return {}
    authorization = auth.get("authorization")
    return {
        "write_policy": auth.get("write_policy"),
        "write_override": authorization is not None,
        "write_authorization": authorization,
    }


# -- bash mutation classifier (hooks layer, best-effort; spec §2.4) -------------

_MUTATION_VERBS = frozenset(
    {
        "rm", "rmdir", "mv", "cp", "mkdir", "touch", "tee", "dd",
        "truncate", "chmod", "chown", "ln", "install",
    }
)
_GIT_MUTATION_SUBCMDS = frozenset(
    {
        "commit", "apply", "am", "checkout", "switch", "reset", "clean",
        "merge", "rebase", "add", "rm", "mv", "restore",
    }
)
_WRAPPER_TOKENS = frozenset({"sudo", "env", "command", "nohup", "time"})
_SEGMENT_SPLIT_RE = re.compile(r"[;&|\n]|\$\(|`")
_REDIRECT_RE = re.compile(r">{1,2}\s*([^\s;&|<>()]+)")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SED_EXPR_RE = re.compile(r"^[eswcdu][\\/]")


def _segment_prog(tokens: list[str]) -> tuple[str, list[str]]:
    """Strip wrappers/env-assignments; return (program basename, args)."""
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        low = tok.lower()
        base = low.replace("\\", "/").rsplit("/", 1)[-1]
        if base in _WRAPPER_TOKENS or _ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        return base, tokens[idx + 1 :]
    return "", []


def classify_bash_mutation(command: str) -> tuple[bool, list[str]]:
    """Best-effort: is this a mutation-shaped shell command + file targets?

    Conservative by design (the hooks layer is best-effort; the CLI layer is
    the enforceable core): mutation verbs, in-place ``sed``/``perl``,
    mutating ``git`` subcommands, and output redirections mark a command
    mutation-shaped; extracted targets (redirect destinations + non-flag
    verb arguments, best effort) feed the Green-Zone carve-out at the call
    site. A mutation-shaped command with NO extractable targets is reported
    as target-less — the caller fails it closed (unverifiable greenness).
    """
    targets: list[str] = []
    is_mutation = False
    for segment in _SEGMENT_SPLIT_RE.split(command):
        segment = segment.strip()
        if not segment:
            continue
        for match in _REDIRECT_RE.finditer(segment):
            raw_target = match.group(1).strip("\"'")
            if (
                raw_target
                and not raw_target.startswith("/dev/")
                and not raw_target.startswith("&")
            ):
                targets.append(raw_target)
                is_mutation = True
        tokens = segment.split()
        if not tokens:
            continue
        prog, args = _segment_prog(tokens)
        if prog in _MUTATION_VERBS:
            is_mutation = True
            for arg in args:
                if arg.startswith("-"):
                    continue
                cleaned = arg.strip("\"'")
                if cleaned:
                    targets.append(cleaned)
        elif prog in ("sed", "perl"):
            in_place = any(
                arg in ("-i", "--in-place") or (arg.startswith("-") and not arg.startswith("--") and "i" in arg)
                for arg in args
            )
            if in_place:
                is_mutation = True
                for arg in args:
                    if arg.startswith("-") or _SED_EXPR_RE.match(arg):
                        continue
                    cleaned = arg.strip("\"'")
                    if cleaned:
                        targets.append(cleaned)
        elif prog == "git":
            subcmd = next((a for a in args if not a.startswith("-")), "")
            if subcmd.lower() in _GIT_MUTATION_SUBCMDS:
                is_mutation = True
    return is_mutation, targets