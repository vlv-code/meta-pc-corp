#!/usr/bin/env python3
"""
Template Injection & Skill Parity Synchronizer.
Zero-dependency utility (pure Python 3.10+ standard library).
Byte-copies canonical templates/skills into per-skill resources/ directories
(skills/init-meta-project/resources/ — Wave E Lane P2 lazy-load pilot;
skills/manage-meta-project/resources/ — Wave G Lane S manage-slim), and
mirrors canonical skills/ (SKILL.md plus resources/) into .agents/skills/.

Wave G Lane S supersession: the embedded TEMPLATE-block injection mechanism
(EMBEDDED_TARGETS / replace_embedded_template / sync_embedded_templates) is
removed — its last consumer (manage-meta-project) moved to resource
byte-copy semantics, so no embedded sections remain anywhere.

Wave U lane U3: --prompts scopes the run to the stored role prompts
(.agents/team/*/system_prompt.md) — renders of templates/team/system_prompt.md
that a launch sends verbatim. The pass names every template rule a stored
prompt lost and repairs it rule by rule; it is the only sanctioned re-sync.

A19 T3(c) (packet h-54ab75795eda §2 option (c); DOCUMENTED WRAPPER DEVIATION —
sanction h-a506c684fcc7): --write is provenance-aware. A mirror copy under
.agents/skills/ whose bytes still match the framework-lock installed hash was
freshly engine-updated and is NOT mirrored over from a stale root canonical
copy (the rollback class, hash-proven 2026-12-18 + live census 2026-12-23);
the run reports it as reverse drift instead. Mirroring proceeds only for
components whose .agents copy is not lock-fresh. The check passes are
unchanged — the same disk==lock discipline the engine migrate op uses.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

# Wave E Lane P2: init ships its templates/skills as sibling resource files
# (byte-copies of the canonical sources) instead of embedded TEMPLATE blocks.
# Canonical sources: templates/ for the knowledge slices + root passport;
# the skills themselves for the 3 shell-skill resources (hyphenated names).
INIT_RESOURCES_DIR = "skills/init-meta-project/resources"

RESOURCE_TARGETS: Dict[str, str] = {
    "observations.md": "templates/project_knowledge/observations.md",
    "boundaries.md": "templates/project_knowledge/boundaries.md",
    "weak_spots.md": "templates/project_knowledge/weak_spots.md",
    "architecture.md": "templates/project_knowledge/architecture.md",
    "tasks.md": "templates/project_knowledge/tasks.md",
    "AGENTS.md": "templates/AGENTS.md",
    "record-observation-SKILL.md": "skills/record-observation/SKILL.md",
    "sync-architecture-SKILL.md": "skills/sync-architecture/SKILL.md",
    "ground-meta-project-SKILL.md": "skills/ground-meta-project/SKILL.md",
}

# Wave G Lane S: manage ships its team templates the same way (init-P2
# pattern). Canonical sources stay in templates/team/ — the resource files
# are byte-copies, never independent edits.
MANAGE_RESOURCES_DIR = "skills/manage-meta-project/resources"

MANAGE_RESOURCE_TARGETS: Dict[str, str] = {
    "profile.md": "templates/team/profile.md",
    "notes.md": "templates/team/notes.md",
    "system_prompt.md": "templates/team/system_prompt.md",
}

# Per-skill resource sync registry: skill resources/ directory ->
# {resource file name -> canonical source (relative to repo root)}.
RESOURCE_SYNC_SETS: Dict[str, Dict[str, str]] = {
    INIT_RESOURCES_DIR: RESOURCE_TARGETS,
    MANAGE_RESOURCES_DIR: MANAGE_RESOURCE_TARGETS,
}


def sync_skill_resources(
    repo_root: Path, write: bool = False
) -> Tuple[bool, List[str]]:
    """
    Byte-copies canonical sources into per-skill resources/ directories per
    RESOURCE_SYNC_SETS (Wave E Lane P2 for init; Wave G Lane S for manage):
    the canonical knowledge/passport/team templates plus the 3 shell-skill
    SKILL.md files (canonical in skills/ themselves, deployed by verbatim
    file copy). Returns (in_sync, list_of_drift_messages).

    Missing CANONICAL sources are unrecoverable ("Missing canonical ..." —
    fatal on --write); a missing or diverged RESOURCE file is recoverable
    drift that --write repairs by byte copy.
    """
    drift_messages: List[str] = []

    for resources_rel, targets in RESOURCE_SYNC_SETS.items():
        resources_dir = repo_root / resources_rel
        for res_name, canon_rel in targets.items():
            canon_path = repo_root / canon_rel
            if not canon_path.is_file():
                drift_messages.append(
                    f"Missing canonical source file: {canon_rel} "
                    f"(required by resource {resources_rel}/{res_name})"
                )
                continue
            canon_bytes = canon_path.read_bytes()
            res_path = resources_dir / res_name
            if not res_path.is_file():
                drift_messages.append(
                    f"Drift: Missing resource file {resources_rel}/{res_name} "
                    f"(canonical: {canon_rel})"
                )
                if write:
                    resources_dir.mkdir(parents=True, exist_ok=True)
                    res_path.write_bytes(canon_bytes)
                continue
            if res_path.read_bytes() != canon_bytes:
                drift_messages.append(
                    f"Drift: Resource '{resources_rel}/{res_name}' diverges "
                    f"from {canon_rel}"
                )
                if write:
                    res_path.write_bytes(canon_bytes)

    in_sync = len(drift_messages) == 0
    return in_sync, drift_messages


# A19 T3(c) provenance guard — the engine's .agents/framework-lock.json
# records the installed hash of every component it deployed. A mirror copy
# under .agents/skills/ whose bytes still match that hash is engine-fresh;
# the root canonical copy may be stale (the 2026-12-18 split-brain census:
# engine updates route to .agents/skills/ while root skills/ stays behind),
# and mirroring root over a lock-fresh mirror ROLLS BACK the engine update.
# The guard preserves such copies and reports reverse drift instead;
# mirroring proceeds only for components whose .agents copy is not
# lock-fresh. Lock posture — J7 as amended by the veto-window ruling
# h-43f7cdf00e99: an ABSENT lock stays inert (a distribution checkout
# carries no .agents/ at all, and the hazard needs the provenance to be
# provable); a PRESENT-but-unparseable lock FAILS CLOSED — the loader
# raises _CorruptLockError and the --write lane refuses with an honest
# diagnostic before any sync (unguarded mirroring on corrupt provenance
# data is the fallback-masking class).
class _CorruptLockError(RuntimeError):
    """The framework lock is present but unparseable — provenance unknown.

    The message names the lock's repo-relative path; run_sync raises it
    pre-flight and main() turns it into the CLI refusal (fail closed).
    """


def _load_lock_installed(repo_root: Path) -> Dict[str, str]:
    """Target-relative path -> installed_sha256 from .agents/framework-lock.json.

    {} when the lock is ABSENT (the guard stays inert and --write behaves
    exactly as before). Raises _CorruptLockError when the lock is PRESENT
    but cannot be read or parsed. Entry-level junk (a component without a
    usable target/hash pair) is skipped — partial data is parseable data;
    the file/JSON/shape level is what corrupt means here.
    """
    path = repo_root / ".agents" / "framework-lock.json"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise _CorruptLockError(".agents/framework-lock.json") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise _CorruptLockError(".agents/framework-lock.json") from exc
    if not isinstance(data, dict) or not isinstance(data.get("components"), list):
        raise _CorruptLockError(".agents/framework-lock.json")
    installed: Dict[str, str] = {}
    for comp in data.get("components", []):
        if not isinstance(comp, dict):
            continue
        target = comp.get("target")
        digest = comp.get("installed_sha256")
        if isinstance(target, str) and target and isinstance(digest, str) and digest:
            installed[target.replace("\\", "/")] = digest
    return installed


def _lock_fresh_mirrors(repo_root: Path) -> set:
    """The .agents/skills/ mirror paths whose current bytes match the
    lock-recorded installed hash — engine-fresh copies the guard preserves.

    Computed once per write run; the read-only passes never call it, so
    --check keeps its exact pre-A19 shape.
    """
    installed = _load_lock_installed(repo_root)
    if not installed:
        return set()
    agent_skills_dir = repo_root / ".agents" / "skills"
    if not agent_skills_dir.is_dir():
        return set()
    fresh: set = set()
    for path in sorted(agent_skills_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root).as_posix()
        digest = installed.get(rel)
        if digest is None:
            continue
        try:
            if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                fresh.add(rel)
        except OSError:
            continue
    return fresh


def _reverse_drift_message(mirror_rel: str) -> str:
    """The reverse-drift report line for one preserved lock-fresh mirror."""
    return (
        f"Reverse drift: preserved lock-fresh mirror {mirror_rel} "
        "(bytes match the framework-lock installed hash — the engine copy is "
        "newer than root canonical); NOT mirrored; reconcile root via the "
        "engine update flow"
    )


def sync_skill_mirroring(
    repo_root: Path, write: bool = False
) -> Tuple[bool, List[str]]:
    """
    Ensures that every skill in skills/*/SKILL.md has an identical copy in .agents/skills/*/SKILL.md.
    Returns (in_sync, list_of_drift_messages).

    A19 T3(c): under write, a mirror whose bytes match the framework-lock
    installed hash is preserved and reported as reverse drift instead of
    being mirrored over; the check passes report raw byte drift as before.
    """
    drift_messages: List[str] = []
    skills_dir = repo_root / "skills"
    agent_skills_dir = repo_root / ".agents" / "skills"

    if not skills_dir.is_dir():
        return True, []

    # Wave G follow-up (distribution contract): mirror parity applies only
    # when a self-installation mirror exists. A distribution checkout (the
    # framework branch carries no .agents/) is a valid tree without mirrors.
    if not agent_skills_dir.is_dir():
        return True, []

    # An empty skeleton is no self-installation either: a copy of the tree
    # made by deleting files leaves `.agents/skills/<name>/` directories
    # behind, and a directory alone must not turn the parity check on.
    # --write still fills an existing empty directory.
    if not write and not any(agent_skills_dir.glob("*/SKILL.md")):
        return True, []

    # A19 T3(c): the provenance guard is a WRITE-path concern only — the
    # check passes keep reporting raw byte drift exactly as before.
    lock_fresh = _lock_fresh_mirrors(repo_root) if write else frozenset()

    for skill_file in sorted(skills_dir.glob("*/SKILL.md")):
        skill_name = skill_file.parent.name
        mirror_file = agent_skills_dir / skill_name / "SKILL.md"

        # Resources ship WITH the skill (Wave E Lane P2 bootstrap invariant):
        # mirror skills/<name>/resources/* into .agents/skills/<name>/resources/*.
        # Checked regardless of the SKILL.md mirror state so a first-time
        # --write lands SKILL.md and resources/ in one pass.
        skill_resources_dir = skill_file.parent / "resources"
        if skill_resources_dir.is_dir():
            for res_file in sorted(skill_resources_dir.iterdir()):
                if not res_file.is_file():
                    continue
                mirror_res = agent_skills_dir / skill_name / "resources" / res_file.name
                res_bytes = res_file.read_bytes()
                if not mirror_res.is_file() or mirror_res.read_bytes() != res_bytes:
                    mirror_res_rel = mirror_res.relative_to(repo_root).as_posix()
                    if write and mirror_res_rel in lock_fresh:
                        # A19 T3(c): engine-fresh copy — preserved, not mirrored over.
                        drift_messages.append(_reverse_drift_message(mirror_res_rel))
                    else:
                        drift_messages.append(
                            f"Drift: .agents/skills/{skill_name}/resources/{res_file.name} "
                            f"is out of sync with skills/{skill_name}/resources/{res_file.name}"
                        )
                        if write:
                            mirror_res.parent.mkdir(parents=True, exist_ok=True)
                            mirror_res.write_bytes(res_bytes)

        # References ship WITH the skill (Wave Z2-B progressive disclosure):
        # mirror skills/<name>/references/* into .agents/skills/<name>/references/*.
        skill_references_dir = skill_file.parent / "references"
        if skill_references_dir.is_dir():
            for ref_file in sorted(skill_references_dir.iterdir()):
                if not ref_file.is_file():
                    continue
                mirror_ref = agent_skills_dir / skill_name / "references" / ref_file.name
                ref_bytes = ref_file.read_bytes()
                if not mirror_ref.is_file() or mirror_ref.read_bytes() != ref_bytes:
                    mirror_ref_rel = mirror_ref.relative_to(repo_root).as_posix()
                    if write and mirror_ref_rel in lock_fresh:
                        # A19 T3(c): engine-fresh copy — preserved, not mirrored over.
                        drift_messages.append(_reverse_drift_message(mirror_ref_rel))
                    else:
                        drift_messages.append(
                            f"Drift: .agents/skills/{skill_name}/references/{ref_file.name} "
                            f"is out of sync with skills/{skill_name}/references/{ref_file.name}"
                        )
                        if write:
                            mirror_ref.parent.mkdir(parents=True, exist_ok=True)
                            mirror_ref.write_bytes(ref_bytes)

        if not mirror_file.is_file():
            drift_messages.append(
                f"Drift: Missing mirrored skill at {mirror_file.relative_to(repo_root)}"
            )
            if write:
                mirror_file.parent.mkdir(parents=True, exist_ok=True)
                # Byte-exact mirror write (EOL contract): canonical skills/
                # blobs are LF; text-mode write_text would translate \n to
                # \r\n on Windows and make byte audits report phantom drift.
                mirror_file.write_bytes(skill_file.read_bytes())
            continue

        # Byte-exact drift detection (EOL contract): compare raw bytes so an
        # EOL-only divergence (LF canonical vs CRLF mirror, the Windows
        # write_text artifact this sync exists to repair) is caught by
        # --check, not normalized away by text-mode decoding.
        canonical_bytes = skill_file.read_bytes()
        mirrored_bytes = mirror_file.read_bytes()

        if canonical_bytes != mirrored_bytes:
            mirror_rel = mirror_file.relative_to(repo_root).as_posix()
            if write and mirror_rel in lock_fresh:
                # A19 T3(c): engine-fresh copy — preserved, not mirrored over.
                drift_messages.append(_reverse_drift_message(mirror_rel))
            else:
                drift_messages.append(
                    f"Drift: .agents/skills/{skill_name}/SKILL.md is out of sync with skills/{skill_name}/SKILL.md"
                )
                if write:
                    # Byte-exact rewrite (EOL contract, same as the resource
                    # path above): write_bytes keeps LF canonical on Windows.
                    mirror_file.write_bytes(canonical_bytes)

    in_sync = len(drift_messages) == 0
    return in_sync, drift_messages


def sync_global_skills(
    repo_root: Path, global_dir: Path, write: bool = False
) -> Tuple[bool, List[str]]:
    """
    Ensures that every canonical skill in skills/*/SKILL.md and its resources/
    has an identical copy in global_dir/*/.
    Returns (in_sync, list_of_drift_messages).
    """
    drift_messages: List[str] = []
    skills_dir = repo_root / "skills"

    if not skills_dir.is_dir() or not global_dir.is_dir():
        return True, []

    for skill_file in sorted(skills_dir.glob("*/SKILL.md")):
        skill_name = skill_file.parent.name
        target_skill_dir = global_dir / skill_name
        target_file = target_skill_dir / "SKILL.md"

        # Byte-exact resources synchronization
        skill_resources_dir = skill_file.parent / "resources"
        if skill_resources_dir.is_dir():
            target_res_dir = target_skill_dir / "resources"
            for res_file in sorted(skill_resources_dir.iterdir()):
                if not res_file.is_file():
                    continue
                target_res = target_res_dir / res_file.name
                res_bytes = res_file.read_bytes()
                if not target_res.is_file() or target_res.read_bytes() != res_bytes:
                    drift_messages.append(
                        f"Global Drift: Global skill '{skill_name}' resource '{res_file.name}' "
                        f"diverges from repo canonical"
                    )
                    if write:
                        target_res_dir.mkdir(parents=True, exist_ok=True)
                        target_res.write_bytes(res_bytes)

        # Byte-exact references synchronization (Wave Z2-B progressive disclosure)
        skill_references_dir = skill_file.parent / "references"
        if skill_references_dir.is_dir():
            target_ref_dir = target_skill_dir / "references"
            for ref_file in sorted(skill_references_dir.iterdir()):
                if not ref_file.is_file():
                    continue
                target_ref = target_ref_dir / ref_file.name
                ref_bytes = ref_file.read_bytes()
                if not target_ref.is_file() or target_ref.read_bytes() != ref_bytes:
                    drift_messages.append(
                        f"Global Drift: Global skill '{skill_name}' reference '{ref_file.name}' "
                        f"diverges from repo canonical"
                    )
                    if write:
                        target_ref_dir.mkdir(parents=True, exist_ok=True)
                        target_ref.write_bytes(ref_bytes)

        if not target_file.is_file():
            drift_messages.append(
                f"Global Drift: Missing global skill at {target_file}"
            )
            if write:
                target_skill_dir.mkdir(parents=True, exist_ok=True)
                # Byte-exact global mirror write (EOL contract): keeps LF
                # canonical blobs byte-identical on every platform.
                target_file.write_bytes(skill_file.read_bytes())
            continue

        # Byte-exact drift detection (EOL contract, same as the mirror
        # path above): raw-byte comparison catches EOL-only divergence
        # that text-mode decoding would normalize away.
        canonical_bytes = skill_file.read_bytes()
        current_bytes = target_file.read_bytes()

        if canonical_bytes != current_bytes:
            drift_messages.append(
                f"Global Drift: Global skill '{skill_name}' diverges from canonical skills/{skill_name}/SKILL.md"
            )
            if write:
                # Byte-exact rewrite (EOL contract): write_bytes keeps the
                # global mirror byte-identical to the LF canonical blob.
                target_file.write_bytes(canonical_bytes)

    in_sync = len(drift_messages) == 0
    return in_sync, drift_messages


# Wave U lane U3: the stored role prompts are renders of the team template,
# and a launched chat sees only its own stored file (session-launch.md, step
# 1). Nothing regenerated them after a template edit — on 2026-12-08 all
# eight predated rule 5 — so this pass is the one sanctioned re-sync: it adds
# what the template gained and never drops a word of the role's own unnamed.
# The second ledger unit (Step 205): a stored line that renders a line of
# the template's previous version word for word is wording an amendment
# retired — the check reports it and the write replaces it with the current
# line. A line a hand added a word to is no exact render and stays as before.
PROMPT_TEMPLATE = "templates/team/system_prompt.md"
STORED_PROMPTS_DIR = ".agents/team"
RULES_HEADING = "## Systemic Rules and Behavioral Regulations"
RULE_LINE_RE = re.compile(r"^(\d+)\. \*\*(.+?):\*\*(.*)$")
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
STEP_LABEL_RE = re.compile(r"^\s*(- \*[^*]+:\*)")
# A template rule without a stored rule of the same title pairs with the
# leftover stored rule that keeps at least this share of its words: one rule
# whose title changed. Below it the stored rule is a rule of the role's own.
RENAMED_RULE_RATIO = 0.6


class _PromptRefused(Exception):
    """A stored prompt the mechanism must not touch on its own."""


def _systemic_rules(text: str) -> Optional[List[list]]:
    """The numbered rules of one prompt: (number, title, words).

    The same reading as the drift lock of tests/test_wave_s_contracts.py: a
    rule is its heading line plus the indented lines under it, and a
    non-indented line that is not a rule ends it. None without a section.
    """
    if RULES_HEADING not in text:
        return None
    section = re.split(r"\n#{1,2} ", text.split(RULES_HEADING, 1)[1], maxsplit=1)[0]
    rules, current = [], None
    for line in section.splitlines():
        match = RULE_LINE_RE.match(line)
        if match:
            current = [int(match.group(1)), match.group(2), match.group(3).split()]
            rules.append(current)
        elif current is not None and line[:1] in (" ", "\t"):
            current[2].extend(line.split())
        elif line.strip():
            current = None
    return rules


def _align(
    template_words: List[str], stored_words: List[str]
) -> List[Optional[str]]:
    """The lock's reading of two word lists: for every template word the
    stored word that keeps it, or None from the first one it does not find.

    A template word that carries a placeholder (`{{ROLE_ID}}`) matches any
    one stored word — the lock's rule, so the mechanism sees exactly what
    the lock sees and touches only what the lock fails on.
    """
    aligned: List[Optional[str]] = []
    position = 0
    for template_word in template_words:
        while position < len(stored_words) and not (
            stored_words[position] == template_word or "{{" in template_word
        ):
            position += 1
        if position == len(stored_words):
            aligned.append(None)
        else:
            aligned.append(stored_words[position])
            position += 1
    return aligned


def _lost_words(template_words: List[str], stored_words: List[str]) -> List[str]:
    """The template words the stored rule does not keep, in order."""
    return [
        template_word
        for template_word, kept in zip(template_words, _align(template_words, stored_words))
        if kept is None
    ]


def prompt_drift(template_text: str, stored_text: str) -> List[str]:
    """How one stored prompt drifted from the template: a list of findings,
    empty when the prompt keeps every rule. Same verdict as the drift lock of
    tests/test_wave_s_contracts.py; this one names the rule."""
    template_rules = _systemic_rules(template_text)
    stored_rules = _systemic_rules(stored_text)
    if template_rules is None:
        return [f'the template carries no "{RULES_HEADING}" section']
    if stored_rules is None:
        return [f'the stored prompt carries no "{RULES_HEADING}" section']
    findings: List[str] = []
    stored_by_title: Dict[str, Tuple[int, List[str]]] = {}
    for number, title, words in stored_rules:
        stored_by_title.setdefault(title, (number, words))
    for number, title, words in template_rules:
        stored = stored_by_title.get(title)
        if stored is None:
            findings.append(f'rule {number} "{title}" is missing')
            continue
        if stored[0] != number:
            findings.append(
                f'rule {number} "{title}" is numbered {stored[0]} in the stored prompt'
            )
        lost = _lost_words(words, stored[1])
        if lost:
            findings.append(
                f'rule {number} "{title}" lost or changed template words: '
                + " ".join(lost)
            )
    template_sequence = [(number, title) for number, title, _ in template_rules]
    stored_sequence = [(number, title) for number, title, _ in stored_rules]
    if sorted(stored_sequence) == sorted(template_sequence):
        if stored_sequence != template_sequence:
            findings.append("rules are reordered")
        return findings
    template_titles = [title for _, title in template_sequence]
    for number, title in stored_sequence:
        if title not in template_titles:
            findings.append(f'rule {number} "{title}" has no counterpart in the template')
        elif stored_sequence.count((number, title)) > template_sequence.count((number, title)):
            findings.append(f'rule {number} "{title}" is duplicated in the stored prompt')
    return findings


def _rules_section(text: str):
    """(lines, first, end): the prompt split into lines and the half-open
    range of its rules section, or None without one."""
    if RULES_HEADING not in text:
        return None
    lines = text.split("\n")
    heading = text[: text.index(RULES_HEADING)].count("\n")
    rest = text.split(RULES_HEADING, 1)[1]
    section = re.split(r"\n#{1,2} ", rest, maxsplit=1)[0]
    first = heading + 1
    end = min(first + max(len(section.splitlines()) - 1, 0), len(lines))
    if end == len(lines) and lines and lines[-1] == "":
        end -= 1  # the empty tail is the final newline, not a line
    return lines, first, end


def _layout(section) -> Dict[str, Any]:
    """The rules section as editable blocks: the lines before the first rule,
    and per rule its own lines (heading plus the indented lines under it) and
    the lines that follow it up to the next rule."""
    lines, first, end = section
    lead: List[str] = []
    rules: List[Dict[str, Any]] = []
    current = None
    for line in lines[first:end]:
        match = RULE_LINE_RE.match(line)
        if match:
            current = {
                "number": int(match.group(1)),
                "title": match.group(2),
                "lines": [line],
                "tail": [],
            }
            rules.append(current)
        elif current is not None and line[:1] in (" ", "\t"):
            current["lines"].append(line)
        elif rules:
            rules[-1]["tail"].append(line)
            if line.strip():
                current = None
        else:
            lead.append(line)
    return {"lead": lead, "rules": rules}


def _trailing_blanks(lines: List[str]) -> int:
    count = 0
    for line in reversed(lines):
        if line.strip():
            break
        count += 1
    return count


def _recover_values(template_text: str, stored_text: str) -> Dict[str, Any]:
    """What the stored prompt reveals about itself — the `source` every
    template word of the rules section is resolved against. A template line
    outside that section becomes a pattern and is matched against the stored
    lines above it; a placeholder two lines fill differently is a conflict,
    never a guess."""
    values: Dict[str, str] = {}
    conflicts: Dict[str, List[str]] = {}
    stored_head = (
        stored_text.split(RULES_HEADING, 1)[0]
        if RULES_HEADING in stored_text
        else stored_text
    ).split("\n")
    for template_line in template_text.split(RULES_HEADING, 1)[0].split("\n"):
        names = PLACEHOLDER_RE.findall(template_line)
        # A block placeholder ({{ROLE_SKILLS}} alone on its line) spans
        # several stored lines: no single-line value reveals it.
        if not names or PLACEHOLDER_RE.fullmatch(template_line.strip()):
            continue
        # split() keeps the captured names: literals sit on the even indexes.
        parts = PLACEHOLDER_RE.split(template_line)
        pattern = re.escape(parts[0]) + "".join(
            f"(?P<{name}>.+?)" + re.escape(literal)
            for name, literal in zip(parts[1::2], parts[2::2])
        )
        for stored_line in stored_head:
            match = re.match(pattern, stored_line)
            if not match:
                continue
            for name in names:
                value = match.group(name)
                if name in values and values[name] != value:
                    conflicts.setdefault(name, [values[name]]).append(value)
                else:
                    values.setdefault(name, value)
            break
    return {"values": values, "conflicts": conflicts}


def _binding_profile_path(repo_root: Path, actor_id: str) -> Optional[str]:
    """The `profile_path` the registry binds to a qualified actor id —
    `roles/<role>/bindings/<installation>`; None when the id names no binding,
    no role, no installation or no readable registry."""
    parts = actor_id.split("::")
    if len(parts) != 4:
        return None
    try:
        registry = json.loads(
            (repo_root / ".agents" / "meta-project.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    binding = (
        registry.get("roles", {}).get(parts[3], {}).get("bindings", {}).get(parts[2])
    )
    profile_path = binding.get("profile_path") if isinstance(binding, dict) else None
    return profile_path if isinstance(profile_path, str) and profile_path else None


def _inject_profile_path(
    source: Dict[str, Any], repo_root: Path, template_text: str
) -> None:
    """The `{{PROFILE_PATH}}` filling (lane C11): the `profile_path` of the
    binding the stored prompt declares — its recovered ACTOR_ID — read from
    the registry; the binding names the profile, never the role id. A prompt
    whose actor names no binding, or whose header names the actor two ways,
    gets no value: a line that then needs the placeholder refuses the file
    through the existing refusal — nothing is guessed, and a run that never
    renders the placeholder is not refused for a value it does not use."""
    if "PROFILE_PATH" not in PLACEHOLDER_RE.findall(template_text):
        return
    if "ACTOR_ID" in source.get("conflicts", {}):
        return
    actor_id = source.get("values", {}).get("ACTOR_ID", "")
    profile_path = _binding_profile_path(repo_root, actor_id)
    if profile_path is not None:
        source.setdefault("values", {})["PROFILE_PATH"] = profile_path


def _fill(
    text: str,
    values: Dict[str, str],
    conflicts: Dict[str, List[str]],
    label: str,
) -> str:
    """The template text with its placeholders filled from what the stored
    prompt says about itself; an unknown or inconsistent one refuses."""
    for name in PLACEHOLDER_RE.findall(text):
        token = "{{" + name + "}}"
        if name in conflicts:
            raise _PromptRefused(
                f"{label} carries {token}, but the stored prompt names it "
                "inconsistently: " + " vs ".join(conflicts[name])
            )
        if name not in values:
            raise _PromptRefused(
                f"{label} carries {token}, whose value the stored prompt does not reveal"
            )
    return PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], text)


def _split_punct(word: str) -> Tuple[str, str]:
    """A word without its closing punctuation: (`{{ROLE_ID}}`, ".") — the
    same template word ends a sentence in one rule and continues in another."""
    core = word.rstrip(".,;:!?")
    return core, word[len(core):]


def _resolve_word(word: str, source: Dict[str, Any], label: str) -> List[str]:
    """The stored words for one template word of the rules section: the
    filling the prompt already gives that word, else what its header
    reveals. A word the prompt fills two ways, or reveals not at all,
    refuses — nothing is guessed."""
    if "{{" not in word:
        return [word]
    core, punctuation = _split_punct(word)
    fillings = source["fillings"]
    conflicts = source["filling_conflicts"]
    if core in conflicts:
        raise _PromptRefused(
            f"{label} carries {core}, filled differently in the stored prompt: "
            + " vs ".join(conflicts[core])
        )
    if core in fillings:
        return [fillings[core][0] + punctuation]
    filled = _fill(core, source["values"], source["conflicts"], label).split()
    filled[-1] += punctuation
    return filled


def _render_line(line: str, source: Dict[str, Any], label: str) -> str:
    """A template line rendered for this prompt, its spacing kept."""
    pieces = re.split(r"(\s+)", line)
    for index in range(0, len(pieces), 2):
        pieces[index] = " ".join(_resolve_word(pieces[index], source, label))
    return "".join(pieces)


def _weave(
    comparable: List[str], stored_words: List[str]
) -> Tuple[List[str], List[str]]:
    """The stored words plus every template word they lack: (words, notes).
    `comparable` is the template line with each kept word replaced by the
    stored word it matched, so only what the lock misses differs. A clause
    of the role's own between two kept words stays; where both sides
    changed the same spot the template wording wins and the stored words
    are named in the notes."""
    words: List[str] = []
    notes: List[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
        None, comparable, stored_words, autojunk=False
    ).get_opcodes():
        if tag in ("equal", "insert"):
            words.extend(stored_words[j1:j2])
            continue
        if j2 > j1:
            notes.append(
                f'replaced "{" ".join(stored_words[j1:j2])}" with '
                f'"{" ".join(comparable[i1:i2])}"'
            )
        else:
            notes.append(f'added "{" ".join(comparable[i1:i2])}"')
        words.extend(comparable[i1:i2])
    return words, notes


def _step_label(line: str) -> str:
    match = STEP_LABEL_RE.match(line)
    return match.group(1) if match else ""


def _paired_step(
    template_line: str, stored_body: List[str], used: List[bool]
) -> Optional[int]:
    """The stored step this template step belongs to, or None: the first
    unused one that keeps every word, else the first with the same label."""
    template_words = template_line.split()
    for index, stored_line in enumerate(stored_body):
        if not used[index] and not _lost_words(template_words, stored_line.split()):
            return index
    label = _step_label(template_line)
    if label:
        for index, stored_line in enumerate(stored_body):
            if not used[index] and _step_label(stored_line) == label:
                return index
    return None


def _kept_pairs(
    template_rule: Dict[str, Any], stored_rule: Dict[str, Any]
) -> List[Tuple[List[str], List[str]]]:
    """The (template words, stored words) of one rule that already pass the
    lock: its heading tail and every step kept word for word."""
    template_tail = RULE_LINE_RE.match(template_rule["lines"][0]).group(3).split()
    stored_tail = RULE_LINE_RE.match(stored_rule["lines"][0]).group(3).split()
    pairs = [] if _lost_words(template_tail, stored_tail) else [(template_tail, stored_tail)]
    stored_body = stored_rule["lines"][1:]
    used = [False] * len(stored_body)
    for template_line in template_rule["lines"][1:]:
        pair = _paired_step(template_line, stored_body, used)
        if pair is None:
            continue
        used[pair] = True
        template_words, stored_words = template_line.split(), stored_body[pair].split()
        if not _lost_words(template_words, stored_words):
            pairs.append((template_words, stored_words))
    return pairs


def _learn_fillings(
    pairs: List[List[Optional[Dict[str, Any]]]],
) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    """How the stored prompt already fills the template's placeholder words
    in the rules it keeps: (fillings, conflicts). A word filled two ways
    inside one prompt is a conflict."""
    fillings: Dict[str, List[str]] = {}
    conflicts: Dict[str, List[str]] = {}
    for template_rule, stored_rule in pairs:
        if stored_rule is None:
            continue
        for template_words, stored_words in _kept_pairs(template_rule, stored_rule):
            aligned = _align(template_words, stored_words)
            for template_word, kept in zip(template_words, aligned):
                if "{{" not in template_word:
                    continue
                core, punctuation = _split_punct(template_word)
                if punctuation and kept.endswith(punctuation):
                    kept = kept[: len(kept) - len(punctuation)]
                if core in fillings and fillings[core] != [kept]:
                    conflicts.setdefault(core, fillings[core]).append(kept)
                else:
                    fillings.setdefault(core, [kept])
    return fillings, conflicts


def _render_words(words: List[str], source: Dict[str, Any], label: str) -> List[str]:
    """Template words as this prompt fills them."""
    rendered: List[str] = []
    for word in words:
        rendered.extend(_resolve_word(word, source, label))
    return rendered


def _renders_to(
    words: List[str], stored_words: List[str], source: Dict[str, Any], label: str
) -> bool:
    """True when template `words` render to exactly `stored_words`. A line
    this prompt gives no filling is not one — nothing is guessed."""
    try:
        return _render_words(words, source, label) == stored_words
    except _PromptRefused:
        return False


def _retired_rules(
    stored_rules: List[Dict[str, Any]], previous_text: Optional[str]
) -> Dict[int, Dict[str, Any]]:
    """For every stored rule the rule of the previous template it renders —
    by title, else the closest one, a rule whose title changed. Keyed by the
    stored rule's identity; empty without a previous template."""
    if not previous_text:
        return {}
    section = _rules_section(previous_text)
    if section is None:
        return {}
    previous_pairs, _spare = _pair_rules(_layout(section)["rules"], stored_rules)
    return {
        id(stored): previous
        for previous, stored in previous_pairs
        if previous is not None and stored is not None
    }


def _retired_lines(
    template_rule: Dict[str, Any],
    previous_rule: Dict[str, Any],
    stored_rule: Dict[str, Any],
    source: Dict[str, Any],
) -> List[int]:
    """Indexes into the lines of the stored rule for the ones that render a
    line of the previous template word for word while the template now says
    something else: 0 is the heading (the text after its title), k >= 1 the
    stored step `lines[k]`. A step the template has no line for any more is
    not among them — it stays a line of the role's own."""
    label = f'rule {template_rule["number"]} "{template_rule["title"]}"'
    retired: List[int] = []
    current = RULE_LINE_RE.match(template_rule["lines"][0]).group(3).split()
    previous = RULE_LINE_RE.match(previous_rule["lines"][0]).group(3).split()
    stored = RULE_LINE_RE.match(stored_rule["lines"][0]).group(3).split()
    if _renders_to(previous, stored, source, label) and not _renders_to(
        current, stored, source, label
    ):
        retired.append(0)
    previous_body = previous_rule["lines"][1:]
    previous_used = [False] * len(previous_body)
    stored_body = stored_rule["lines"][1:]
    stored_used = [False] * len(stored_body)
    for template_line in template_rule["lines"][1:]:
        stored_pair = _paired_step(template_line, stored_body, stored_used)
        if stored_pair is None:
            continue
        stored_used[stored_pair] = True
        previous_pair = _paired_step(template_line, previous_body, previous_used)
        if previous_pair is None:
            continue
        previous_used[previous_pair] = True
        stored_words = stored_body[stored_pair].split()
        if _renders_to(
            previous_body[previous_pair].split(), stored_words, source, label
        ) and not _renders_to(template_line.split(), stored_words, source, label):
            retired.append(stored_pair + 1)
    return retired


def _retired_drift(
    template_text: str, stored_text: str, previous_text: Optional[str]
) -> List[str]:
    """The stored lines that still render a line of the previous template
    word for word — wording an amendment retired. The word lock does not see
    them: every current word is still there. Empty without a previous
    template, and for a prompt the merge refuses anyway."""
    if not previous_text:
        return []
    stored_section = _rules_section(stored_text)
    if stored_section is None:
        return []
    try:
        template = _layout(_rules_section(template_text))
        stored = _layout(stored_section)
        pairs, spare = _pair_rules(template["rules"], stored["rules"])
        if spare:
            return []
        fillings, filling_conflicts = _learn_fillings(pairs)
        source = {
            **_recover_values(template_text, stored_text),
            "fillings": fillings,
            "filling_conflicts": filling_conflicts,
        }
        retired_of = _retired_rules(stored["rules"], previous_text)
    except _PromptRefused:
        return []
    findings: List[str] = []
    for template_rule, stored_rule in pairs:
        if stored_rule is None:
            continue
        previous_rule = retired_of.get(id(stored_rule))
        if previous_rule is not None and _retired_lines(
            template_rule, previous_rule, stored_rule, source
        ):
            findings.append(
                f'rule {template_rule["number"]} "{template_rule["title"]}" '
                "still carries the line the template retired"
            )
    return findings


def _merge_line(
    template_words: List[str],
    stored_words: List[str],
    source: Dict[str, Any],
    label: str,
) -> Tuple[List[str], List[str]]:
    """One stored line with every template word it lacks: (words, notes)."""
    comparable: List[str] = []
    for template_word, kept in zip(template_words, _align(template_words, stored_words)):
        if kept is not None:
            comparable.append(kept)
        else:
            comparable.extend(_resolve_word(template_word, source, label))
    return _weave(comparable, stored_words)


def _merge_rule(
    template_rule: Dict[str, Any],
    stored_rule: Dict[str, Any],
    source: Dict[str, Any],
    previous_rule: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], List[str]]:
    """The stored rule carrying everything the template rule has: (lines,
    notes). A line that passes the lock comes out as it went in; nothing of
    the role's own is dropped without a note. A line that renders the
    previous template word for word gives way to the current one."""
    notes: List[str] = []
    number, title = template_rule["number"], template_rule["title"]
    label = f'rule {number} "{title}"'
    template_tail = RULE_LINE_RE.match(template_rule["lines"][0]).group(3).split()
    stored_head = stored_rule["lines"][0]
    stored_tail = RULE_LINE_RE.match(stored_head).group(3)
    retired = (
        set(_retired_lines(template_rule, previous_rule, stored_rule, source))
        if previous_rule is not None
        else set()
    )
    head = stored_head
    if (stored_rule["number"], stored_rule["title"]) != (number, title):
        if stored_rule["title"] != title:
            notes.append(
                f'{label}: title "{stored_rule["title"]}" replaced by "{title}"'
            )
        if stored_rule["number"] != number:
            notes.append(f"renumbered {label} from {stored_rule['number']}")
        head = f'{number}. **{title}:**{stored_tail}'
    if 0 in retired:
        # Word for word what the template said before, so nothing of a hand
        # is in it: the current line takes its place.
        head = _render_line(template_rule["lines"][0], source, label)
        notes.append(f"{label}: replaced the retired line with the template line")
    elif _lost_words(template_tail, stored_tail.split()):
        words, word_notes = _merge_line(template_tail, stored_tail.split(), source, label)
        head = f'{number}. **{title}:** ' + " ".join(words)
        notes.extend(f"{label}: {note}" for note in word_notes)

    lines = [head]
    stored_body = stored_rule["lines"][1:]
    used = [False] * len(stored_body)
    for template_line in template_rule["lines"][1:]:
        pair = _paired_step(template_line, stored_body, used)
        if pair is None:
            lines.append(_render_line(template_line, source, label))
            notes.append(f'{label}: inserted "{lines[-1].strip()}"')
            continue
        # A step of the role's own above the pair stays where it was.
        for index in range(pair):
            if not used[index]:
                used[index] = True
                lines.append(stored_body[index])
                notes.append(
                    f'{label}: kept stored line "{stored_body[index].strip()}"'
                )
        used[pair] = True
        template_words = template_line.split()
        stored_words = stored_body[pair].split()
        if pair + 1 in retired:
            lines.append(_render_line(template_line, source, label))
            notes.append(f"{label}: replaced the retired line of a step with the template line")
            continue
        if not _lost_words(template_words, stored_words):
            lines.append(stored_body[pair])
            continue
        words, word_notes = _merge_line(template_words, stored_words, source, label)
        notes.extend(f"{label}: {note}" for note in word_notes)
        indent = stored_body[pair][: len(stored_body[pair]) - len(stored_body[pair].lstrip())]
        lines.append(indent + " ".join(words))
    # A step of the role's own below the last paired one stays too.
    for index, stored_line in enumerate(stored_body):
        if not used[index]:
            used[index] = True
            lines.append(stored_line)
            notes.append(f'{label}: kept stored line "{stored_line.strip()}"')
    return lines, notes


def _pair_rules(
    template_rules: List[Dict[str, Any]], stored_rules: List[Dict[str, Any]]
) -> Tuple[List[List[Optional[Dict[str, Any]]]], List[Dict[str, Any]]]:
    """Template rule -> stored rule or None, by title first. Returns the
    pairs and the stored rules no template rule claims."""
    pairs: List[List[Optional[Dict[str, Any]]]] = []
    spare = list(stored_rules)
    for template_rule in template_rules:
        stored_rule = next(
            (rule for rule in spare if rule["title"] == template_rule["title"]), None
        )
        if stored_rule is not None:
            spare.remove(stored_rule)
        pairs.append([template_rule, stored_rule])
    for pair in pairs:
        if pair[1] is not None:
            continue
        best, ratio = None, 0.0
        for candidate in spare:
            score = difflib.SequenceMatcher(
                None,
                " ".join(pair[0]["lines"]),
                " ".join(candidate["lines"]),
                autojunk=False,
            ).ratio()
            if score > ratio:
                best, ratio = candidate, score
        if best is not None and ratio >= RENAMED_RULE_RATIO:
            spare.remove(best)
            pair[1] = best
    return pairs, spare


def _merge_prompt(
    template_text: str,
    stored_text: str,
    source: Dict[str, Any],
    previous_text: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """The stored prompt carrying every template rule: (text, notes). The
    result is checked with the lock before it counts — a merge that leaves
    a finding refuses the file instead of writing it."""
    stored_section = _rules_section(stored_text)
    if stored_section is None:
        raise _PromptRefused(f'the stored prompt carries no "{RULES_HEADING}" section')
    template = _layout(_rules_section(template_text))
    stored = _layout(stored_section)
    pairs, spare = _pair_rules(template["rules"], stored["rules"])
    if spare:
        orphan = spare[0]
        raise _PromptRefused(
            f'rule {orphan["number"]} "{orphan["title"]}" has no counterpart in the template'
        )
    fillings, filling_conflicts = _learn_fillings(pairs)
    source = {**source, "fillings": fillings, "filling_conflicts": filling_conflicts}
    retired_of = _retired_rules(stored["rules"], previous_text)
    lines, first, end = stored_section
    out = list(stored["lead"])
    # A prompt that separates its rules by blank lines keeps doing so
    # around an inserted rule: as many below it as the rule above carries.
    blanks = _trailing_blanks(stored["lead"])
    notes: List[str] = []
    for template_rule, stored_rule in pairs:
        if stored_rule is None:
            label = f'rule {template_rule["number"]} "{template_rule["title"]}"'
            out.extend(_render_line(line, source, label) for line in template_rule["lines"])
            count = len(template_rule["lines"])
            notes.append(
                f"inserted {label} ({count} line)" if count == 1
                else f"inserted {label} ({count} lines)"
            )
            out.extend([""] * blanks)
            continue
        merged, rule_notes = _merge_rule(
            template_rule, stored_rule, source, retired_of.get(id(stored_rule))
        )
        out.extend(merged)
        out.extend(stored_rule["tail"])
        notes.extend(rule_notes)
        blanks = _trailing_blanks(stored_rule["tail"])
    new_text = "\n".join(lines[:first] + out + lines[end:])
    findings = prompt_drift(template_text, new_text) + _retired_drift(
        template_text, new_text, previous_text
    )
    if findings:
        raise _PromptRefused("still drifted after the merge: " + "; ".join(findings))
    return new_text, notes


def _previous_template(repo_root: Path) -> Optional[str]:
    """The team template as the last commit has it — the previous version,
    whose wording a working-tree amendment may have retired. None without
    git, without a commit or without the file in it: then no stored line
    counts as retired and the mechanism keeps every stored word.

    The path is written relative to `repo_root` (`HEAD:./...`): without the
    prefix git reads it from the root of the repository, which for a project
    inside a bigger one is that one's root."""
    try:
        shown = subprocess.run(
            ["git", "-C", str(repo_root), "show", f"HEAD:./{PROMPT_TEMPLATE}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if shown.returncode != 0:
        return None
    try:
        return shown.stdout.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None


def _sync_prompt(
    path: Path,
    repo_root: Path,
    template_text: str,
    write: bool,
    previous_text: Optional[str] = None,
) -> Tuple[List[str], List[str]]:
    """One stored prompt: (repair notes, findings). Without write only the
    findings are collected; a repair that cannot be completed leaves the
    file as it is and reports why. `repo_root` locates the registry the
    `{{PROFILE_PATH}}` filling is read from (lane C11)."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return [], ["not UTF-8, left as it is"]
    # EOL contract: the stored file keeps the line ending it was written with.
    first_break = re.search(r"\r?\n", text)
    eol = first_break.group(0) if first_break else "\n"
    text = text.replace("\r\n", "\n")
    # The word lock, then the lines that still render the template's previous
    # version: an amendment that only dropped words leaves the lock green.
    findings = prompt_drift(template_text, text) + _retired_drift(
        template_text, text, previous_text
    )
    if not findings:
        return [], []
    if not write:
        return [], findings
    try:
        source = _recover_values(template_text, text)
        _inject_profile_path(source, repo_root, template_text)
        new_text, notes = _merge_prompt(template_text, text, source, previous_text)
    except _PromptRefused as refused:
        return [], [str(refused)]
    if new_text == text:
        return [], ["still drifted after the merge"]
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(new_text.replace("\n", eol).encode("utf-8"))
    os.replace(temp, path)
    return notes, []


def sync_stored_prompts(repo_root: Path, write: bool = False) -> Dict[str, Any]:
    """
    Wave U lane U3: the stored role prompts against the team template.
    Returns what the run found: in_sync, checked (prompt files), drifted
    (files with findings as they were), repaired (files written), refused
    (files left as they were under write), ok and fail (lines to print).
    A distribution checkout carries no .agents/team — nothing to do.
    """
    result: Dict[str, Any] = {
        "in_sync": True,
        "checked": 0,
        "drifted": 0,
        "repaired": 0,
        "refused": 0,
        "ok": [],
        "fail": [],
    }
    template_path = repo_root / PROMPT_TEMPLATE
    stored_dir = repo_root / STORED_PROMPTS_DIR
    paths = sorted(stored_dir.glob("*/system_prompt.md")) if stored_dir.is_dir() else []
    if not template_path.is_file():
        if not paths:
            return result
        result.update(
            in_sync=False,
            refused=len(paths),
            fail=[
                f"Missing canonical source file: {PROMPT_TEMPLATE} "
                "(required by the stored role prompts)"
            ],
        )
        return result
    if not paths:
        return result
    template_text = template_path.read_text(encoding="utf-8")
    if RULES_HEADING not in template_text:
        result.update(
            in_sync=False,
            checked=len(paths),
            drifted=len(paths),
            fail=[f'{PROMPT_TEMPLATE} carries no "{RULES_HEADING}" section'],
        )
        return result
    result["checked"] = len(paths)
    previous_text = _previous_template(repo_root)
    for path in paths:
        name = path.relative_to(repo_root).as_posix()
        notes, findings = _sync_prompt(path, repo_root, template_text, write, previous_text)
        if findings:
            result["drifted"] += 1
            if write:
                result["refused"] += 1
            result["fail"].extend(f"{name}: {finding}" for finding in findings)
        elif notes:
            result["repaired"] += 1
            result["ok"].extend(f"{name}: {note}" for note in notes)
    result["in_sync"] = result["drifted"] == 0
    return result


def _report_stored_prompts(result: Dict[str, Any], write: bool) -> int:
    total = result["checked"]
    if not write:
        if result["in_sync"]:
            sys.stdout.write(
                f"Stored role prompts: 0 drift detected. {total} file(s) carry "
                "every template rule.\n"
            )
            return 0
        sys.stderr.write(
            f"Stored role prompts: Drift detected in {result['drifted']} file(s):\n"
        )
        for line in result["fail"]:
            sys.stderr.write(f"  [FAIL] {line}\n")
        sys.stderr.write(
            "\nRemedy: Run 'python scripts/sync_templates.py --write --prompts' "
            "to add what the template gained and to replace a line it retired.\n"
        )
        return 1
    for line in result["fail"]:
        sys.stderr.write(f"  [FAIL] {line}\n")
    if result["refused"]:
        sys.stderr.write(
            f"Stored role prompts: FAILED - {result['refused']} file(s) left as "
            f"they were, {result['repaired']} synchronized.\n"
        )
        return 1
    if result["repaired"]:
        sys.stdout.write(
            f"Stored role prompts: synchronized {result['repaired']} file(s):\n"
        )
        for line in result["ok"]:
            sys.stdout.write(f"  [OK] {line}\n")
    else:
        sys.stdout.write(
            f"Stored role prompts: {total} file(s) already carry every template rule.\n"
        )
    return 0


def run_sync(
    repo_root: Path,
    write: bool = False,
    global_dir: Optional[Path] = None,
) -> Tuple[bool, List[str]]:
    """
    Executes full synchronization pass:
      1. Byte-copy canonical sources into per-skill resources/ directories
         (init + manage, per RESOURCE_SYNC_SETS).
      2. Mirror skills/ (SKILL.md + resources/) into .agents/skills/.
      3. (Optional) Mirror skills/ into global_dir.
    """
    # A19 T3(c): the corrupt-lock pre-flight — the write lane fails CLOSED
    # before any sync (ruling h-43f7cdf00e99): zero mirrors touched AND
    # zero resource writes, instead of silently degrading to unguarded
    # mirroring on corrupt provenance. _load_lock_installed raises the same
    # error for direct sync_skill_mirroring callers (defense in depth);
    # main() turns it into the honest refusal diagnostic.
    if write:
        _load_lock_installed(repo_root)

    all_drifts: List[str] = []

    res_ok, res_drifts = sync_skill_resources(repo_root, write=write)
    all_drifts.extend(res_drifts)

    mir_ok, mir_drifts = sync_skill_mirroring(repo_root, write=write)
    all_drifts.extend(mir_drifts)

    if global_dir:
        glob_ok, glob_drifts = sync_global_skills(
            repo_root, global_dir=global_dir, write=write
        )
        all_drifts.extend(glob_drifts)

    in_sync = len(all_drifts) == 0
    return in_sync, all_drifts


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Template Injection & Skill Parity Synchronizer"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run check: verify that skill resources and mirrored skills have zero drift",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write updates: byte-copy resources/ for skills with sync-managed "
        "resources (init, manage) and mirror to .agents/skills/",
    )
    parser.add_argument(
        "--repo-root",
        type=str,
        default=None,
        help="Repository root directory (default: current working directory)",
    )
    parser.add_argument(
        "--global-skills",
        nargs="?",
        const=str(Path.home() / ".gemini" / "config" / "skills"),
        default=None,
        help="Optional path to global harness skills directory (default: ~/.gemini/config/skills) to check or update parity.",
    )
    parser.add_argument(
        "--prompts",
        action="store_true",
        help="Scope the run to the stored role prompts only: check or repair "
        ".agents/team/*/system_prompt.md against templates/team/system_prompt.md "
        "(resources and mirrors are left alone)",
    )

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = parser.parse_args(argv)

    if not args.check and not args.write:
        parser.print_help()
        sys.stderr.write("\nError: Must specify either --check or --write.\n")
        return 2

    repo_root = Path(args.repo_root).resolve() if args.repo_root else Path.cwd()
    global_dir = Path(args.global_skills).resolve() if args.global_skills else None

    # Wave U lane U3: the stored role prompts are their own concern. A run
    # that does not name them never reads or writes one.
    if args.prompts:
        return _report_stored_prompts(
            sync_stored_prompts(repo_root, write=args.write), write=args.write
        )

    try:
        in_sync, drifts = run_sync(repo_root, write=args.write, global_dir=global_dir)
    except _CorruptLockError as corrupt:
        # A19 T3(c) — J7 as amended (ruling h-43f7cdf00e99): fail closed
        # with an honest diagnostic; nothing was synced (the pre-flight
        # raised before the first write).
        sys.stderr.write(
            f"Template Synchronizer: FAILED — {corrupt} is present but "
            "cannot be read or parsed: engine provenance is unknown, so "
            "--write refuses and mirrors nothing (fail closed). Restore the "
            "lock through the engine update flow, or remove it only if this "
            "checkout is not engine-managed.\n"
        )
        return 1

    if args.write:
        # Audit §9: unrecoverable errors (missing canonical templates/skills,
        # missing embedded blocks) must yield a non-zero exit — never a
        # success message — and --write must re-verify its own result.
        fatal = [d for d in drifts if d.startswith("Missing") or d.startswith("Error")]
        # A19 T3(c): reverse drift = preserved lock-fresh mirrors — the
        # guard's intended outcome; reported (J1/J2), never counted as
        # fixed or as unresolved.
        reverse = [d for d in drifts if d.startswith("Reverse drift")]
        fixed = [d for d in drifts if d not in fatal and d not in reverse]

        unresolved: List[str] = []
        if fixed and not fatal:
            recheck_ok, recheck_drifts = run_sync(
                repo_root, write=False, global_dir=global_dir
            )
            # A19 T3(c): the recheck runs the UNGUARDED check pass — a
            # preserved lock-fresh mirror still reads as raw drift there.
            # It is the intended outcome, so filter by the same freshness
            # proof the write pass used (not a failure).
            preserved = _lock_fresh_mirrors(repo_root)
            unresolved = [
                d for d in recheck_drifts if not any(m in d for m in preserved)
            ]

        if fatal or unresolved:
            for d in fatal:
                sys.stderr.write(f"  [FAIL] {d}\n")
            for d in unresolved:
                sys.stderr.write(f"  [FAIL] unresolved after --write: {d}\n")
            sys.stderr.write(
                "Template Synchronizer: FAILED — unrecoverable errors remain; "
                "synchronization is not clean.\n"
            )
            return 1

        if fixed:
            sys.stdout.write(f"Template Synchronizer: Successfully synchronized {len(fixed)} item(s):\n")
            for d in fixed:
                sys.stdout.write(f"  [OK] {d}\n")
        if reverse:
            sys.stdout.write(
                f"Template Synchronizer: preserved {len(reverse)} lock-fresh mirror "
                "item(s) — reverse drift (engine copy newer than root canonical; "
                "NOT mirrored; reconcile root via the engine update flow):\n"
            )
            for d in reverse:
                sys.stdout.write(f"  [KEPT] {d}\n")
        if not fixed and not reverse:
            sys.stdout.write("Template Synchronizer: All templates and mirrored skills are already up to date.\n")
        return 0

    if args.check:
        if in_sync:
            sys.stdout.write("Template Synchronizer: 0 drift detected. Canonical templates and skills are in full parity.\n")
            return 0
        else:
            sys.stderr.write(f"Template Synchronizer: Drift detected in {len(drifts)} item(s):\n")
            for d in drifts:
                sys.stderr.write(f"  [FAIL] {d}\n")
            sys.stderr.write("\nRemedy: Run 'python scripts/sync_templates.py --write' to synchronize templates.\n")
            return 1


    return 0


if __name__ == "__main__":
    sys.exit(main())
