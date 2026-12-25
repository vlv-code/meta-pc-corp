#!/usr/bin/env python3
"""Access allowlist and shell command guard for meta-pc-corp."""
from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from scripts._common import find_attic_root, parse_frontmatter
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._common import find_attic_root, parse_frontmatter

VALID_UNKNOWN_MODEL_POLICIES = frozenset({"warn", "deny"})
VALID_GIT_REMOTE_POLICIES = frozenset({"forbid", "allowlist"})
# v1.2 §D (s4): push is OPTIONAL in initialized attic workspaces — "disabled"
# is the shipped fail-closed default; "enabled" is an explicit operator
# instruction (a manual Red-Zone policy edit), never implicit.
VALID_PUSH_POLICIES = frozenset({"disabled", "enabled"})

# --- Fail-closed named access profiles (review backlog §2, P0-2) ---------------
#
# Both profiles share the same deny-by-default core: explicit harness list,
# explicit local-model allowlist, unknown-model deny, loopback-only endpoint
# allowlist. They differ ONLY in the git-remote posture and the intent of the
# allowlist structure (corp-managed starts centrally-managed and empty, i.e.
# deny-all remotes until an operator adds approved corporate URLs — never
# weaker than corp-strict in any dimension). Unknown profile names fail closed
# through ``get_access_profile`` (ValueError), never through a silent default.

VALID_ACCESS_PROFILES = ("corp-strict", "corp-managed")
DEFAULT_ACCESS_PROFILE = "corp-strict"

_PROFILE_HARNESSES = [
    "claude-code",
    "zcode",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
    "opencode",
]
_PROFILE_LOCAL_MODELS = ["local/*", "ollama/*", "vllm/*", "llama.cpp/*"]
_LOOPBACK_ENDPOINTS = ["http://127.0.0.1:*", "http://localhost:*"]

ACCESS_PROFILES: dict[str, dict[str, object]] = {
    "corp-strict": {
        "allowed_harnesses": list(_PROFILE_HARNESSES),
        "allowed_models": list(_PROFILE_LOCAL_MODELS),
        "unknown_model_policy": "deny",
        "allowed_endpoints": list(_LOOPBACK_ENDPOINTS),
        "git_remote_policy": "forbid",
        "allowed_git_remotes": [],
        # v1.2 §D (s4): push OPTIONAL — disabled by default in both profiles.
        "push_policy": "disabled",
    },
    "corp-managed": {
        "allowed_harnesses": list(_PROFILE_HARNESSES),
        "allowed_models": list(_PROFILE_LOCAL_MODELS),
        # Fail-closed North Star: deny is strictly stronger than the legacy
        # wildcard default's ``warn`` in every dimension the engine measures.
        "unknown_model_policy": "deny",
        "allowed_endpoints": list(_LOOPBACK_ENDPOINTS),
        # Centrally-managed allowlist STRUCTURE: remotes start empty
        # (deny-all); operators add approved corporate inference/git URLs from
        # central configuration instead of weakening the core.
        "git_remote_policy": "allowlist",
        "allowed_git_remotes": [],
        "push_policy": "disabled",
    },
}


def get_access_profile(name: str | None) -> dict[str, object]:
    """Return a fresh copy of the named access profile; fail closed on unknown names."""
    if not isinstance(name, str) or name not in ACCESS_PROFILES:
        raise ValueError(
            f"unknown access profile: {name!r} "
            f"(valid: {', '.join(VALID_ACCESS_PROFILES)})"
        )
    profile = ACCESS_PROFILES[name]
    return {
        key: (list(value) if isinstance(value, list) else value)
        for key, value in profile.items()
    }

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")

_SAFE_PRESENCE_PATTERNS = (
    re.compile(
        r'^\[\s+-(?:n|z)\s+(?:"\$\{?ANTIGRAVITY_CSRF_TOKEN\}?"|\$\{?ANTIGRAVITY_CSRF_TOKEN\}?)\s+\]$'
    ),
    re.compile(
        r'^\[\[\s+-(?:n|z|v)\s+(?:"?\$\{?ANTIGRAVITY_CSRF_TOKEN\}?"?|ANTIGRAVITY_CSRF_TOKEN)\s+\]\]$'
    ),
    re.compile(
        r'^test\s+-(?:n|z)\s+(?:"\$\{?ANTIGRAVITY_CSRF_TOKEN\}?"|\$\{?ANTIGRAVITY_CSRF_TOKEN\}?)$'
    ),
    re.compile(
        r"^Test-Path\s+(?:env:|Env:\\?)ANTIGRAVITY_CSRF_TOKEN$",
        re.IGNORECASE,
    ),
)

_TOKEN_LEAK_PATTERNS = (
    re.compile(r"\$(?:\{)?ANTIGRAVITY_CSRF[A-Za-z0-9_]*"),
    re.compile(r"\$env:ANTIGRAVITY_CSRF[A-Za-z0-9_]*", re.IGNORECASE),
    re.compile(r"%ANTIGRAVITY_CSRF[A-Za-z0-9_]*%", re.IGNORECASE),
    re.compile(r"\benv:(?:\\)?ANTIGRAVITY_CSRF[A-Za-z0-9_]*", re.IGNORECASE),
    re.compile(r"os\.environ[^\n;]*ANTIGRAVITY_CSRF"),
)

# H4 class 6 (audit L88): environment-dump vectors beyond the CSRF-specific
# patterns — /proc environ reads and Python env-access payloads.
_ENV_DUMP_PATTERNS = (
    (
        re.compile(r"/proc/(?:self|\d+)/environ"),
        "reading /proc/<pid>/environ is forbidden (environment dump vector, H4)",
    ),
    (
        re.compile(r"\bos\.getenv\s*\("),
        "os.getenv is forbidden as an environment dump vector (H4)",
    ),
    (
        re.compile(r"\bos\.environ\b"),
        "os.environ access is forbidden as an environment dump vector (H4)",
    ),
)

_GIT_GLOBAL_VALUE_OPTS = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--exec-path",
        "--config-env",
    }
)

_GIT_COMMIT_VALUE_OPTS = frozenset(
    {
        "-m",
        "--message",
        "-F",
        "--file",
        "-C",
        "--reuse-message",
        "-c",
        "--reedit-message",
        "-t",
        "--template",
        "--cleanup",
        "--author",
        "--date",
        "--fixup",
        "--squash",
        "--trailer",
        "--pathspec-from-file",
    }
)

_GIT_PUSH_VALUE_OPTS = frozenset(
    {
        "-o",
        "--push-option",
        "--receive-pack",
        "--exec",
        "--repo",
    }
)

# H4 classes 2+5 (audit L84, L87): git config keys that can redirect push
# destinations or command execution. `-c` injection or `git config` writes
# to these are denied unconditionally — under every policy — because they
# would silently re-point the allowlist's URL checks or smuggle
# subcommands/hooks. Deliberately tight: non-audit execution-redirect keys
# (filter./gpg./core.pager/diff.*) are NOT listed — denying them would
# over-block legitimate LFS/signing/pager usage; residual, disclosed.
_GIT_SENSITIVE_CONFIG_PREFIXES = (
    "alias.",
    "url.",
    "remote.",
    "credential.",
    "core.hookspath",
    "core.sshcommand",
    "core.gitproxy",
    "core.askpass",
)


def _git_config_key_sensitive(key: str) -> bool:
    k = key.strip().lower()
    return any(k.startswith(p) for p in _GIT_SENSITIVE_CONFIG_PREFIXES)


@dataclasses.dataclass
class AccessPolicy:
    """Parsed access and git-remote policy from ``policies/access.md``."""

    allowed_harnesses: list[str]
    allowed_models: list[str]
    unknown_model_policy: str
    git_remote_policy: str
    allowed_git_remotes: list[str]
    allowed_endpoints: list[str] = dataclasses.field(default_factory=list)
    #: v1.2 §D (s4): "disabled" (shipped default, fail-closed) | "enabled"
    #: (explicit operator instruction — a manual frontmatter edit).
    push_policy: str = "disabled"
    parse_error: str | None = None


def _fail_policy(error: str) -> AccessPolicy:
    return AccessPolicy(
        allowed_harnesses=[],
        allowed_models=[],
        unknown_model_policy="deny",
        git_remote_policy="forbid",
        allowed_git_remotes=[],
        parse_error=error,
    )


def _validate_str_list(raw: object, field_name: str) -> tuple[list[str] | None, str | None]:
    if not isinstance(raw, list):
        return None, f"field '{field_name}' must be a list"
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            return None, f"field '{field_name}' must contain non-empty strings"
        out.append(item.strip())
    return out, None


def parse_access_policy(path: Path) -> AccessPolicy:
    """Parse and validate ``policies/access.md`` YAML frontmatter; fail closed on errors."""
    target = Path(path)
    if not target.is_file():
        return _fail_policy(f"missing access policy: {target}")
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _fail_policy(f"unreadable access policy: {exc}")

    meta, _ = parse_frontmatter(text)
    if not meta:
        return _fail_policy("missing or empty YAML frontmatter in access policy")

    harnesses, err = _validate_str_list(meta.get("allowed_harnesses"), "allowed_harnesses")
    if err or harnesses is None:
        return _fail_policy(err or "invalid allowed_harnesses")

    models, err = _validate_str_list(meta.get("allowed_models"), "allowed_models")
    if err or models is None:
        return _fail_policy(err or "invalid allowed_models")

    raw_ump = meta.get("unknown_model_policy")
    if not isinstance(raw_ump, str):
        return _fail_policy("field 'unknown_model_policy' must be 'warn' or 'deny'")
    ump = raw_ump.strip().lower()
    if ump not in VALID_UNKNOWN_MODEL_POLICIES:
        return _fail_policy(f"invalid unknown_model_policy: {raw_ump!r}")

    raw_grp = meta.get("git_remote_policy")
    if not isinstance(raw_grp, str):
        return _fail_policy("field 'git_remote_policy' must be 'forbid' or 'allowlist'")
    grp = raw_grp.strip().lower()
    if grp not in VALID_GIT_REMOTE_POLICIES:
        return _fail_policy(f"invalid git_remote_policy: {raw_grp!r}")

    raw_remotes = meta.get("allowed_git_remotes")
    if raw_remotes is None:
        if grp == "allowlist":
            return _fail_policy("field 'allowed_git_remotes' is required when git_remote_policy is 'allowlist'")
        remotes: list[str] = []
    else:
        remotes_val, err = _validate_str_list(raw_remotes, "allowed_git_remotes")
        if err or remotes_val is None:
            return _fail_policy(err or "invalid allowed_git_remotes")
        remotes = remotes_val

    # Optional field (backward compatible): absent -> empty list, which
    # fail-closed denies ANY presented endpoint (see evaluate_session_access).
    raw_endpoints = meta.get("allowed_endpoints")
    if raw_endpoints is None:
        endpoints: list[str] = []
    else:
        endpoints_val, err = _validate_str_list(raw_endpoints, "allowed_endpoints")
        if err or endpoints_val is None:
            return _fail_policy(f"invalid allowed_endpoints: {err}")
        endpoints = endpoints_val

    # Optional field (backward compatible, s4): absent -> "disabled", the
    # fail-closed default (push is OPTIONAL in initialized attic workspaces;
    # pre-s4 attics stay valid and keep push off).
    raw_push = meta.get("push_policy")
    if raw_push is None:
        push_policy = "disabled"
    else:
        if not isinstance(raw_push, str):
            return _fail_policy("field 'push_policy' must be 'disabled' or 'enabled'")
        pp = raw_push.strip().lower()
        if pp not in VALID_PUSH_POLICIES:
            return _fail_policy(f"invalid push_policy: {raw_push!r}")
        push_policy = pp

    return AccessPolicy(
        allowed_harnesses=harnesses,
        allowed_models=models,
        unknown_model_policy=ump,
        git_remote_policy=grp,
        allowed_git_remotes=remotes,
        allowed_endpoints=endpoints,
        push_policy=push_policy,
        parse_error=None,
    )


def _matches_any_glob(value: str, patterns: list[str]) -> bool:
    low = value.lower()
    return any(fnmatch.fnmatchcase(low, pat.lower()) for pat in patterns)


def evaluate_session_access(
    policy: AccessPolicy,
    *,
    harness: str | None,
    model: str | None,
    endpoint: str | None = None,
) -> dict[str, object]:
    """Evaluate harness, model, and (when presented) provider endpoint against ``policy``."""
    if policy.parse_error:
        return {
            "decision": "deny",
            "reason": f"access policy error: {policy.parse_error}",
            "harness": harness,
            "model": model,
        }

    h = harness.strip() if isinstance(harness, str) else ""
    if not h:
        if "*" not in policy.allowed_harnesses:
            return {
                "decision": "deny",
                "reason": "harness is unknown and '*' is not in allowed_harnesses",
                "harness": harness,
                "model": model,
            }
    elif not _matches_any_glob(h, policy.allowed_harnesses):
        return {
            "decision": "deny",
            "reason": f"harness '{h}' is not allowed by allowed_harnesses",
            "harness": harness,
            "model": model,
        }

    m = model.strip() if isinstance(model, str) else ""
    # v1.3 U2 F3 (packet h-fe9300062ed3, operator ruling «default-deny
    # binding», ratified by dispatcher h-847133a0c65f): the explicit
    # unknown_model_policy is evaluated BEFORE the bare-wildcard allow — `*`
    # is NO LONGER a policy bypass. Absent model -> ump verdict
    # unconditionally; present model -> the explicit (non-`*`) entries
    # decide; no explicit match + wildcard present -> ump verdict;
    # explicit-list mismatch without wildcard -> deny (the pre-existing
    # stricter leg, unchanged).
    ump_raw = (
        policy.unknown_model_policy.strip().lower()
        if isinstance(policy.unknown_model_policy, str)
        else "deny"
    )
    ump_decision = "warn" if ump_raw == "warn" else "deny"
    explicit_patterns = [p for p in policy.allowed_models if p != "*"]
    if not m:
        return {
            "decision": ump_decision,
            "reason": f"model is unknown; unknown_model_policy={ump_decision}",
            "harness": harness,
            "model": model,
        }
    if not _matches_any_glob(m, explicit_patterns):
        if "*" in policy.allowed_models:
            return {
                "decision": ump_decision,
                "reason": (
                    f"model '{m}' is not explicitly allowed; "
                    f"unknown_model_policy={ump_decision} (the bare wildcard is "
                    "not a policy bypass — v1.3 U2 F3)"
                ),
                "harness": harness,
                "model": model,
            }
        return {
            "decision": "deny",
            "reason": f"model '{m}' is not allowed by allowed_models",
            "harness": harness,
            "model": model,
        }

    # Endpoint allowlist (additive, backward compatible): when a provider
    # endpoint is presented it MUST match allowed_endpoints; policies without
    # the field carry an empty list and fail closed on any presented endpoint.
    # Absent/empty endpoint -> no check (callers that cannot see the provider
    # endpoint keep the pre-existing harness+model contract).
    ep = endpoint.strip() if isinstance(endpoint, str) else ""
    if ep:
        normalized = ep.lower().rstrip("/")
        if "://" not in normalized:
            normalized = "http://" + normalized
        # v1.4 A14 Phase-2 (H3, audit L81 «проверено»): userinfo bypass —
        # an authority carrying userinfo (loopback host and port BEFORE the
        # @, the external destination AFTER it) fnmatch-matched a loopback
        # glob on the RAW string (and malformed ports `:abc` / `:99999`
        # matched `:*`). Parse the
        # authority instead: userinfo is REJECTED outright; the canonical
        # (scheme, hostname, port) form carries the glob; unparseable
        # authorities fail closed. Path components do not participate —
        # the shipped policy format is authority-scoped (the endpoint
        # allowlist judges the DESTINATION, not the route).
        try:
            parts = urlsplit(normalized)
            host = parts.hostname
            port = parts.port  # ValueError on a malformed/out-of-range port
            userinfo = parts.username is not None or parts.password is not None
        except ValueError:
            parts = host = port = None
            userinfo = False
        canonical = ""
        if not userinfo and host:
            canonical = f"{parts.scheme}://{host}" + (
                f":{port}" if port is not None else ""
            )
        if not canonical or not _matches_any_glob(canonical, policy.allowed_endpoints):
            suffix = " (userinfo authority rejected — H3)" if userinfo else ""
            return {
                "decision": "deny",
                "reason": f"endpoint '{ep}' is not allowed by allowed_endpoints{suffix}",
                "harness": harness,
                "model": model,
            }

    return {
        "decision": "allow",
        "reason": "harness and model allowed",
        "harness": harness,
        "model": model,
    }


def _split_shell_segments(command: str, *, windows: bool = False) -> list[str]:
    """Split at unquoted segment delimiters.

    H4 class 4 (audit L86): ``windows=True`` applies PowerShell/cmd segment
    semantics — backslash is a literal (not an escape) and backticks are
    stripped (command-name splitting obfuscation) — so ``C:\\x\\; git push``
    and ``` `git` push ``` split where the POSIX view stays glued. Callers
    union both flavors: over-segmentation only adds checks (stricter
    direction). Unquoted ``(``/``)``/``{``/``}`` act as delimiters in both
    flavors (H4 class 3 grouping; ``$(...)`` fragments are checked directly).
    """
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command)

    while i < n:
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single and not windows:
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if windows and ch == "`" and not in_single:
            # H4 class 4: strip backticks. Stripping is coarser than PS
            # escape semantics but fail-safe — it cannot glue tokens into a
            # non-command shape.
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if command.startswith("&&", i) or command.startswith("||", i):
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf.clear()
                i += 2
                continue
            if ch in (";", "|", "&", "\n", "\r", "(", ")", "{", "}"):
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf.clear()
                i += 1
                continue
        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _extract_subshells(segment: str) -> list[str]:
    """Extract inner command strings from ``$(...)`` and backticks outside single quotes."""
    found: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single and segment.startswith("$(", i):
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if segment[j] == "(" and segment[j - 1] != "\\":
                    depth += 1
                elif segment[j] == ")" and segment[j - 1] != "\\":
                    depth -= 1
                j += 1
            if depth == 0:
                inner = segment[i + 2 : j - 1].strip()
                if inner:
                    found.append(inner)
                i = j
                continue
        if not in_single and ch == "`":
            j = i + 1
            while j < n and segment[j] != "`":
                if segment[j] == "\\":
                    j += 2
                else:
                    j += 1
            if j < n:
                inner = segment[i + 1 : j].strip()
                if inner:
                    found.append(inner)
                i = j + 1
                continue
        i += 1
    return found


_WIN_PATH_ARG_RE = re.compile(r"(?:^[A-Za-z]:\\|^\\|^\.{1,2}\\|\S\\\S)")
_WIN_PATH_VALUE_OPTS = frozenset(
    {
        "-C",
        "--chdir",
        "--git-dir",
        "--work-tree",
        "--exec-path",
        "--namespace",
        "--super-prefix",
        "--repo",
    }
)
_WIN_PATH_LONG_OPT_PREFIXES = tuple(
    opt + "=" for opt in _WIN_PATH_VALUE_OPTS if opt.startswith("--")
)


def _tokenize_posix(seg: str) -> list[str]:
    try:
        return shlex.split(seg, posix=True)
    except ValueError:
        return seg.split()


def _tokenize_windows(seg: str) -> list[str]:
    """Tokenize ``seg`` preserving Windows path backslashes while honoring quotes."""
    tokens: list[str] = []
    buf: list[str] = []
    in_token = False
    in_single = False
    in_double = False
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if in_single:
            if ch == "'":
                in_single = False
            else:
                buf.append(ch)
            i += 1
            continue
        if in_double:
            if ch == '"':
                in_double = False
                i += 1
            elif ch == "\\" and i + 1 < n and seg[i + 1] in ('"', "\\", "$", "`"):
                buf.append(seg[i + 1])
                i += 2
            else:
                buf.append(ch)
                i += 1
            continue
        if ch.isspace():
            if in_token:
                tokens.append("".join(buf))
                buf.clear()
                in_token = False
            i += 1
            continue
        in_token = True
        if ch == "'":
            in_single = True
            i += 1
        elif ch == '"':
            in_double = True
            i += 1
        elif ch == "\\" and i + 1 < n and seg[i + 1] in ('"', "'"):
            buf.append(seg[i + 1])
            i += 2
        else:
            buf.append(ch)
            i += 1
    if in_single or in_double:
        return seg.split()
    if in_token:
        tokens.append("".join(buf))
    return tokens


def _cmd_name(token: str) -> str:
    base = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


_SHELL_CONTROL_KEYWORDS = frozenset(
    {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "case", "esac"}
)


def _skip_control_keywords(tokens: list[str], i: int) -> int:
    """H4 class 3 (audit L85): skip leading shell control keywords so
    ``then git push`` / ``do printenv`` resolve to their real command."""
    while i < len(tokens) and _cmd_name(tokens[i]) in _SHELL_CONTROL_KEYWORDS:
        i += 1
    return i


_WRAPPER_EXECUTORS = frozenset({"exec", "sudo", "command", "builtin", "nohup", "time"})
_SUDO_VALUE_OPTS = frozenset({"-u", "-g", "-C", "-D", "-r", "-t"})
_ENV_SPLIT_OPTS = frozenset({"-S", "--split-string"})
_ENV_VALUE_OPTS = frozenset({"-u", "--unset", "-C", "--chdir"})
_INTERPRETER_NAMES = frozenset({"bash", "sh", "zsh", "dash", "ksh", "ash"})
_PWSH_NAMES = frozenset({"powershell", "pwsh"})


def _wrapper_inner_commands(seg: str, _depth: int = 0) -> list[str]:
    """Return command strings hidden behind wrapper/interpreter prefixes.

    H4 class 1 (audit L83): ``exec``/``sudo``/``command``/``builtin``/
    ``nohup``/``time`` pass their remaining arguments through as the real
    command (flag tokens including ``-p``/``--`` are skipped, sudo value
    flags ``-u``/``-g``/... consume their argument); ``env`` may carry the
    command after flags/assignments (``env -i printenv``) or as an ``-S``
    payload; ``bash -c``/``sh -lc``/``powershell -c``/``cmd /c`` carry it in
    the flag value. The first-token-only scanners used to see the wrapper
    name and bail; here the inner commands become ordinary segments and meet
    the full guard. Recursion is depth-capped so wrapper chains terminate.
    """
    if _depth >= 4:
        return []
    tokens = _tokenize_posix(seg)
    if not tokens:
        return []
    i = 0
    while i < len(tokens) and _ENV_ASSIGN_RE.match(tokens[i]):
        i += 1
    i = _skip_control_keywords(tokens, i)
    if i >= len(tokens):
        return []
    name = _cmd_name(tokens[i])
    inner: list[str] = []
    if name in _WRAPPER_EXECUTORS:
        i += 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if name == "sudo" and tokens[i] in _SUDO_VALUE_OPTS:
                i += 2
            else:
                i += 1
        rest = tokens[i:]
        if rest:
            inner.append(shlex.join(rest))
    elif name == "env":
        i += 1
        while i < len(tokens):
            tok = tokens[i]
            if tok in _ENV_SPLIT_OPTS and i + 1 < len(tokens):
                inner.append(tokens[i + 1])
                i += 2
                continue
            if tok in _ENV_VALUE_OPTS and i + 1 < len(tokens):
                i += 2
                continue
            if tok.startswith("-") or _ENV_ASSIGN_RE.match(tok):
                i += 1
                continue
            break
        rest = tokens[i:]
        if rest:
            inner.append(shlex.join(rest))
    elif name in _INTERPRETER_NAMES:
        i += 1
        while i < len(tokens) and tokens[i].startswith("-"):
            flag = tokens[i]
            i += 1
            if flag == "--":
                break
            if "c" in flag[1:]:
                if i < len(tokens):
                    inner.append(tokens[i])
                break
    elif name in _PWSH_NAMES:
        i += 1
        while i < len(tokens) and tokens[i].startswith("-"):
            flag = tokens[i].lower()
            i += 1
            if flag in ("-c", "-command"):
                if i < len(tokens):
                    inner.append(tokens[i])
                break
            # -File/-EncodedCommand payloads are not shell text — not
            # expandable here (residual, disclosed).
    elif name == "cmd":
        i += 1
        while i < len(tokens) and tokens[i].startswith("/"):
            flag = tokens[i].lower()
            i += 1
            if flag in ("/c", "/k"):
                if i < len(tokens):
                    inner.append(tokens[i])
                break
    else:
        return []
    result: list[str] = []
    for cmd in inner:
        result.append(cmd)
        result.extend(_wrapper_inner_commands(cmd, _depth + 1))
    return result


def _is_safe_presence_check(seg: str) -> bool:
    stripped = seg.strip()
    if "$(" in stripped or "`" in stripped:
        return False
    return any(pat.match(stripped) for pat in _SAFE_PRESENCE_PATTERNS)


def _check_token_dump(seg: str, tokens: list[str]) -> str | None:
    if _is_safe_presence_check(seg):
        return None

    for pat in _TOKEN_LEAK_PATTERNS:
        if pat.search(seg):
            return "reading or printing ANTIGRAVITY_CSRF_TOKEN is forbidden"

    # H4 class 6: environment-dump vectors beyond the CSRF-specific patterns.
    for pat, reason in _ENV_DUMP_PATTERNS:
        if pat.search(seg):
            return reason

    if not tokens:
        return None

    idx = 0
    while idx < len(tokens) and _ENV_ASSIGN_RE.match(tokens[idx]):
        idx += 1
    idx = _skip_control_keywords(tokens, idx)
    if idx >= len(tokens):
        return None

    cmd = _cmd_name(tokens[idx])
    rest = tokens[idx + 1 :]

    if cmd == "printenv":
        return "printenv is forbidden because it can expose environment tokens"

    if cmd == "env":
        # Allow `env VAR=val cmd ...`, deny `env` used alone to dump environment.
        j = 0
        while j < len(rest):
            tok = rest[j]
            if tok in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string"):
                j += 2
                continue
            if tok.startswith("-") or _ENV_ASSIGN_RE.match(tok):
                j += 1
                continue
            break
        if j >= len(rest):
            return "env dump command is forbidden"

    if cmd == "set":
        if not rest:
            return "bare 'set' environment dump is forbidden"
        for arg in rest:
            if arg.upper().startswith("ANTIGRAVITY_CSRF") or "ENV:ANTIGRAVITY_CSRF" in arg.upper():
                return "reading ANTIGRAVITY_CSRF via set is forbidden"

    if cmd in ("get-childitem", "gci", "dir", "ls"):
        if any(arg.lower().startswith("env:") for arg in rest):
            return "listing env: provider is forbidden"

    if cmd in ("get-item", "gi", "get-content", "gc", "cat"):
        # H4 class 6: generalized beyond the CSRF-specific check — any env:
        # provider read through these verbs dumps arbitrary variables (the
        # CSRF-specific surface stays covered by _TOKEN_LEAK_PATTERNS).
        if any(arg.lower().startswith("env:") for arg in rest):
            return "reading env: provider values is forbidden (H4)"

    return None


def _unwrap_git_tokens(tokens: list[str]) -> list[str] | None:
    """Return arguments after ``git`` if segment invokes git, else None."""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _ENV_ASSIGN_RE.match(tok):
            i += 1
            continue
        name = _cmd_name(tok)
        if name in _SHELL_CONTROL_KEYWORDS:
            i += 1
            continue
        if name in ("command", "builtin"):
            i += 1
            continue
        if name == "env":
            i += 1
            while i < len(tokens) and (tokens[i].startswith("-") or _ENV_ASSIGN_RE.match(tokens[i])):
                if tokens[i] in ("-u", "--unset", "-C", "--chdir"):
                    i += 2
                else:
                    i += 1
            continue
        if name == "git":
            return tokens[i + 1 :]
        return None
    return None


def _extract_git_subcommand(git_args: list[str]) -> tuple[str | None, list[str]]:
    i = 0
    n = len(git_args)
    while i < n:
        tok = git_args[i]
        if tok == "--":
            i += 1
            break
        if tok in _GIT_GLOBAL_VALUE_OPTS:
            i += 2
            continue
        if any(tok.startswith(opt + "=") for opt in _GIT_GLOBAL_VALUE_OPTS if opt.startswith("--")):
            i += 1
            continue
        if (tok.startswith("-C") or tok.startswith("-c")) and len(tok) > 2:
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok.lower(), git_args[i + 1 :]
    return None, []


def _looks_like_git_url(target: str) -> bool:
    if "://" in target:
        return True
    if "/" in target or "\\" in target or ":" in target or "@" in target:
        return True
    return target.startswith(".")


def _extract_git_push_target(subargs: list[str]) -> str | None:
    repo_arg: str | None = None
    i = 0
    while i < len(subargs):
        tok = subargs[i]
        if tok == "--":
            if i + 1 < len(subargs):
                repo_arg = subargs[i + 1]
            break
        if tok == "--repo" and i + 1 < len(subargs):
            repo_arg = subargs[i + 1]
            i += 2
            continue
        if tok.startswith("--repo="):
            repo_arg = tok.split("=", 1)[1]
            i += 1
            continue
        if tok in _GIT_PUSH_VALUE_OPTS:
            i += 2
            continue
        if any(tok.startswith(opt + "=") for opt in _GIT_PUSH_VALUE_OPTS if opt.startswith("--")):
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if repo_arg is None:
            repo_arg = tok
        break
    return repo_arg


def _extract_git_remote_action_and_url(subargs: list[str]) -> tuple[str | None, str]:
    i = 0
    while i < len(subargs) and subargs[i].startswith("-"):
        i += 1
    if i >= len(subargs):
        return None, ""
    action = subargs[i].lower()
    if action not in ("add", "set-url"):
        return None, ""
    rest = subargs[i + 1 :]
    pos: list[str] = []
    j = 0
    while j < len(rest):
        tok = rest[j]
        if tok == "--":
            pos.extend(rest[j + 1 :])
            break
        if tok in ("-t", "-m", "--mirror"):
            j += 2
            continue
        if tok.startswith("-"):
            j += 1
            continue
        pos.append(tok)
        j += 1
    url = pos[1] if len(pos) >= 2 else ""
    return action, url


def _check_git_config_injection(
    git_args: list[str], subcmd: str | None, subargs: list[str]
) -> str | None:
    """H4 classes 2+5 (audit L84, L87): config-injection denial reason or None.

    Covers attached ``-c key=val`` / ``-ckey=val`` forms, ``--config-env``
    (environment indirection), and ``git config`` writes in both assignment
    (``key=val``) and key+value pair shapes. Reads (``--get``/``--list``) and
    removals (``--unset``) are not writes and stay allowed.
    """
    for i, tok in enumerate(git_args):
        if tok == "--config-env" or tok.startswith("--config-env="):
            return "git --config-env configuration indirection is forbidden (H4)"
        payload: str | None = None
        if tok == "-c" and i + 1 < len(git_args):
            payload = git_args[i + 1]
        elif tok.startswith("-c") and len(tok) > 2 and tok[1] != "C" and "=" in tok:
            payload = tok[2:]
        if payload is None or "=" not in payload:
            continue
        key = payload.split("=", 1)[0]
        if _git_config_key_sensitive(key):
            return f"git -c {key} configuration injection is forbidden (H4)"
    if subcmd == "config":
        i = 0
        while i < len(subargs):
            tok = subargs[i]
            if tok == "--":
                break
            if tok.startswith("-"):
                i += 1
                continue
            if "=" in tok:
                key = tok.split("=", 1)[0]
                if _git_config_key_sensitive(key):
                    return f"git config write to '{key}' is forbidden (H4)"
                i += 1
                continue
            if i + 1 < len(subargs) and "." in tok and not subargs[i + 1].startswith("-"):
                if _git_config_key_sensitive(tok):
                    return f"git config write to '{tok}' is forbidden (H4)"
                i += 2
                continue
            i += 1
    return None


def _check_git_segment(policy: AccessPolicy, tokens: list[str]) -> tuple[bool, str | None]:
    """Return ``(unconditional_deny, reason)``.

    ``unconditional_deny`` is True for rules that apply even when ``policy.parse_error`` is set.
    """
    git_args = _unwrap_git_tokens(tokens)
    if git_args is None:
        return False, None

    subcmd, subargs = _extract_git_subcommand(git_args)

    # H4 classes 2+5: config injection and sensitive-key writes are
    # unconditional (dangerous under every policy) — checked before dispatch.
    cfg_denial = _check_git_config_injection(git_args, subcmd, subargs)
    if cfg_denial:
        return True, cfg_denial

    if subcmd is None:
        return False, None

    if subcmd == "commit":
        i = 0
        while i < len(subargs):
            tok = subargs[i]
            if tok == "--":
                break
            if tok in _GIT_COMMIT_VALUE_OPTS:
                i += 2
                continue
            if any(tok.startswith(opt + "=") for opt in _GIT_COMMIT_VALUE_OPTS if opt.startswith("--")):
                i += 1
                continue
            # H4 class 2 (audit L84): the `--no-ver` unique abbreviation —
            # prefix match covers every valid abbreviation of --no-verify
            # (fail-closed on the overshoot: git itself would reject).
            if tok.startswith("--no-ver") or (
                tok.startswith("-")
                and not tok.startswith("--")
                and not (len(tok) > 2 and tok[:2] in ("-m", "-F", "-C", "-c", "-t", "-u", "-S"))
                and "n" in tok[1:]
            ):
                return True, "git commit --no-verify / -n is forbidden"
            i += 1
        return False, None

    if subcmd == "push":
        if policy.parse_error:
            return False, None
        if policy.git_remote_policy == "forbid":
            return False, "git push is forbidden by git_remote_policy: forbid"
        if not policy.allowed_git_remotes:
            return False, "git push is denied because allowed_git_remotes is empty"

        repo_arg = _extract_git_push_target(subargs)
        if repo_arg and _looks_like_git_url(repo_arg):
            if not _matches_any_glob(repo_arg, policy.allowed_git_remotes):
                return False, f"git push target '{repo_arg}' is not in allowed_git_remotes"
        return False, None

    if subcmd == "remote":
        action, url = _extract_git_remote_action_and_url(subargs)
        if action is None:
            return False, None
        if policy.parse_error:
            return False, None
        if policy.git_remote_policy == "forbid":
            return False, f"git remote {action} is forbidden by git_remote_policy: forbid"

        if not url or not _matches_any_glob(url, policy.allowed_git_remotes):
            return False, f"git remote {action} URL '{url}' is not in allowed_git_remotes"
        return False, None

    return False, None


def _collect_all_segments(command: str) -> list[str]:
    # H4 class 4: union the POSIX and PowerShell/cmd segmentations — a
    # trailing backslash does not escape `;`/`&&` in PS, and
    # over-segmentation only adds checks (stricter direction).
    queue = _split_shell_segments(command)
    for seg in _split_shell_segments(command, windows=True):
        if seg not in queue:
            queue.append(seg)
    collected: list[str] = []
    seen: set[str] = set()
    while queue:
        seg = queue.pop(0)
        if seg in seen:
            continue
        seen.add(seg)
        collected.append(seg)
        if not _is_safe_presence_check(seg):
            for inner in _extract_subshells(seg):
                queue.extend(_split_shell_segments(inner))
                queue.extend(_split_shell_segments(inner, windows=True))
            # H4 class 1: wrapper/interpreter payloads hidden behind the
            # first token become ordinary segments (recursion depth is
            # capped inside the helper).
            for inner in _wrapper_inner_commands(seg):
                queue.extend(_split_shell_segments(inner))
                queue.extend(_split_shell_segments(inner, windows=True))
    return collected


def _effective_cmd_token(tokens: list[str]) -> str | None:
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _ENV_ASSIGN_RE.match(tok):
            i += 1
            continue
        name = _cmd_name(tok)
        if name in _SHELL_CONTROL_KEYWORDS:
            i += 1
            continue
        if name in ("command", "builtin"):
            i += 1
            continue
        if name == "env":
            i += 1
            while i < len(tokens) and (tokens[i].startswith("-") or _ENV_ASSIGN_RE.match(tokens[i])):
                if tokens[i] in ("-u", "--unset", "-C", "--chdir"):
                    i += 2
                else:
                    i += 1
            continue
        return tok
    return None


def _has_windows_path_option_or_target(tokens: list[str]) -> bool:
    for idx, tok in enumerate(tokens):
        if tok.endswith("\\"):
            if tok.startswith("-C") and len(tok) > 2:
                return True
            if tok.startswith(_WIN_PATH_LONG_OPT_PREFIXES):
                return True
        if tok in _WIN_PATH_VALUE_OPTS and idx + 1 < len(tokens) and tokens[idx + 1].endswith("\\"):
            return True

    git_args = _unwrap_git_tokens(tokens)
    if git_args is not None:
        subcmd, subargs = _extract_git_subcommand(git_args)
        if subcmd == "push":
            target = _extract_git_push_target(subargs)
            if target and target.endswith("\\"):
                return True
        elif subcmd == "remote":
            action, url = _extract_git_remote_action_and_url(subargs)
            if action and url.endswith("\\"):
                return True

    return False


def _candidate_tokenizations(seg: str) -> list[list[str]]:
    posix_tokens = _tokenize_posix(seg)
    token_sets = [posix_tokens]
    win_tokens = _tokenize_windows(seg)
    if win_tokens != posix_tokens:
        cmd_tok = _effective_cmd_token(win_tokens)
        if (
            (cmd_tok and "\\" in cmd_tok)
            or any(_WIN_PATH_ARG_RE.search(tok) for tok in win_tokens)
            or _has_windows_path_option_or_target(win_tokens)
        ):
            token_sets.append(win_tokens)
    return token_sets


def _posix_naive_fallback(seg: str) -> bool:
    """True when the POSIX tokenizer can only fall back to the naive split.

    A20 H4 prereq (ii): ``shlex`` raises on the segment (trailing/invalid
    backslash — ``No escaped character``) and the segment carries
    backslashes: the naive ``seg.split()`` fragments escape-adjacent values
    (``foo\\ bar`` → ``foo\\`` + ``bar``), so any target read from it is
    untrustworthy. The sibling artifact class (P09 proper, re-derived in
    A20): ``shlex`` SUCCEEDS but the escaped space swallows the
    subcommand token, hiding push from the posix view — that shape is
    caught by the value-adjacent-backslash rule below, not by this one.
    """
    if "\\" not in seg:
        return False
    try:
        shlex.split(seg, posix=True)
    except ValueError:
        return True
    return False


def _value_adjacent_backslash(subargs: list[str], target: str) -> bool:
    """True when the token immediately before the extracted target ends
    with a backslash — the P09 fragment signature (an escaped-space option
    value split mid-value, its trailing fragment read as the push target)."""
    try:
        idx = subargs.index(target)
    except ValueError:
        return False
    return idx > 0 and subargs[idx - 1].endswith("\\")


def _reconciled_push_denial(
    policy: AccessPolicy, seg: str, tokenizations: list[list[str]]
) -> str | None:
    """A20 H4 strict name-push denial — the cross-view reconciled reading.

    Design authority: T5 research packet ``h-31a849b6729e`` §2-§3, adopted
    by kickoff ``h-975d3a5aae8e`` (operator «делаем»). Under
    ``git_remote_policy: allowlist`` a NAME-like push target is no longer a
    silent no-op: a remote name is statically unresolvable to a URL, and
    the destination may be pre-configured OUTSIDE the session.

    Reconciliation semantics (prereq (i)):
      * any URL-like reading across the candidate tokenizations decides the
        URL class — checked against the allowlist (a fragment URL outside
        the list still denies; an internal URL keeps the L1048-class alive:
        the windows fragment never becomes the target while a posix URL
        reading lives);
      * else all-same clean NAME readings → the strict name check denies
        (the sanctioned contract-change class);
      * else (suspect fragment / conflicting readings) the target is
        INDETERMINATE → fail-closed denial with an honest reason
        (prereq (ii)).

    Suspect rules: a value-adjacent backslash token before the target, or
    a posix naive-fallback on a backslash-bearing segment. Reasons never
    echo the segment (the reason-residue discipline). Policy guards: the
    parse_error / forbid / empty-allowlist lanes deny first with their own
    honest reasons — this layer only adds the allowlist name class. A
    no-target push (bare ``git push``) is a strict no-op (P11/P12).
    """
    if policy.parse_error:
        return None
    if policy.git_remote_policy != "allowlist":
        return None
    if not policy.allowed_git_remotes:
        # The empty-allowlist lane denies with its own reason first.
        return None

    urls: list[str] = []
    names: list[tuple[str, bool]] = []
    for tokens in tokenizations:
        git_args = _unwrap_git_tokens(tokens)
        if git_args is None:
            continue
        subcmd, subargs = _extract_git_subcommand(git_args)
        if subcmd != "push":
            continue
        target = _extract_git_push_target(subargs)
        if target is None:
            continue  # no target: strict no-op for this reading (P11/P12).
        if _looks_like_git_url(target):
            urls.append(target)
        else:
            suspect = _posix_naive_fallback(seg) or _value_adjacent_backslash(
                subargs, target
            )
            names.append((target, suspect))

    if urls:
        for url in urls:
            if not _matches_any_glob(url, policy.allowed_git_remotes):
                return f"git push target '{url}' is not in allowed_git_remotes"
        return None

    if names:
        if any(suspect for _name, suspect in names):
            return (
                "git push target is INDETERMINATE (backslash-escape "
                "fragmentation suspect) — denied fail-closed under "
                "git_remote_policy: allowlist"
            )
        unique = {name for name, _suspect in names}
        if len(unique) > 1:
            return (
                "git push target is INDETERMINATE (conflicting name readings "
                "across views) — denied fail-closed under "
                "git_remote_policy: allowlist"
            )
        name = next(iter(unique))
        if not _matches_any_glob(name, policy.allowed_git_remotes):
            return (
                f"git push to remote name '{name}' is denied under "
                "git_remote_policy: allowlist — a remote name is statically "
                "unresolvable to a URL; push an allowlisted URL explicitly"
            )
        return None

    return None


def check_shell_command(policy: AccessPolicy, command: str) -> dict[str, object]:
    """Validate a shell command against security invariants and ``git_remote_policy``."""
    segments = _collect_all_segments(command)
    policy_reason: str | None = None

    for seg in segments:
        token_sets = _candidate_tokenizations(seg)
        # A20 H4 strict name-push denial (prereqs (i)+(ii), T5 packet
        # h-31a849b6729e / kickoff h-975d3a5aae8e): one reconciled
        # cross-view reading per segment, fed through the DEFERRED
        # conditional path so parse_error / unconditional / leak
        # precedence is preserved. The per-tokenization URL check in
        # _check_git_segment stays as defense in depth.
        push_denial = _reconciled_push_denial(policy, seg, token_sets)
        if push_denial and policy_reason is None:
            policy_reason = push_denial
        for tokens in token_sets:
            leak_err = _check_token_dump(seg, tokens)
            if leak_err:
                return {"decision": "deny", "reason": leak_err}
            uncond, git_err = _check_git_segment(policy, tokens)
            if git_err:
                if uncond:
                    return {"decision": "deny", "reason": git_err}
                if policy_reason is None:
                    policy_reason = git_err

    if policy.parse_error:
        return {
            "decision": "deny",
            "reason": f"access policy error: {policy.parse_error}",
        }

    if policy_reason:
        return {"decision": "deny", "reason": policy_reason}

    return {"decision": "allow", "reason": "shell command allowed"}


def push_gate_verdict(policy: AccessPolicy) -> dict[str, object]:
    """Push-gate primitive (v1.2 §D (s4), deliverable 5): the s6
    ``push-to-hive-attic`` skill orchestrates the pre-push gates around this
    engine-side verdict. Push is ALLOWED only when ``push_policy`` is
    explicitly enabled (operator instruction) AND ``git_remote_policy`` is
    not ``forbid`` — the remote guards layer on top, unchanged. Reasons are
    always enumerated (honest visibility, Step-17 logging posture)."""
    reasons: list[str] = []
    if policy.push_policy != "enabled":
        reasons.append(
            "push_policy: disabled — push is OPTIONAL; enabling requires an "
            "explicit operator instruction (manual edit of policies/access.md)"
        )
    if policy.git_remote_policy == "forbid":
        reasons.append(
            "git_remote_policy: forbid — no git remotes are permitted in this attic"
        )
    decision = "allow" if not reasons else "deny"
    if reasons:
        reason = "; ".join(reasons)
    else:
        reason = (
            f"push_policy: enabled; git_remote_policy: {policy.git_remote_policy} "
            f"({len(policy.allowed_git_remotes)} allowed remotes — an empty "
            "allowlist still admits no remote until an operator adds approved URLs)"
        )
    return {
        "decision": decision,
        "reason": reason,
        "push_policy": policy.push_policy,
        "git_remote_policy": policy.git_remote_policy,
        "allowed_git_remotes": list(policy.allowed_git_remotes),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_access",
        description="Access allowlist and shell command guard CLI for meta-pc-corp.",
    )
    parser.add_argument("--policy", default=None, help="Path to policies/access.md")
    parser.add_argument("--root", default=None, help="Attic workspace root directory")
    parser.add_argument("--harness", default=None, help="Active harness identifier")
    parser.add_argument("--model", default=None, help="Active model identifier")
    parser.add_argument(
        "--endpoint",
        default=None,
        help="Provider endpoint URL to check against allowed_endpoints",
    )
    parser.add_argument("--shell", default=None, help="Shell command string to inspect")
    parser.add_argument(
        "--push-gate",
        action="store_true",
        help="Push-gate primitive (v1.2 §D s4): verdict for the push skill — "
        "allowed only when push_policy is enabled AND git_remote_policy is not forbid",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.root:
        root = Path(args.root).resolve()
    else:
        root = find_attic_root() or Path.cwd().resolve()

    if args.policy:
        pp = Path(args.policy)
        if not pp.is_absolute():
            candidate = root / pp
            pp = candidate if candidate.exists() else pp
    else:
        pp = root / "policies" / "access.md"

    policy = parse_access_policy(pp)
    if policy.parse_error:
        payload: dict[str, Any] = {
            "decision": "deny",
            "reason": policy.parse_error,
            "parse_error": policy.parse_error,
            "rc": 2,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"[ACCESS-ERROR] {policy.parse_error}\n")
        return 2

    if args.push_gate:
        result = push_gate_verdict(policy)
    elif args.shell is not None:
        result = check_shell_command(policy, args.shell)
    else:
        result = evaluate_session_access(
            policy, harness=args.harness, model=args.model, endpoint=args.endpoint
        )

    decision = str(result["decision"])
    rc = 1 if decision == "deny" else 0
    out_payload = dict(result)
    out_payload["rc"] = rc

    if args.json:
        print(json.dumps(out_payload, indent=2, ensure_ascii=False))
    else:
        print(f"[ACCESS:{decision.upper()}] {result['reason']}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
