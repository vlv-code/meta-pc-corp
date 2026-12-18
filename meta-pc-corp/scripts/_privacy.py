"""Dual-profile (corp-attic / portable-export) privacy detection and redaction."""
from __future__ import annotations

import dataclasses
import hashlib
import re

PROFILES = ("corp-attic", "portable-export")
SECRET_CATEGORIES = frozenset({"PRIVATE_KEY", "CREDENTIAL"})

EMAIL_ALLOWLIST_DOMAINS = ("example.com", "example.org", "example.net")
RFC2606_RESERVED_TLDS = frozenset({"invalid", "test", "example"})

_PROFILE_POLICY: dict[str, dict[str, tuple[str, str] | None]] = {
    "corp-attic": {
        "PRIVATE_KEY": ("BLOCK", "REFUSE-WRITE"),
        "CREDENTIAL": ("BLOCK", "REFUSE-WRITE"),
        "INTERNAL_IP": None,
        "INTERNAL_DNS": None,
        "HOSTNAME": None,
        "UNC_PATH": None,
        "LOCAL_USER_PATH": None,
        "LOCAL_TEMP_PATH": None,
        "DOMAIN_ACCOUNT": ("REVIEW", "REVIEW-HUMAN"),
        "EMAIL": ("REVIEW", "REVIEW-HUMAN"),
        "SESSION_ID": ("REVIEW", "REVIEW-HUMAN"),
    },
    "portable-export": {
        "PRIVATE_KEY": ("BLOCK", "REFUSE-WRITE"),
        "CREDENTIAL": ("BLOCK", "REFUSE-WRITE"),
        "INTERNAL_IP": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "INTERNAL_DNS": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "HOSTNAME": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "UNC_PATH": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "DOMAIN_ACCOUNT": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "LOCAL_USER_PATH": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "LOCAL_TEMP_PATH": ("BLOCK", "REDACT-TO-PLACEHOLDER"),
        "EMAIL": ("REVIEW", "REDACT-TO-PLACEHOLDER"),
        "SESSION_ID": ("REVIEW", "REDACT-TO-PLACEHOLDER"),
    },
}

_ALIAS_BY_CATEGORY = {
    "DOMAIN_ACCOUNT": "USER",
    "SESSION_ID": "SESSION",
    "INTERNAL_IP": "SERVER",
    "INTERNAL_DNS": "SERVER",
    "HOSTNAME": "SERVER",
    "EMAIL": "EMAIL",
}


@dataclasses.dataclass(frozen=True)
class Finding:
    """One privacy finding without raw matched values."""

    category: str
    severity: str
    line: int
    column: int
    digest8: str
    action: str


class PrivacyRefusal(ValueError):
    """Raised when BLOCK-severity secrets are present; never echoes raw secrets."""

    def __init__(self, message: str, findings: list[Finding] | None = None) -> None:
        super().__init__(message)
        self.findings: list[Finding] = list(findings or [])


_PATTERNS: list[tuple[str, re.Pattern[str], str | None]] = [
    (
        "PRIVATE_KEY",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?"
            r"-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "<PRIVATE_KEY>",
    ),
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
        "<PRIVATE_KEY>",
    ),
    (
        "CREDENTIAL",
        re.compile(r"(?<=://)[^\s/:@]+:[^\s/@]+(?=@)"),
        "<CREDENTIAL>",
    ),
    (
        "CREDENTIAL",
        re.compile(
            r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
            r"|glpat-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{20,}"
            r"|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
        ),
        "<CREDENTIAL>",
    ),
    (
        "CREDENTIAL",
        re.compile(r"\b(?:Bearer|Basic)[ \t]+[A-Za-z0-9._\-+/=]{16,}\b", re.IGNORECASE),
        "<CREDENTIAL>",
    ),
    (
        "CREDENTIAL",
        re.compile(
            r"(?<![A-Za-z0-9])(?:password|passwd|pwd|token|api[_-]?token"
            r"|auth[_-]?token|access[_-]?token|refresh[_-]?token|secret"
            r"|secret[_-]?key|api[_-]?key|access[_-]?key|private[_-]?key"
            r"|client[_-]?secret|credentials?)[ \t]*[=:][ \t]*"
            r"(['\"]?)([A-Za-z0-9_\-./+=]{6,})\1?(?![(\[])(?![A-Za-z0-9_\-./+=])",
            re.IGNORECASE,
        ),
        "<CREDENTIAL>",
    ),
    (
        "LOCAL_TEMP_PATH",
        re.compile(
            r"(?:[A-Za-z]:)?[/\\]Users[/\\][^\s/\\,;:\)\]\x22\x27]+"
            r"(?:[ ][A-Z][A-Za-z0-9._-]*){0,2}"
            r"[/\\]AppData[/\\]Local[/\\]Temp(?![A-Za-z0-9])(?:[/\\][^\s,;:)\]\"']+)*"
        ),
        "<LOCAL_TEMP>",
    ),
    (
        "LOCAL_TEMP_PATH",
        re.compile(r"(?<![\w])/tmp/tmp[A-Za-z0-9._-]{6,}(?:[/\\][^\s,;:)\]\"']+)*"),
        "<LOCAL_TEMP>",
    ),
    (
        "LOCAL_USER_PATH",
        re.compile(
            r"(?:[A-Za-z]:)?[/\\]Users[/\\][A-Za-z0-9._-]+"
            r"(?:[ ][A-Z][A-Za-z0-9._-]*){1,2}(?=[/\\])"
        ),
        "<LOCAL_USER_HOME>",
    ),
    (
        "LOCAL_USER_PATH",
        re.compile(r"(?:[A-Za-z]:)?[/\\]Users[/\\][^\s/\\,;:\)\]\x22\x27]+"),
        "<LOCAL_USER_HOME>",
    ),
    (
        "LOCAL_USER_PATH",
        re.compile(r"(?<![\w])/home/[A-Za-z0-9._-]+"),
        "<LOCAL_USER_HOME>",
    ),
    (
        "UNC_PATH",
        re.compile(r"(?<![\w:/\\])\\\\[\w.$-]+(?:\\[\w.$-]+)+"),
        "<UNC_SHARE>",
    ),
    (
        "DOMAIN_ACCOUNT",
        re.compile(
            r"(?<![/\\\w])[A-Z][A-Z0-9-]{1,14}"
            r"\\(?![nrtux'\"0_])"
            r"[A-Za-z0-9._-]{2,}"
        ),
        None,
    ),
    (
        "SESSION_ID",
        re.compile(r"\bsess_[A-Za-z0-9_-]{6,}\b"),
        None,
    ),
    (
        "INTERNAL_IP",
        re.compile(
            r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
            r"|192\.168\.\d{1,3}\.\d{1,3})\b"
        ),
        None,
    ),
    (
        "EMAIL",
        re.compile(
            r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            r"\.[A-Za-z]{2,}\b"
        ),
        None,
    ),
    (
        "INTERNAL_DNS",
        re.compile(
            r"\b(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
            r"(?:local|corp|lan|internal|intranet|ad)\b(?!\.?[A-Za-z0-9-])"
        ),
        None,
    ),
    (
        "HOSTNAME",
        re.compile(r"\b(?:DESKTOP|LAPTOP)-[A-Za-z0-9]{3,15}\b"),
        None,
    ),
]

_APPDATA_RE = re.compile(r"AppData[/\\](?:Local|Roaming)|AppData", re.IGNORECASE)

# (start, end, priority, category, placeholder, raw)
_Candidate = tuple[int, int, int, str, str | None, str]


def _validate_profile(profile: str) -> dict[str, tuple[str, str] | None]:
    if profile not in _PROFILE_POLICY:
        raise ValueError(f"unknown privacy profile: {profile!r}")
    return _PROFILE_POLICY[profile]


def _map_appdata(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        return "%APPDATA%" if "roaming" in match.group(0).lower() else "%LOCALAPPDATA%"

    return _APPDATA_RE.sub(_replace, text)


def _email_allowlisted(raw: str) -> bool:
    domain = raw.split("@", 1)[1].lower().rstrip(".")
    if domain.rsplit(".", 1)[-1] in RFC2606_RESERVED_TLDS:
        return True
    return any(
        domain == allow or domain.endswith("." + allow)
        for allow in EMAIL_ALLOWLIST_DOMAINS
    )


def _valid_ipv4(raw: str) -> bool:
    parts = raw.split(".")
    return len(parts) == 4 and all(0 <= int(p) <= 255 for p in parts)


def _raw_candidates(text: str) -> list[_Candidate]:
    out: list[_Candidate] = []
    for priority, (category, pattern, placeholder) in enumerate(_PATTERNS):
        for match in pattern.finditer(text):
            raw = match.group(0)
            if not raw:
                continue
            if category == "INTERNAL_IP" and not _valid_ipv4(raw):
                continue
            if category == "EMAIL" and _email_allowlisted(raw):
                continue
            if category == "CREDENTIAL" and match.re.groups >= 2:
                quote, value = match.group(1), match.group(2)
                dunder = value.startswith("__") or value.endswith("__")
                secret_like = bool(quote) or bool(re.search(r"[0-9+/=@#%!?*$]", value))
                if dunder or not secret_like:
                    continue
            out.append((match.start(), match.end(), priority, category, placeholder, raw))
    return out


def _resolve(candidates: list[_Candidate]) -> list[_Candidate]:
    chosen: list[_Candidate] = []
    ordered = sorted(candidates, key=lambda c: (c[2], -(c[1] - c[0]), c[0]))
    for cand in ordered:
        start, end = cand[0], cand[1]
        if all(end <= c[0] or start >= c[1] for c in chosen):
            chosen.append(cand)
    chosen.sort(key=lambda c: (c[0], c[1]))
    return chosen


def _bare_server_matches(text: str, chosen: list[_Candidate]) -> list[_Candidate]:
    extra: list[_Candidate] = []
    names: list[str] = []
    for cand in chosen:
        if cand[3] != "UNC_PATH":
            continue
        server = cand[5][2:].split("\\", 1)[0]
        if len(server) >= 3 and server not in names:
            names.append(server)
    for name in names:
        for match in re.finditer(r"\b" + re.escape(name) + r"\b", text, re.IGNORECASE):
            start, end = match.start(), match.end()
            if any(not (end <= c[0] or start >= c[1]) for c in chosen):
                continue
            if any(not (end <= e[0] or start >= e[1]) for e in extra):
                continue
            extra.append((start, end, len(_PATTERNS), "HOSTNAME", None, match.group(0)))
    return extra


def _all_matches(text: str) -> list[_Candidate]:
    chosen = _resolve(_raw_candidates(text))
    chosen = chosen + _bare_server_matches(text, chosen)
    chosen.sort(key=lambda c: (c[0], c[1]))
    return chosen


def _digest8(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def _line_column(text: str, start: int) -> tuple[int, int]:
    line = text.count("\n", 0, start) + 1
    column = start - text.rfind("\n", 0, start)
    return line, column


def _build_finding(
    text: str, cand: _Candidate, policy: dict[str, tuple[str, str] | None]
) -> Finding | None:
    rule = policy.get(cand[3])
    if rule is None:
        return None
    severity, action = rule
    line, column = _line_column(text, cand[0])
    return Finding(
        category=cand[3],
        severity=severity,
        line=line,
        column=column,
        digest8=_digest8(cand[5]),
        action=action,
    )


def _alias(kind: str, raw: str, tables: dict[str, dict[str, str]]) -> str:
    table = tables[kind]
    key = raw.lower()
    if key not in table:
        table[key] = f"<{kind}_{len(table) + 1:02d}>"
    return table[key]


def _refusal_message(findings: list[Finding]) -> str:
    summary = ", ".join(
        f"{f.category} (line {f.line}, digest8={f.digest8})" for f in findings
    )
    return (
        "[PRIVACY-REFUSAL] SECRET finding(s) present; write refused without echoing "
        f"raw values: {summary}"
    )


def classify(text: str, *, profile: str = "corp-attic") -> list[Finding]:
    """Return privacy findings in ``text`` for ``profile`` without raw matched values."""
    policy = _validate_profile(profile)
    findings: list[Finding] = []
    for cand in _all_matches(text):
        finding = _build_finding(text, cand, policy)
        if finding is not None:
            findings.append(finding)
    return findings


def redact(text: str, *, profile: str = "portable-export") -> tuple[str, list[Finding]]:
    """Redact non-secret identifiers deterministically; refuse secrets with PrivacyRefusal."""
    policy = _validate_profile(profile)
    matches = _all_matches(text)

    secret_findings: list[Finding] = []
    findings: list[Finding] = []
    for cand in matches:
        finding = _build_finding(text, cand, policy)
        if finding is not None:
            findings.append(finding)
            if finding.category in SECRET_CATEGORIES:
                secret_findings.append(finding)

    if secret_findings:
        raise PrivacyRefusal(_refusal_message(secret_findings), secret_findings)

    tables: dict[str, dict[str, str]] = {
        "USER": {},
        "SERVER": {},
        "SESSION": {},
        "EMAIL": {},
    }
    pieces: list[str] = []
    cursor = 0
    for start, end, _, category, placeholder, raw in matches:
        if placeholder is None:
            replacement = _alias(_ALIAS_BY_CATEGORY[category], raw, tables)
        else:
            replacement = placeholder
            if category == "UNC_PATH":
                server = raw[2:].split("\\", 1)[0]
                if len(server) >= 3:
                    _alias("SERVER", server, tables)
        pieces.append(text[cursor:start])
        pieces.append(replacement)
        cursor = end
    pieces.append(text[cursor:])
    return _map_appdata("".join(pieces)), findings


def sanitize_or_refuse(
    text: str, *, profile: str = "corp-attic"
) -> tuple[str, list[Finding]]:
    """Refuse on any secret finding; return original text in corp-attic or redact in portable-export."""
    policy = _validate_profile(profile)
    if profile == "portable-export":
        return redact(text, profile="portable-export")

    findings = classify(text, profile=profile)
    secret_findings = [f for f in findings if f.category in SECRET_CATEGORIES]
    if secret_findings:
        raise PrivacyRefusal(_refusal_message(secret_findings), secret_findings)
    _ = policy
    return text, findings


__all__ = [
    "EMAIL_ALLOWLIST_DOMAINS",
    "Finding",
    "PROFILES",
    "PrivacyRefusal",
    "RFC2606_RESERVED_TLDS",
    "SECRET_CATEGORIES",
    "classify",
    "redact",
    "sanitize_or_refuse",
]
