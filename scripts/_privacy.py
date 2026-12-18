"""scripts/_privacy.py — data hygiene and privacy primitives (Assignment 13).

Plan: docs/superpowers/plans/2026-12-17-data-hygiene-privacy.md — section 3
(the locked design decisions) and section 4 Lane P1 (the locked API).
Zero-dependency: Python 3.10+ stdlib only (re, hashlib, dataclasses).

Two action spaces, never conflated (section 3):

- WRITER policy — ``sanitize_or_refuse(text, *, context)``: BLOCK-severity
  secrets (``PRIVATE_KEY``, ``CREDENTIAL``) refuse the write with a
  ``PrivacyRefusal`` whose message echoes no value; identifier and path
  categories redact to portable placeholders and the write proceeds.
  (Wiring into record_obs / record_step / triage_incident / update reports
  is wave 2 — a separate packet.)
- CHECKER verdicts (``scripts/check_privacy.py``): BLOCK / REVIEW / INFO on
  content; BLOCK = do not commit. ``EMAIL`` and ``SESSION_ID`` are the REVIEW
  categories (SESSION_ID per plan amendment 1, packet h-7fe9f41e1ab0: the
  manage reports and the launch verdicts exist to record session ids).

A ``Finding`` never carries the raw matched value: category, severity,
line, column and ``digest8`` — the first 8 hex of the sha256 of the match,
enough to correlate and verify without echoing.

Placeholders (section 3): ``<LOCAL_USER_HOME>``, ``<LOCAL_TEMP>``,
``<UNC_SHARE>``, ``<PRIVATE_KEY>``, ``<CREDENTIAL>`` and the numbered
aliases ``<USER_NN>`` / ``<SERVER_NN>`` / ``<SESSION_NN>`` / ``<EMAIL_NN>``
— stable within one ``redact()`` call: the first occurrence of an entity
gets the number, every repeat reuses it. ``AppData``-style segments map to
portable forms (``AppData/Local`` -> ``%LOCALAPPDATA%``, ``AppData/Roaming``
-> ``%APPDATA%``, bare ``AppData`` -> ``%LOCALAPPDATA%``). Technical content
(cause, diagnostic steps, solution, verification, sha256, sizes) is always
preserved — the redactor touches identifiers only.

Allowlist (never a finding): ``example.com`` / ``example.org`` /
``example.net`` domains and their subdomains, and — per plan amendment 2
(packet h-7fe9f41e1ab0) — the RFC 2606 reserved TLDs (``.invalid``,
``.test``, ``.example``) as a domain's LAST label; RFC5737 documentation IPs
(192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24 — not matched at all, only
RFC1918 ranges are classified); ``localhost`` / ``127.0.0.1`` (not an IP
match); already-redacted placeholders (no pattern below matches them). A
real-TLD address (``invalid.com`` is a real domain) still reports.

CREDENTIAL value filter (documented limitation): a key/value value must be
quoted or carry a digit or one of ``+/=@#%!?*$`` — a bare identifier value
(``token = _failure_window_token(...)``) is code, not a secret; an unquoted
all-letter value is therefore not flagged (the code-assignment FP class of
the repository-wide audit outweighs it).

Overlap resolution: candidates are accepted in category priority order —
secrets first, so a secret is never subsumed by a longer lower-priority
match — longest-first within a category. A bare repeat of a UNC server
name (3+ chars) is reported as ``HOSTNAME`` against the same ``<SERVER_NN>``
alias, so cross-references survive redaction.
"""
from __future__ import annotations

import dataclasses
import hashlib
import re
from typing import Dict, List, Optional, Tuple

CATEGORY_SEVERITY: Dict[str, str] = {
    "PRIVATE_KEY": "BLOCK",
    "CREDENTIAL": "BLOCK",
    "LOCAL_USER_PATH": "BLOCK",
    "LOCAL_TEMP_PATH": "BLOCK",
    "UNC_PATH": "BLOCK",
    # Plan amendment 1 (packet h-7fe9f41e1ab0): SESSION_ID is REVIEW — the
    # manage reports and the launch verdicts exist to record session ids;
    # BLOCK would make compliant artifacts non-compliant, and synthetic
    # fixtures would block forever. (The auditor's table says REVIEW; the
    # plan's BLOCK grouping was the over-tightening, and the plan changed.)
    "SESSION_ID": "REVIEW",
    "INTERNAL_IP": "BLOCK",
    "INTERNAL_DNS": "BLOCK",
    "DOMAIN_ACCOUNT": "BLOCK",
    "HOSTNAME": "BLOCK",
    "EMAIL": "REVIEW",
}

SECRET_CATEGORIES = frozenset({"PRIVATE_KEY", "CREDENTIAL"})

EMAIL_ALLOWLIST_DOMAINS = ("example.com", "example.org", "example.net")

# The alias kind each numbered-placeholder category draws from.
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
    """One privacy finding: category, severity, line, column, digest8.

    Never the raw matched value (the contract of plan section 3): the
    digest is the first 8 hex characters of the sha256 of the match.
    """

    category: str
    severity: str
    line: int
    column: int
    digest8: str


class PrivacyRefusal(Exception):
    """BLOCK-severity secrets refuse the write (the WRITER policy)."""


# (category, compiled pattern, fixed placeholder or None when the category
# aliases). The list order IS the overlap-resolution priority: secrets
# first, then the specific path forms, then the identifier categories.
_PATTERNS: List[Tuple[str, "re.Pattern[str]", Optional[str]]] = [
    ("PRIVATE_KEY", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?"
        r"-----END [A-Z0-9 ]*PRIVATE KEY-----",
        re.DOTALL), "<PRIVATE_KEY>"),
    ("PRIVATE_KEY", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"), "<PRIVATE_KEY>"),
    ("CREDENTIAL", re.compile(r"(?<=://)[^\s/:@]+:[^\s@]+(?=@)"), "<CREDENTIAL>"),
    # key=value credentials: the separator never crosses a newline (the
    # audit's cross-line FP: "if not secret:" plus the next line's word);
    # the (quote, value) groups feed the value filter in _raw_candidates.
    # The two trailing lookaheads reject a value continued by "(" or "[" —
    # a code call expression ("token = hashlib.sha256(...") is not a secret
    # — and require the value to be the MAXIMAL run of its character class:
    # without the second lookahead the greedy value backtracks to a shorter
    # slice ("hashlib.sha2") whose one-char tail passes the first lookahead.
    ("CREDENTIAL", re.compile(
        r"(?<![A-Za-z0-9])(?:password|passwd|pwd|token|secret|secret[_-]?key"
        r"|api[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret"
        r"|credentials?)[ \t]*[=:][ \t]*(['\"]?)([A-Za-z0-9_\-./+=]{6,})\1?"
        r"(?![\(\[])(?![A-Za-z0-9_\-./+=])",
        re.IGNORECASE), "<CREDENTIAL>"),
    ("LOCAL_TEMP_PATH", re.compile(
        r"(?:[A-Za-z]:)?[/\\]Users[/\\][^\s/\\]+(?:[ ][^\s/\\]+)*"
        r"[/\\]AppData[/\\]Local[/\\]Temp(?![A-Za-z0-9])(?:[/\\][^\s,;:)\]]+)*"),
        "<LOCAL_TEMP>"),
    # The mktemp shape (a random ephemeral directory) is the leak class;
    # deterministic CI names (/tmp/trusted_gate) are portable content.
    ("LOCAL_TEMP_PATH", re.compile(
        r"(?<![\w])/tmp/tmp[A-Za-z0-9]{6,}(?:[/\\][^\s,;:)\]]+)*"), "<LOCAL_TEMP>"),
    ("LOCAL_USER_PATH", re.compile(
        r"(?:[A-Za-z]:)?[/\\]Users[/\\][^\s/\\]+(?:[ ][^\s/\\]+)+(?=[/\\])"),
        "<LOCAL_USER_HOME>"),
    ("LOCAL_USER_PATH", re.compile(
        r"(?:[A-Za-z]:)?[/\\]Users[/\\][^\s/\\]+"), "<LOCAL_USER_HOME>"),
    # UNC: server + at least one share segment; the segments are share-name
    # form (word characters, dots, $, hyphens) and a word/colon/slash/
    # backslash before the pair blocks the start — so JS "\\", regex [\\-],
    # regex lookbehind pipes ((?<!\\)\|), the Windows extended-length
    # prefixes ("\\\\?\", "\\\\?\\UNC\") and code punctuation runs
    # ("\\n')\\n" from the audit) can never form a share. A UNC whose
    # segments carry other characters is a documented miss.
    ("UNC_PATH", re.compile(
        r"(?<![\w:/\\])\\\\[\w.$-]+(?:\\[\w.$-]+)+"), "<UNC_SHARE>"),
    # DOMAIN\user: a C-escape letter right after the backslash (\n \r \t \x
    # \u \' \" \0) is an escape, not an account — the ~600-hit storm over
    # the test corpus came from write_text("...\n") alone; "_" covers the
    # markdown escape (delegation\_level). \b \f \v stay OUT of the
    # exclusion: a DOMAIN-account-shaped identifier (uppercase domain,
    # backslash, two-plus-character user part) is likelier than those
    # escapes — the illustrative literal was made portable per packet
    # h-f33867db1673 (WS1a); the shape carries the meaning.
    # after a word character (a regex \b sits after punctuation). The user
    # part is two or more characters: the one-letter "user" of a regex
    # escape residue (\s+ \d \b os\.) then never matches. The domain part
    # is uppercase — the canonical DOMAIN\user form; a lowercase word\word
    # is a relative path fragment (cache\meta-project, resources\glm),
    # the audit's FP class — not an account. A lowercase-domain account
    # (workgroup\steve) is a documented miss.
    ("DOMAIN_ACCOUNT", re.compile(
        r"(?<![/\\\w])[A-Z][A-Z0-9-]{1,14}"
        r"\\(?![nrtux'\"0_])[A-Za-z0-9._-]{2,}"), None),
    ("SESSION_ID", re.compile(r"\bsess_[A-Za-z0-9]{6,}\b"), None),
    ("INTERNAL_IP", re.compile(
        r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
        r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
        r"|192\.168\.\d{1,3}\.\d{1,3})\b"), None),
    # Lowercase-only by design: hostnames are written lowercase in prose
    # and config; the case-insensitive form matched Python attribute access
    # (self.LOCAL) — the audit's FP class. An uppercase DNS spelling
    # (PRINTER.LOCAL) is a documented miss.
    ("INTERNAL_DNS", re.compile(
        r"\b(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
        r"(?:local|lan|internal|corp)\b(?!\.?[A-Za-z0-9-])"), None),
    ("HOSTNAME", re.compile(r"\b(?:DESKTOP|LAPTOP)-[A-Za-z0-9]{3,15}\b"), None),
    ("EMAIL", re.compile(
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
        r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
        r"\.[A-Za-z]{2,}\b"), None),
]

# The portable-form mapping of the AppData-style segments (plan section 3).
# ONE combined pattern: sequential substitutions re-matched their own output
# (the bare AppData rule fired inside the "%LOCALAPPDATA%" it had just
# produced); a single pass cannot.
_APPDATA_RE = re.compile(r"AppData[/\\](?:Local|Roaming)|AppData", re.IGNORECASE)


def _map_appdata(text: str) -> str:
    def _replace(m: "re.Match[str]") -> str:
        return "%APPDATA%" if "roaming" in m.group(0).lower() else "%LOCALAPPDATA%"
    return _APPDATA_RE.sub(_replace, text)


# RFC 2606 reserved TLDs (plan amendment 2, packet h-7fe9f41e1ab0): a
# domain whose LAST label is one of these is documentation-grade fixture
# identity, beside the example.com/org/net allowlist.
RFC2606_RESERVED_TLDS = frozenset({"invalid", "test", "example"})


def _email_allowlisted(raw: str) -> bool:
    domain = raw.split("@", 1)[1].lower().rstrip(".")
    if domain.rsplit(".", 1)[-1] in RFC2606_RESERVED_TLDS:
        return True
    return any(
        domain == allow or domain.endswith("." + allow)
        for allow in EMAIL_ALLOWLIST_DOMAINS
    )


# A candidate: (start, end, priority, category, placeholder, raw).
_Candidate = Tuple[int, int, int, str, Optional[str], str]


def _raw_candidates(text: str) -> List[_Candidate]:
    out: List[_Candidate] = []
    for priority, (category, pattern, placeholder) in enumerate(_PATTERNS):
        for m in pattern.finditer(text):
            raw = m.group(0)
            if not raw:
                continue
            if category == "EMAIL" and _email_allowlisted(raw):
                continue  # example.com/org/net (and subdomains) are safe
            if category == "CREDENTIAL" and m.re.groups >= 2:
                # The key=value form carries the (quote, value) groups; the
                # URL credential form carries none. A value must be quoted
                # or carry a digit / one of +/=@#%!?*$ — a bare identifier
                # value is code, not a secret (the documented limitation);
                # a dunder-wrapped value is a placeholder constant
                # ("__ZERO_DEPTH_DIR__"), not a secret.
                quote, value = m.group(1), m.group(2)
                dunder = value.startswith("__") or value.endswith("__")
                secret_like = bool(quote) or re.search(
                    r"[0-9+/=@#%!?*$]", value
                )
                if dunder or not secret_like:
                    continue
            out.append((m.start(), m.end(), priority, category, placeholder, raw))
    return out


def _resolve(candidates: List[_Candidate]) -> List[_Candidate]:
    """The non-overlapping winners: priority order, longest-first within a
    priority, earliest-first on ties. Returned in document order."""
    chosen: List[_Candidate] = []
    ordered = sorted(candidates, key=lambda c: (c[2], -(c[1] - c[0]), c[0]))
    for cand in ordered:
        start, end = cand[0], cand[1]
        if all(end <= c[0] or start >= c[1] for c in chosen):
            chosen.append(cand)
    chosen.sort(key=lambda c: (c[0], c[1]))
    return chosen


def _bare_server_matches(text: str, chosen: List[_Candidate]) -> List[_Candidate]:
    """Bare repeats of a UNC server name (3+ chars) outside any chosen span.

    The server identity of a ``<UNC_SHARE>`` otherwise vanishes; its bare
    repeats are host references and keep the same ``<SERVER_NN>`` alias.
    """
    extra: List[_Candidate] = []
    names: List[str] = []
    for cand in chosen:
        if cand[3] != "UNC_PATH":
            continue
        server = cand[5][2:].split("\\", 1)[0]
        if len(server) >= 3 and server not in names:
            names.append(server)
    for name in names:
        for m in re.finditer(r"\b" + re.escape(name) + r"\b", text, re.IGNORECASE):
            start, end = m.start(), m.end()
            if any(not (end <= c[0] or start >= c[1]) for c in chosen):
                continue  # inside an already-chosen span
            if any(not (end <= e[0] or start >= e[1]) for e in extra):
                continue
            extra.append((start, end, 13, "HOSTNAME", None, m.group(0)))
    return extra


def _all_matches(text: str) -> List[_Candidate]:
    chosen = _resolve(_raw_candidates(text))
    chosen = chosen + _bare_server_matches(text, chosen)
    chosen.sort(key=lambda c: (c[0], c[1]))
    return chosen


def _digest8(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def _line_column(text: str, start: int) -> Tuple[int, int]:
    line = text.count("\n", 0, start) + 1
    column = start - text.rfind("\n", 0, start)  # rfind -1 -> start + 1
    return line, column


def _finding(text: str, cand: _Candidate) -> Finding:
    line, column = _line_column(text, cand[0])
    return Finding(
        category=cand[3],
        severity=CATEGORY_SEVERITY[cand[3]],
        line=line,
        column=column,
        digest8=_digest8(cand[5]),
    )


def _alias(kind: str, raw: str, tables: Dict[str, Dict[str, str]]) -> str:
    table = tables[kind]
    key = raw.lower()
    if key not in table:
        table[key] = f"<{kind}_{len(table) + 1:02d}>"
    return table[key]


def _alias_digest(kind: str, raw: str, tables: Dict[str, Dict[str, str]]) -> str:
    """The record-write designation (packet h-f33867db1673, WS2): the shared
    table maps an entity to a DETERMINISTIC designation — the digest8 of its
    lowercased form, the checker's own digest pattern. The same object gets
    one designation everywhere and different objects different designations,
    within a record write and across separate writes of separate events: a
    resubmitted record sanitizes to the same row (the ledger's exact-
    duplicate suppression stays idempotent) and two different incidents
    never sanitize to coinciding rows (the suppression can never merge
    them). The table lives for the duration of one group call and dies with
    it — no original address persists beyond the write."""
    table = tables[kind]
    key = raw.lower()
    if key not in table:
        table[key] = f"<{kind}_{_digest8(key)}>"
    return table[key]


def classify(text: str, *, categories: Optional[List[str]] = None) -> List[Finding]:
    """Every privacy finding in ``text``, in document order — never a raw value.

    ``categories`` restricts the scan to a subset of the known categories;
    an unknown name is a ``ValueError`` — the API fails closed on misuse.
    """
    if categories is not None:
        unknown = sorted(set(categories) - set(CATEGORY_SEVERITY))
        if unknown:
            raise ValueError(f"unknown privacy categories: {unknown}")
    findings = [_finding(text, cand) for cand in _all_matches(text)]
    if categories is not None:
        keep = set(categories)
        findings = [f for f in findings if f.category in keep]
    return findings


def redact(text: str) -> Tuple[str, List[Finding]]:
    """The portable form of ``text`` plus its findings (one pass, stable aliases).

    The first occurrence of an entity (account, server, session, email) gets
    the number ``NN`` of its placeholder; every repeat reuses it, so
    cross-references inside one record survive redaction. The fixed
    placeholders and the AppData-style portable forms are the plan section 3
    vocabulary; technical content is preserved.
    """
    tables: Dict[str, Dict[str, str]] = {
        "USER": {}, "SERVER": {}, "SESSION": {}, "EMAIL": {},
    }
    matches = _all_matches(text)
    findings = [_finding(text, cand) for cand in matches]
    pieces: List[str] = []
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


def sanitize_or_refuse(text: str, *, context: str) -> str:
    """The WRITER gate: BLOCK-severity secrets refuse; identifiers redact.

    ``PrivacyRefusal`` carries a safe message — the caller's ``context``
    label and the category names, never a matched value: the refusal must
    not become a leak vector of its own. Without secrets the sanitized
    (redacted) text is returned and the write proceeds.
    """
    secret_categories = sorted({
        f.category for f in classify(text) if f.category in SECRET_CATEGORIES
    })
    if secret_categories:
        raise PrivacyRefusal(
            f"[PRIVACY-REFUSAL] {context}: BLOCK-severity secret present "
            f"({', '.join(secret_categories)}) - the write is refused; "
            "remove the secret and prepare a safe version; no value is echoed."
        )
    return redact(text)[0]


def redact_group(texts: List[str]) -> Tuple[List[str], List[Finding]]:
    """One shared alias table across all texts of a single record write.

    The portable form of every text, redacted against ONE table that lives
    for the duration of this call and dies with it (packet h-f33867db1673,
    WS2): the same object gets one designation in every field of the
    record — cross-references survive ACROSS fields, the promise redact()
    makes within one text — and different objects get different
    designations. The designations are entity-deterministic (digest8 of the
    entity), so separate writes of separate events keep independent
    identity: a resubmitted record sanitizes to the same row and two
    different incidents never sanitize to coinciding rows. ``redact()``
    keeps its positional vocabulary for single-text callers."""
    tables: Dict[str, Dict[str, str]] = {
        "USER": {}, "SERVER": {}, "SESSION": {}, "EMAIL": {},
    }
    findings: List[Finding] = []
    out: List[str] = []
    for text in texts:
        matches = _all_matches(text)
        findings.extend(_finding(text, cand) for cand in matches)
        pieces: List[str] = []
        cursor = 0
        for start, end, _, category, placeholder, raw in matches:
            if placeholder is None:
                replacement = _alias_digest(
                    _ALIAS_BY_CATEGORY[category], raw, tables
                )
            else:
                replacement = placeholder
                if category == "UNC_PATH":
                    server = raw[2:].split("\\", 1)[0]
                    if len(server) >= 3:
                        _alias_digest("SERVER", server, tables)
            pieces.append(text[cursor:start])
            pieces.append(replacement)
            cursor = end
        pieces.append(text[cursor:])
        out.append(_map_appdata("".join(pieces)))
    return out, findings


def sanitize_group_or_refuse(
    texts: List[str], *, contexts: List[str]
) -> List[str]:
    """The WRITER gate for a multi-field record: one shared alias table.

    Refusal keeps the per-field contract: the first field carrying a
    BLOCK-severity secret raises PrivacyRefusal naming THAT field's context
    and the category names — never a matched value. Without secrets every
    field comes back redacted against the SHARED table, so the record's
    cross-field references keep one designation (packet h-f33867db1673,
    WS2). ``contexts`` aligns index-for-index with ``texts``."""
    if len(contexts) != len(texts):
        raise ValueError("contexts must align index-for-index with texts")
    for text, context in zip(texts, contexts):
        secret_categories = sorted({
            f.category for f in classify(text) if f.category in SECRET_CATEGORIES
        })
        if secret_categories:
            raise PrivacyRefusal(
                f"[PRIVACY-REFUSAL] {context}: BLOCK-severity secret present "
                f"({', '.join(secret_categories)}) - the write is refused; "
                "remove the secret and prepare a safe version; no value is echoed."
            )
    return redact_group(texts)[0]


__all__ = [
    "CATEGORY_SEVERITY",
    "SECRET_CATEGORIES",
    "EMAIL_ALLOWLIST_DOMAINS",
    "RFC2606_RESERVED_TLDS",
    "Finding",
    "PrivacyRefusal",
    "classify",
    "redact",
    "redact_group",
    "sanitize_group_or_refuse",
    "sanitize_or_refuse",
]