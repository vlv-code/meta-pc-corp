# Current and Active Project Tasks

Coordination registry for tasks and progress between agents and the user.
Before starting work, every agent MUST review the active task list and, if necessary, log subtasks with their authorship.

---

## Team Task Management Rules
1. **Authorship and Timestamp Logging:** Every task and subtask is logged with qualified actor attribution in the format:
   `- [ ] [<actor_id> @ YYYY-MM-DD HH:MM] Task description`
2. **Delegation (Out-of-Scope Handoff):** If a subtask exceeds the current agent's boundaries, it is logged in "Delegated Subtasks" with explicit sender and recipient actors (`[<from_actor_id> -> <to_actor_id> @ YYYY-MM-DD HH:MM]`).
3. **Step Completion:** Upon completing a task, change the status to `- [x]` and optionally append a 1-line summary result.
4. **Sanctity of Other Agents' Notes:** Agents are prohibited from deleting or modifying entries written by others. Editing is restricted to own entries (status, details). Upon finding an error in another agent's note, present the conflict description with arguments to the user.
5. **Checkpoint (pause/handoff):** An in-flight or handed-over task is marked `- [>]` and carries a compact checkpoint block (goal / decided / done: verified facts with links / open / next: single next step + executor). Update the checkpoint at milestones. On completion it collapses to `- [x]` (details go to telemetry/observations per DoD, not into this file). Context recovery (`ground-meta-project`) resumes from the last `- [>]` entry.
6. **Epistemic Triage (Probe vs Fix):** Do NOT commit unverified diagnoses or speculative `FIX` tasks. Record investigative hypotheses as `- [?] PROBE:` items and promote them to `- [ ] FIX:` ONLY after attaching verified `evidence:` via `scripts/triage_incident.py`; a probe whose evidence confirms a fact rather than a defect is closed in place by `close-probe`:
   ```markdown
   - [?] PROBE: [<actor_id> @ <date>] Hypothesis statement + 1-step discriminator
   - [x] PROBE: [<actor_id> @ <date>] evidence: <command output/path/artifact>
   - [ ] FIX: [<actor_id> @ <date>] Verified fix target (promoted from PROBE)
   - [x] PROBE: [<actor_id> @ <date>] A confirmed fact, not a defect (closed in place by `close-probe`)
     - closure [<actor_id> @ <date>]: conclusion=<what the evidence confirmed> | evidence_ref=<command output/path> | sha256=<digest the recorded evidence holds>
   ```
7. **Assignments (large changes):** The intake dispatcher opens one Assignment per large change (`python scripts/record_step.py --actor-id <dispatcher_actor_id> --assignment-open --title "<text>" [--plan <path|url>] [--mode route|chain]`) and closes it with `--assignment-close <N> --summary "<text>"` only after every task under it is closed. The Assignment row is marked `**Assignment N:**` and carries `plan:`, `mode:` (route|chain; written only by the intake dispatcher) and `status:` (recounted on every write; `--assignment-recount` on demand). Role task rows stand at column 0 under it (never a heading, never nested). Compaction keeps the newest three closed Assignments and everything open.

---

## Active Objective
- **Task:** Stabilize the two-layer restructure (wrapper at root + product subproject), then drive the product v1.1 P0 hardening wave — deterministic recall, fail-closed access profiles, cross-process locking.
- **Initiator:** User (operator) / init-agent (ZCode `zc-main`)
- **Start Date:** 2026-12-17

---

## Execution Plan and Checklist
> [!NOTE]
> Earlier completed tasks archived in `.agents/project_knowledge/archive/tasks_archive.md`.




- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-24 11:33] **Assignment 23:** Wave E2+E1-remainder (v1.3 backlog, Publication and Support) - compatibility matrix, live hooks runs, lifecycle sim; operator word granted 2026-12-24
  - plan: n/a
  - mode: route
  - status: closed — 2 of 2 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-github-steward @ 2026-12-24 11:35] Step 154: A23 steward wave: E2+E1-remainder (compatibility matrix, live hooks runs on TEMP attic, clean-root lifecycle sim, fetch-by-address) — operator word «го всё одним прогоном» 2026-12-24
  - goal: zero-product-code docs+README+sims; baseline walk 96/tracked 227; battery 12/12 tally 710; zero commits; RESULT to dispatcher inbox (no doorbell — dead session)
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: RESULT packet after battery+gates; dispatcher cross-check follows
- [x] [meta-pc-corp::zcode::zc-main::agent-github-steward @ 2026-12-24 11:49] Step 155: A23 steward wave COMPLETE — RESULT h-691506cc974f sent to dispatcher inbox

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-24 12:44] **Assignment 24:** v1.4 auditor-findings wave - HANDOFF.ru.md items 1-7 + review_checks.py folding into canonical modules; operator word granted 2026-12-24
  - plan: n/a
  - mode: route
  - status: closed — 2 of 2 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-24 12:46] Step 156: A24 wave v1.4: auditor findings #1-#7 + review_checks.py folding — step1 (#1/#2/#3), step2 (#4/#6a/b/c/#7), step3 (#5 CI SHA-pin); TDD per finding RED-at-origin eae8bd2 -> fix -> GREEN
  - goal: A24: fold the auditor 7 tests/14 checks into canonical modules (mapping declared in RESULT); fix #1 hive stale permission (single push-URL-aware recipient resolver, plan+recheck), #2 empty identity (line-based parsing, UNRESOLVED on empty template), #3 recall author selection (install/type/number triple everywhere), #4 REFUSED_STALE_CHECK under lock, #6a single delivery composition, #6b required-source pre-plan check, #6c restore base --target, #7 record-experience SKILL.md status branches + README path, #5 CI single immutable SHA (operator-sanctioned, citations in-comment + step row) + g1-pin evolution; acceptance = their 7 tests green vs fixed tree + battery 12/12; gates walk 97 / tracked 228 EXACT; tally grows from 710 — honest report; zero commits; scratch zz-a24-*; auditor files READ-ONLY outside repo
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: read HANDOFF.ru.md + review_checks.py; baseline gates + battery; fold step-1 tests -> RED
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-24 14:02] Step 157: A24 wave-end dev-side: all 7 findings + folding complete and verified; awaiting dispatcher cross-check / guardian verdict / commit-word

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 09:15] **Assignment 25:** Docs+landing wave: v1.4 doc-sync + muted one-page site (gh-pages) + CI run #7
  - plan: n/a
  - mode: route
  - status: closed — 0 of 0 tasks closed

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 09:53] **Assignment 26:** Release v1.3.1: annotated tag + GitHub Release (no version bump - contract pin)
  - plan: n/a
  - mode: route
  - status: closed — 0 of 0 tasks closed

---

## Delegated Subtasks and Blockers
- None.
