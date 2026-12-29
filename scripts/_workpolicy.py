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
    "VALID_MAINTENANCE_MODES",
    "VALID_WRITE_SCOPES",
    "WORK_WRITE_ENV",
    "WORK_WRITE_FLAG",
    "WORK_POLICY_RELPATH",
    "WorkPolicySpec",
    "parse_work_policy",
    "resolve_work_policy",
    "resolve_maintenance_mode",
    "authorize_write",
    "write_log_fragment",
    "classify_bash_mutation",
]

#: The only valid directive value today (fail-closed: anything else is an error).
VALID_WRITE_POLICIES = frozenset({"deny"})

#: A45-W2 (audit §3): the valid Maintenance Mode directive values. Absent ->
#: ``manual``; a malformed/empty/repeated/contradictory/unknown directive
#: BLOCKS automatic authority (fails closed to ``manual`` — a policy error is
#: NEVER consent). The automatic option is opened to users only after the W3
#: enforcement readiness (mechanism built in W2, exposed in W3).
VALID_MAINTENANCE_MODES = frozenset({"manual", "automatic"})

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
# A45-W2: the Maintenance Mode directive — the SAME discipline as the Write
# Policy block (fenced examples and prose comments never activate; the
# purpose-built hyphenated HTML carrier form does — write-policy mirror).
_HTML_MODE_RE = re.compile(
    r"<!--\s*maintenance-mode\s*:\s*([^>]*?)\s*-->", re.IGNORECASE
)
_LINE_MODE_RE = re.compile(
    r"^\s*(?:\*\*|__)?Maintenance\s+Mode(?:\*\*|__)?\s*:\s*(.*)$",
    re.IGNORECASE,
)


@dataclasses.dataclass
class WorkPolicySpec:
    """Parsed ``policies/work.md`` directive (boundaries.md-style discipline).

    A45-W2: ``maintenance_mode`` / ``mode_error`` carry the optional
    ``Maintenance Mode:`` directive — independent of the Write Policy parse
    (a mode error never corrupts the write-policy verdict and vice versa).
    """

    write_policy: str | None = None
    policy_error: str | None = None
    maintenance_mode: str | None = None
    mode_error: str | None = None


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
    mode_directives: list[str] = []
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
        for html_m in _HTML_MODE_RE.finditer(line):
            mode_directives.append(html_m.group(1).strip())
        line_no_html = _HTML_COMMENT_STRIP_RE.sub("", line)
        mode_m = _LINE_MODE_RE.match(line_no_html)
        if mode_m:
            mode_directives.append(re.sub(r"\s+#.*$", "", mode_m.group(1)).strip())
        dir_m = _LINE_POLICY_RE.match(line_no_html)
        if dir_m:
            directives.append(re.sub(r"\s+#.*$", "", dir_m.group(1)).strip())
            continue

    maintenance_mode, mode_error = _resolve_mode_fields(mode_directives)
    if len(directives) > 1:
        return WorkPolicySpec(
            write_policy=None,
            policy_error=f"duplicate or conflicting Write Policy directives ({len(directives)} found)",
            maintenance_mode=maintenance_mode,
            mode_error=mode_error,
        )
    if not directives:
        return WorkPolicySpec(
            write_policy=None,
            policy_error="missing Write Policy directive",
            maintenance_mode=maintenance_mode,
            mode_error=mode_error,
        )
    candidate = directives[0].strip().lower()
    if candidate not in VALID_WRITE_POLICIES:
        return WorkPolicySpec(
            write_policy=None,
            policy_error=f"invalid Write Policy value: {directives[0]!r}",
            maintenance_mode=maintenance_mode,
            mode_error=mode_error,
        )
    return WorkPolicySpec(
        write_policy=candidate,
        policy_error=None,
        maintenance_mode=maintenance_mode,
        mode_error=mode_error,
    )


def _resolve_mode_fields(mode_directives: list[str]) -> tuple[str | None, str | None]:
    """A45-W2: validate the collected Maintenance Mode directives.

    Returns ``(maintenance_mode, mode_error)``. ABSENT is a clean state
    (``(None, None)`` -> effective manual, no error — §3: absent directive and
    install without an explicitly chosen mode both mean manual). EMPTY /
    REPEATED / CONTRADICTORY / UNKNOWN set ``mode_error`` and withhold the
    mode (automatic authority blocked — a policy error is NEVER consent).
    """
    if len(mode_directives) > 1:
        return None, (
            f"duplicate or conflicting Maintenance Mode directives "
            f"({len(mode_directives)} found)"
        )
    if not mode_directives:
        return None, None
    raw = mode_directives[0]
    candidate = raw.strip().lower()
    if not candidate:
        return None, "empty Maintenance Mode directive"
    if candidate not in VALID_MAINTENANCE_MODES:
        return None, f"invalid Maintenance Mode value: {raw!r}"
    return candidate, None


def resolve_work_policy(spec: WorkPolicySpec) -> str | None:
    """Resolve the effective Write Policy; fail closed to ``deny`` on error.

    Returns ``None`` when the policy file is absent (gate inactive).
    """
    if spec.policy_error is not None:
        return "deny"
    return spec.write_policy


def resolve_maintenance_mode(spec: WorkPolicySpec) -> str:
    """Resolve the effective Maintenance Mode; fail closed to ``manual``.

    A45-W2 (§3): ``mode_error`` (empty/repeated/contradictory/unknown) BLOCKS
    automatic authority — a policy error is NEVER consent. An absent directive
    and an absent file both resolve to ``manual`` (legacy default, no
    automatic authority). Enforcement of the automatic branch is W3; this
    resolver is the single source for consumers (inspect, routes, authorize).
    """
    if spec.mode_error is not None:
        return "manual"
    return spec.maintenance_mode or "manual"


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
    maintenance_auto: bool = False,
) -> dict[str, object]:
    """Gate decision for one mutation under the deployed Write Policy.

    Returns a dict with ``allowed``, ``active``, ``write_policy``,
    ``authorization`` (``"flag"`` / ``"env"`` / ``"pre-sanctioned"`` /
    ``"maintenance-auto"`` / None), ``policy_error`` and ``refusal``
    (payload naming BOTH authorization paths, emitted BEFORE any mutation).
    Scope semantics (spec §2.3/§5.4):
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

    A45-W3 (report §5 item 1) — ``maintenance_auto``: the ONE DECISION
    SOURCE extension. Allowed ONLY inside verified profile procedures
    (the apply_changes automatic branch, the record_exp validated addition);
    the mode is RE-CHECKED here as defense in depth — a foreign CLI, input
    JSON, task description, or file content can NEVER declare an operation
    trusted (only the operator-sanctioned standing mode choice, set via the
    init question or tune-attic, can). The general scope only: scoped books
    keep their flag-only discipline (``maintenance_auto`` is ignored there).
    Legacy calls (``maintenance_auto=False``) are byte-identical.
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

    if maintenance_auto and scope == "general":
        mode = resolve_maintenance_mode(spec)
        base: dict[str, object] = {
            "allowed": False,
            "active": True,
            "write_policy": effective,
            "authorization": None,
            "policy_error": spec.policy_error,
            "maintenance_mode": mode,
            "refusal": None,
        }
        if mode != "automatic":
            detail = (
                f" (mode directive error: {spec.mode_error})" if spec.mode_error else ""
            )
            return {
                **base,
                "refusal": {
                    "status": "REFUSED_WRITE_POLICY",
                    "write_policy": effective,
                    "reason": (
                        f"Write Policy: {effective} — maintenance-auto refused: the "
                        f"effective Maintenance Mode is '{mode}'{detail}; the automatic "
                        "branch is unavailable and an integrity hash grants no rights — "
                        f"use the manual approval path (per-call {WORK_WRITE_FLAG})"
                    ),
                    "rc": 1,
                },
            }
        # An explicit per-call flag WINS the precedence — honest logging.
        authorization = "flag" if confirm else "maintenance-auto"
        return {
            **base,
            "allowed": True,
            "authorization": authorization,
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
    source (flag / env / pre-sanctioned / maintenance-auto).

    A45-W3 (report §5 item 9): the maintenance-auto authorization carries
    the effective mode additively — a computed hash is NOT proof of user
    consent, and the mode record distinguishes it from flag/env/pre-sanctioned.
    """
    if not auth.get("active"):
        return {}
    authorization = auth.get("authorization")
    fragment: dict[str, object] = {
        "write_policy": auth.get("write_policy"),
        "write_override": authorization is not None,
        "write_authorization": authorization,
    }
    if authorization == "maintenance-auto":
        fragment["maintenance_mode"] = auth.get("maintenance_mode")
    return fragment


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
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SED_EXPR_RE = re.compile(r"^[eswcdu][\\/]")
_FD_REDIR_PREFIX_RE = re.compile(r"^(?:\d+|&)$")

# Flags that consume the NEXT token as their value (so that value is not
# mistaken for a file target when parsing cp/mv/sed/perl/chmod/etc.).
_FLAGS_WITH_VALUE: dict[str, frozenset[str]] = {
    "cp": frozenset({"-t", "--target-directory", "-S", "--suffix", "--backup"}),
    "mv": frozenset({"-t", "--target-directory", "-S", "--suffix", "--backup"}),
    "install": frozenset({"-t", "--target-directory", "-m", "-o", "-g", "-S", "--suffix"}),
    "ln": frozenset({"-t", "--target-directory", "-S", "--suffix"}),
    "mkdir": frozenset({"-m", "--mode"}),
    "touch": frozenset({"-d", "--date", "-r", "--reference", "-t"}),
    "truncate": frozenset({"-s", "--size", "-r", "--reference"}),
    "chmod": frozenset({"--reference"}),
    "chown": frozenset({"--reference", "--from"}),
    "sed": frozenset({"-e", "--expression", "-f", "--file"}),
    "perl": frozenset({"-e", "-E", "-I", "-M", "-m"}),
}


def _split_shell_segments_quote_aware(command: str) -> tuple[list[str], bool]:
    """Split a shell command into top-level command segments AND embedded
    command substitutions (``$(...)`` / backticks), strictly respecting single
    quotes, double quotes, and backslash escapes.

    Returns ``(segments, unbalanced_quotes)``. Quoted text like
    ``record_exp.py --summary "sed -i 'a|b'; foo > bar"`` stays ONE single
    segment so string payloads never masquerade as shell commands or redirects,
    while ``echo "$(rm knowledge/x.md)"`` still extracts the inner substitution
    so bypasses cannot hide inside double quotes.
    """
    segments: list[str] = []
    cur: list[str] = []
    n = len(command)
    i = 0
    in_single = False
    in_double = False

    def _flush() -> None:
        text = "".join(cur).strip()
        if text:
            segments.append(text)
        cur.clear()

    while i < n:
        ch = command[i]
        if in_single:
            if ch == "'":
                in_single = False
            cur.append(ch)
            i += 1
            continue

        if ch == "\\" and i + 1 < n:
            cur.append(ch)
            cur.append(command[i + 1])
            i += 2
            continue

        if in_double:
            if ch == '"':
                in_double = False
                cur.append(ch)
                i += 1
                continue
            if ch == "$" and i + 1 < n and command[i + 1] == "(":
                inner, next_i, ok = _extract_dollar_paren(command, i + 2)
                if not ok:
                    return segments, True
                sub_segs, sub_bad = _split_shell_segments_quote_aware(inner)
                if sub_bad:
                    return segments, True
                segments.extend(sub_segs)
                cur.append("__SUBCMD__")
                i = next_i
                continue
            if ch == "`":
                inner, next_i, ok = _extract_backtick(command, i + 1)
                if not ok:
                    return segments, True
                sub_segs, sub_bad = _split_shell_segments_quote_aware(inner)
                if sub_bad:
                    return segments, True
                segments.extend(sub_segs)
                cur.append("__SUBCMD__")
                i = next_i
                continue
            cur.append(ch)
            i += 1
            continue

        # Outside all quotes
        if ch == "'":
            in_single = True
            cur.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            cur.append(ch)
            i += 1
            continue
        if ch == "$" and i + 1 < n and command[i + 1] == "(":
            inner, next_i, ok = _extract_dollar_paren(command, i + 2)
            if not ok:
                return segments, True
            sub_segs, sub_bad = _split_shell_segments_quote_aware(inner)
            if sub_bad:
                return segments, True
            segments.extend(sub_segs)
            cur.append("__SUBCMD__")
            i = next_i
            continue
        if ch == "`":
            inner, next_i, ok = _extract_backtick(command, i + 1)
            if not ok:
                return segments, True
            sub_segs, sub_bad = _split_shell_segments_quote_aware(inner)
            if sub_bad:
                return segments, True
            segments.extend(sub_segs)
            cur.append("__SUBCMD__")
            i = next_i
            continue
        if ch in (";", "\n"):
            _flush()
            i += 1
            continue
        if ch == "|":
            # Keep `>|` (noclobber redirect) inside the segment!
            if cur and cur[-1] == ">":
                cur.append(ch)
                i += 1
                continue
            _flush()
            i += 2 if (i + 1 < n and command[i + 1] == "|") else 1
            continue
        if ch == "&":
            # Keep `2>&1`, `>&2`, `&>` inside the segment (redirections, not separators)
            prev_ch = cur[-1] if cur else ""
            next_ch = command[i + 1] if i + 1 < n else ""
            if prev_ch == ">" or next_ch == ">":
                cur.append(ch)
                i += 1
                continue
            _flush()
            i += 2 if next_ch == "&" else 1
            continue
        cur.append(ch)
        i += 1

    _flush()
    return segments, (in_single or in_double)


def _extract_dollar_paren(command: str, start: int) -> tuple[str, int, bool]:
    """Extract balanced ``$( ... )`` body starting right after ``$(``."""
    depth = 1
    i = start
    n = len(command)
    in_s = False
    in_d = False
    while i < n:
        ch = command[i]
        if in_s:
            if ch == "'":
                in_s = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if in_d:
            if ch == '"':
                in_d = False
            i += 1
            continue
        if ch == "'":
            in_s = True
        elif ch == '"':
            in_d = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return command[start:i], i + 1, True
        i += 1
    return "", n, False


def _extract_backtick(command: str, start: int) -> tuple[str, int, bool]:
    """Extract backtick substitution body starting right after opening `` ` ``."""
    i = start
    n = len(command)
    while i < n:
        ch = command[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "`":
            return command[start:i], i + 1, True
        i += 1
    return "", n, False


def _tokenize_segment_and_redirects(segment: str) -> tuple[list[str], list[str], bool]:
    """Tokenize ONE shell segment respecting quotes and extract unquoted ``>`` / ``>>`` targets.

    Returns ``(tokens, redirect_targets, has_unquoted_redirect)``.
    Quoted ``>`` characters (e.g. inside ``--summary "a > b"``) are treated as
    ordinary text inside their token and NEVER trigger a false redirect target.
    """
    raw_items: list[tuple[str, bool]] = []  # (value, is_redirect_op)
    buf: list[str] = []
    has_token = False
    n = len(segment)
    i = 0
    in_s = False
    in_d = False

    def _emit() -> None:
        nonlocal has_token
        if has_token or buf:
            raw_items.append(("".join(buf), False))
            buf.clear()
            has_token = False

    while i < n:
        ch = segment[i]
        if in_s:
            if ch == "'":
                in_s = False
            else:
                buf.append(ch)
            i += 1
            continue
        if in_d:
            if ch == "\\" and i + 1 < n and segment[i + 1] in ('"', "\\", "$", "`"):
                buf.append(segment[i + 1])
                i += 2
                continue
            if ch == '"':
                in_d = False
            else:
                buf.append(ch)
            i += 1
            continue

        # Outside quotes
        if ch == "'":
            in_s = True
            has_token = True
            i += 1
            continue
        if ch == '"':
            in_d = True
            has_token = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(segment[i + 1])
            has_token = True
            i += 2
            continue
        if ch.isspace():
            _emit()
            i += 1
            continue
        if ch == ">":
            prefix = "".join(buf)
            if prefix and _FD_REDIR_PREFIX_RE.match(prefix):
                buf.clear()
                has_token = False
            else:
                _emit()
            op = ">"
            if i + 1 < n and segment[i + 1] in (">", "|", "&"):
                op += segment[i + 1]
                i += 2
            else:
                i += 1
            raw_items.append((op, True))
            continue
        buf.append(ch)
        has_token = True
        i += 1

    _emit()

    tokens: list[str] = []
    redirect_targets: list[str] = []
    has_redirect = False
    idx = 0
    while idx < len(raw_items):
        val, is_redir = raw_items[idx]
        if is_redir:
            if idx + 1 < len(raw_items) and not raw_items[idx + 1][1]:
                target = raw_items[idx + 1][0]
                idx += 2
                # `>&2`, `>&-`, `>/dev/null` are fd dups or null sinks, not file writes
                if val == ">&" and (target.isdigit() or target == "-"):
                    continue
                if target.startswith("&") or target.startswith("/dev/"):
                    continue
                if target:
                    redirect_targets.append(target)
                    has_redirect = True
            else:
                # Dangling redirect operator -> fail closed
                has_redirect = True
                idx += 1
            continue
        tokens.append(val)
        idx += 1

    return tokens, redirect_targets, has_redirect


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


def _extract_verb_targets(prog: str, args: list[str]) -> list[str]:
    """Extract ONLY the mutated target path(s) for a shell mutation verb.

    Avoids misclassifying read sources (e.g. ``cp src dst`` only mutates ``dst``),
    option values (``-m 755``, ``-s 0``, ``-e 's/a/b/'``), or sed/perl scripts
    as write targets (field report §5 fix).
    """
    value_flags = _FLAGS_WITH_VALUE.get(prog, frozenset())
    target_dir: str | None = None
    positional: list[str] = []
    has_expr_flag = False
    i = 0
    end_of_opts = False

    while i < len(args):
        arg = args[i]
        if not end_of_opts and arg == "--":
            end_of_opts = True
            i += 1
            continue
        if not end_of_opts and arg.startswith("-"):
            if prog in ("sed", "perl") and (
                arg in ("-e", "-E", "-f", "--expression", "--file")
                or arg.startswith(("--expression=", "--file="))
            ):
                has_expr_flag = True
            if prog in ("cp", "mv", "install", "ln"):
                if arg in ("-t", "--target-directory") and i + 1 < len(args):
                    target_dir = args[i + 1]
                    i += 2
                    continue
                if arg.startswith("--target-directory="):
                    target_dir = arg.split("=", 1)[1]
                    i += 1
                    continue
            # BSD sed `-i ''` or `-i ""` (empty backup extension argument)
            if prog == "sed" and arg == "-i" and i + 1 < len(args) and args[i + 1] == "":
                i += 2
                continue
            if arg in value_flags and i + 1 < len(args):
                i += 2
                continue
            i += 1
            continue
        positional.append(arg)
        i += 1

    if prog == "dd":
        dd_targets: list[str] = []
        for p in positional:
            if p.startswith("of=") and len(p) > 3:
                dd_targets.append(p[3:])
        return dd_targets

    if prog in ("cp", "install", "ln"):
        if target_dir is not None:
            return [target_dir]
        if len(positional) >= 2:
            # Sources are read-only; ONLY the final destination is mutated.
            return [positional[-1]]
        return positional

    if prog == "mv":
        # mv mutates BOTH sources (unlink) and destination (write).
        out = list(positional)
        if target_dir is not None:
            out.append(target_dir)
        return out

    if prog in ("chmod", "chown"):
        # First positional is mode or owner:group unless --reference was passed.
        used_ref = any(a == "--reference" or a.startswith("--reference=") for a in args)
        return positional if used_ref else positional[1:]

    if prog in ("sed", "perl"):
        files = list(positional)
        if not has_expr_flag and files:
            # First positional is the inline sed/perl script expression, not a file.
            files = files[1:]
        return [f for f in files if f and not _SED_EXPR_RE.match(f)]

    return [p for p in positional if p]


def classify_bash_mutation(command: str) -> tuple[bool, list[str]]:
    """Best-effort, quote-aware classifier for mutation-shaped shell commands + targets.

    Conservative by design (the hooks layer is best-effort; the CLI layer is
    the enforceable core): mutation verbs, in-place ``sed``/``perl``,
    mutating ``git`` subcommands, and unquoted output redirections mark a
    command mutation-shaped; extracted write targets (redirect destinations +
    mutated destination arguments, NOT read sources or quoted message strings)
    feed the Green-Zone carve-out at the call site. A mutation-shaped command
    with NO extractable targets (or unbalanced quotes) fails closed as
    target-less (unverifiable greenness).
    """
    segments, unbalanced = _split_shell_segments_quote_aware(command)
    if unbalanced:
        # Unbalanced quotes cannot be safely parsed -> fail closed as target-less mutation.
        return True, []

    targets: list[str] = []
    is_mutation = False
    for segment in segments:
        tokens, redir_targets, has_redir = _tokenize_segment_and_redirects(segment)
        if has_redir:
            is_mutation = True
            targets.extend(redir_targets)
        if not tokens:
            continue
        prog, args = _segment_prog(tokens)
        if prog in _MUTATION_VERBS:
            is_mutation = True
            targets.extend(_extract_verb_targets(prog, args))
        elif prog in ("sed", "perl"):
            in_place = any(
                arg in ("-i", "--in-place")
                or arg.startswith("--in-place=")
                or (arg.startswith("-") and not arg.startswith("--") and "i" in arg)
                for arg in args
            )
            if in_place:
                is_mutation = True
                targets.extend(_extract_verb_targets(prog, args))
        elif prog == "git":
            subcmd = next((a for a in args if not a.startswith("-")), "")
            if subcmd.lower() in _GIT_MUTATION_SUBCMDS:
                is_mutation = True
    return is_mutation, targets