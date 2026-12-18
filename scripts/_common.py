#!/usr/bin/env python3
"""
Shared helpers for the scripts/ automation utilities (ADR #22).

Single source of truth for the small Wave E helpers that were previously
duplicated per script (``_error_envelope`` in 7 copies, ``_utc_now_iso`` in
the update engine plus 3 inline copies in the report engine). Consumers
import it through the mirror try/except pattern:

    try:  # package-style import (tests: from scripts.<name> import ...)
        from scripts._common import _error_envelope
    except ImportError:  # direct script execution: python scripts/<name>.py
        from _common import _error_envelope

Delivery contract (ADR #22): ``scripts/_common.py`` is a registered manifest
component and every script that imports it declares
``requires: ["scripts/_common.py"]`` — a subset deployment that selects the
script must select the helper module too. There is deliberately NO local
fallback definition: if ``_common`` is absent the ImportError propagates at
import time (honest fail-fast) instead of silently reviving a drifted copy.

Presentation-only contract: these helpers never alter decisions, refusal
payloads, exit codes, or rc semantics.

Zero-dependency: Python 3.10+ standard library only.
"""

from __future__ import annotations

import contextlib
import datetime
import os
from pathlib import Path
import sys
from typing import Any, Dict, Optional, Union


# ---------------------------------------------------------------------------
# Host-harness detection — SINGLE SOURCE OF TRUTH (ADR #22).
#
# Consumed by scripts/inspect_meta_project.py AND scripts/verify_identity.py.
# verify_identity.py used to carry a stale second copy of this table
# (HARNESS_ENV_MAP with ZCODE_AGENT / CLAUDE_CODE / CODEX_AGENT markers and
# its own detect_host_harness) which returned None in a real ZCode session,
# so its "--actor Host harness mismatch" warning could never fire there.
#
# Mini-tail 2026-11-22 (host-detect false positive, found live on a REAL
# ZCode desktop session):
# 1. The zcode signature now leads with the REAL session markers
#    (ZCODE_PROJECT_DIR, ZCODE_SESSION_ID — set by every real ZCode session);
#    ZCODE_AGENT/ZCODE_WORKSPACE stay as legacy fallback (real sessions never
#    set them, so the old signature never matched).
# 2. zcode is ordered BEFORE claude-code: the ZCode desktop bridges
#    Claude-compatible variables (CLAUDE_PROJECT_DIR, CLAUDE_SESSION_ID) INTO
#    its own sessions, so a bridge-equipped zcode session previously matched
#    the claude-code signature first. A genuine claude-code session has
#    claude vars WITHOUT ZCODE_* — zcode-first resolves the overlap correctly
#    in both worlds.
# 3. CODEX_HOME is removed from the codex signature: it is machine-scoped
#    (set by a user-level Codex installation and leaking into ANY harness),
#    not session evidence. Lane D (defect 11, plan 2026-12-16): codex-rs
#    injects CODEX_SESSION_ID and CODEX_THREAD_ID into every session
#    (inject_session_env, shell_environment.rs) — session-scoped evidence,
#    so they lead the signature; CODEX_AGENT stays as the fallback, the way
#    the ZCode legacy markers do.
# 4. antigravity/cursor table audited for the same machine-scoped defect:
#    ANTIGRAVITY_APP_DATA_DIR is machine-scoped by nature but no live
#    evidence of foreign-session leakage exists; flagged in the lane report,
#    left unchanged pending evidence. Cursor variables are session/agent
#    scoped — clean.
HOST_HARNESS_SIGNATURES: list[tuple[str, tuple[str, ...]]] = [
    ("antigravity", ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_APP_DATA_DIR", "AGY_BROWSER_WS_URL")),
    ("zcode", ("ZCODE_PROJECT_DIR", "ZCODE_SESSION_ID", "ZCODE_AGENT", "ZCODE_WORKSPACE")),
    ("cursor", ("CURSOR_AGENT", "CURSOR_TRACE", "CURSOR_VERSION")),
    ("claude-code", ("CLAUDE_CODE", "CLAUDE_PROJECT_DIR")),
    ("codex", ("CODEX_SESSION_ID", "CODEX_THREAD_ID", "CODEX_AGENT")),
]


def detect_host_harness(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Deterministically detect host execution harness from environment variables.

    Signatures use SESSION-scoped variables only (machine-scoped variables
    leak across harnesses and cannot attest a session — see the
    HOST_HARNESS_SIGNATURES comment for the 2026-11-22 mini-tail).

    Checked signatures:
    - Antigravity: ANTIGRAVITY_AGENT, ANTIGRAVITY_APP_DATA_DIR, AGY_BROWSER_WS_URL
    - ZCode: ZCODE_PROJECT_DIR, ZCODE_SESSION_ID (+ legacy ZCODE_AGENT, ZCODE_WORKSPACE)
    - Cursor: CURSOR_AGENT, CURSOR_TRACE, CURSOR_VERSION
    - Claude Code: CLAUDE_CODE, CLAUDE_PROJECT_DIR
    - Codex: CODEX_SESSION_ID, CODEX_THREAD_ID (session-scoped, codex-rs
      inject_session_env); CODEX_AGENT fallback (CODEX_HOME removed —
      machine-scoped)

    Returns canonical harness id (e.g. 'antigravity', 'zcode') or None.
    """
    target_env = os.environ if env is None else env
    for harness, env_vars in HOST_HARNESS_SIGNATURES:
        if any(target_env.get(var) for var in env_vars):
            return harness
    return None


# ---------------------------------------------------------------------------
# Scenario validation tables — SINGLE SOURCE OF TRUTH.
#
# The six canonical scenario tables (profiles, deployment modes,
# collaboration models, verification policies, delegation levels, subagent
# policies). They used to be defined twice — in scripts/verify_identity.py
# AND scripts/_report_models.py — a latent drift exactly like the stale
# second host-harness table Wave J had to remove (see above). IMPORT them;
# never redefine a second copy:

VALID_SCENARIO_PROFILES = {
    "active_development",
    "maintenance",
    "research",
    "audit",
    "documentation",
}
VALID_DEPLOYMENT_MODES = {"shared_repo", "local_overlay", "hybrid"}
VALID_COLLABORATION_MODELS = {"solo", "duo", "triad", "quad", "specialized_swarm"}
VALID_VERIFICATION_POLICIES = {
    "self_check",
    "duo_peer_review",
    "strict_independent",
}
VALID_DELEGATION_LEVELS = {"strictly_manual", "controlled", "autonomous"}

# Owner decision 2026-11-30 (GitHub issue #3): transient subagents are a
# project-level opt-in declared once in the scenario block and a role-private
# tool afterwards. Fail-closed: absent key / explicit null = not declared =
# disabled.
VALID_SUBAGENT_POLICIES = ("enabled", "disabled")

# Owner decision 2026-12-01: the handoff relay skill is opt-in per project.
# Fail-closed: absent key / explicit null = not declared = disabled.
VALID_HANDOFF_RELAY_POLICIES = ("enabled", "disabled")

# Wave J: dispatcher runtime binding per installation (registry block
# `installations.<id>.orchestration`). Wave S moved it here because the init
# report recommends the same value (`recommendations_for_manage.dispatcher_binding`).
# IMPORT it; never redefine a second copy.
VALID_DISPATCHER_BINDINGS = ("standalone", "orchestrator-hosted")

# Wave U: interaction mode of an installation — the registry block
# `installations.<id>.orchestration.interaction_mode`, the init-report
# recommendation of the same name and the launch echo of a manage report.
# Fail-closed: an absent key = not declared = route. IMPORT it; never
# redefine a second copy.
VALID_INTERACTION_MODES = ("route", "chain")

# Ledger stage 2 (2026-12-10): the role that writes an Assignment into
# tasks.md (scripts/record_step.py) is the role an escalation addresses
# (scripts/handoff_channel.py). IMPORT it; never redefine a second copy.
DISPATCHER_ROLE_ID = "agent-intake-dispatcher"


def _error_envelope(
    code: str,
    file: str,
    reason: str,
    expected: str,
    actual: str,
    next_step: str,
) -> str:
    """Uniform Wave E error envelope (presentation ONLY).

    Returns the canonical leading line of a failure block:
        [CODE] <file>: <reason> | expected: <X> | actual: <Y> | next: <step>
    The envelope never alters gate/resolution/compaction/update/report
    decisions, refusal payloads, exit codes, or rc semantics — it wraps the
    existing structured refusals, which keep their full content on the
    following lines."""
    return (
        f"[{code}] {file}: {reason} | expected: {expected} | "
        f"actual: {actual} | next: {next_step}"
    )


def _utc_now_iso() -> str:
    """Canonical UTC timestamp used by reports, journals, and locks."""
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _local_now_hm() -> str:
    """Author stamp of a ledger row: local time ``YYYY-MM-DD HH:MM``.

    One clock for every tool that writes ``tasks.md`` (ADR #22 single
    source): the step and Assignment rows of ``record_step.py``, and the
    probe, evidence, fix and closure rows of ``triage_incident.py``. Ledger
    engine polish II (2026-12-13): local, because the ledger reads on the
    clock of its authors - the step rows, the Assignment rows, the telemetry
    rows and the observation dates were always local, and two clocks in one
    file made the order of events lie (an evidence note stamped in UTC read
    as if it had been written before the step that had ordered its
    recording). Rows the triage tool wrote before that date keep their UTC
    stamps: nothing re-stamps a written row.
    Machine time stays UTC where the format says so - ``_utc_now_iso``, the
    ``mtime_utc`` of an artifact clause, the ``created_at`` of a packet.
    """
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------------------
# Ledger file lock — SINGLE SOURCE OF TRUTH (Lane A, Assignment 12, defect 02;
# ADR #22 delivery contract: registered manifest component, consumers import
# through the mirror try/except pattern, no local fallback copies).
#
# One implementation for every writer of the shared ledger files
# (observations.md, tasks.md, the archive files): record_obs.py,
# record_step.py, triage_incident.py, compact_memory.py. The private copies
# and their unlink-after-release were the defect: a waiter could hold the
# deleted lock file open while the next creator made a new one under the
# same name — two independent locks, lost records (the auditor's Linux
# stress: 200/300 records survived; the same code with the unlink disabled:
# 300/300).
#
# Declared semantics:
# - Windows msvcrt.locking: a BLOCKING acquisition WAITS until it gets the
#   lock — a retry loop on LK_NBLCK with a short, slightly jittered sleep
#   (50-100 ms) and one generous deadline (_LOCK_WAIT_DEADLINE_SECONDS,
#   120 s), after which the last contention OSError propagates fail-closed.
#   Rework round 1, item 1 (Assignment 12, packet h-e8ab85950f96): the
#   previous Windows semantics (LK_LOCK, 10 retries at 1 s, then OSError
#   [Errno 36] "Resource deadlock avoided") killed a writer of six under
#   the 6x50 stress with records unwritten — 250 of 300 before the fix.
#   A NON-BLOCKING acquisition raises OSError at once on both platforms.
# - POSIX fcntl.flock (LOCK_EX) is unchanged: blocking waits, non-blocking
#   raises at once.
# - A lock file that cannot be created or acquired fails closed: the OSError
#   propagates, nothing is written.
# - The lock file is NEVER removed after release — it stays on disk, outside
#   the Git index (*.lock is ignored in this repository; user repositories
#   are covered by the scaffold block). A stale lock file without a holder
#   is acquired like any other; a lock whose holder died is released by the
#   OS with the process.
# - Exclusivity holds against the writers of this protocol. An external
#   actor deleting the lock file mid-hold defeats a name-based advisory
#   lock — no writer ever does, and none may start.
# ---------------------------------------------------------------------------


# The single generous deadline of a BLOCKING Windows acquisition, in seconds
# (rework round 1, item 1). A module constant because the public signature
# of file_lock is locked to {target, blocking} by the protocol tests — the
# deadline test patches this constant instead of passing an argument.
_LOCK_WAIT_DEADLINE_SECONDS = 120.0


@contextlib.contextmanager
def file_lock(
    target: Union[str, os.PathLike[str], Any],
    blocking: bool = True,
):
    """Cross-platform file locking context manager (Windows msvcrt / Unix fcntl).
    Accepts an open file object or a Path/str path.

    The lock file is never unlinked after release (Lane A, defect 02): it
    stays on disk as the single name every writer of the ledger serialises
    on. If acquisition itself fails, the lock file is left untouched (another
    holder owns it). See the section comment above for the declared
    semantics."""
    opened_here = False
    if isinstance(target, (str, os.PathLike)):
        p = Path(target)
        p.parent.mkdir(parents=True, exist_ok=True)
        f = open(p, "a+b")
        opened_here = True
    else:
        f = target

    fd = f.fileno()

    if sys.platform == "win32":
        import msvcrt
        import random
        import time

        f.seek(0)
        if blocking:
            # A blocking acquisition waits until it gets the lock: retry
            # loop on LK_NBLCK with a short, slightly jittered sleep and
            # one generous deadline; after it the last contention OSError
            # propagates (fail closed, nothing written). See the section
            # comment above for the declared semantics.
            deadline = time.monotonic() + _LOCK_WAIT_DEADLINE_SECONDS
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05 + random.random() * 0.05)
        else:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        try:
            yield f
        finally:
            f.seek(0)
            try:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            finally:
                if opened_here:
                    f.close()
    else:
        import fcntl

        mode = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, mode)
        try:
            yield f
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                if opened_here:
                    f.close()
