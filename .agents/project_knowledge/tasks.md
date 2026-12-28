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


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 17:51] **Assignment 40:** Assignment 40: A38 micro-wave - operator-sanctioned gated items: (1) re-pin _diag.py into EXPECTED_MANAGED_SCRIPTS floor (H14/I2) TDD-first; (2) trust-registry orphan cleanup (221 keys, root-absent only, backup-first, A30 precedent); gates+battery+pair+push+H15+closeout
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 18:16] Step 177: A38 micro-wave closeout

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 18:55] **Assignment 41:** A39 CI privacy-gate wave - operator-sanctioned CI-port (menu pick): add privacy gates (product walk + repo tracked) to sync-dist.yml as a fail-closed step before the mirror push; battery already CI-automated (verified 21/21 @37.85s in run 52279702507); Red-Zone .github/workflows/** sanctioned by the menu pick; local CI-context simulation + non-vacuity probe first, then push + first-run monitoring + guardian H16
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 19:05] Step 178: A39 CI privacy-gate wave closeout

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 19:19] **Assignment 42:** A40 micro-wave - operator word «делай» on the A39-closeout HELD list, TWO actionable items: (1) action-version bump in sync-dist.yml (checkout@v4->v7, setup-python@v5->v7; latest majors verified via gh api: v7.0.1/v7.1.0, patch-level release notes, no breaking changes to used inputs; kills the Node-20 deprecation notice; Red-Zone sanctioned by «делай»); (2) %TEMP% residual cleanup (411+ wave artifacts; retention: registry backup + digest script; inventory-first, counts disclosed; host-state, no repo commit carries it); then live-run verification + H17 + closeout. NOT taken: hive E3 (still needs scope), preview bundle, sibling landing
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 19:38] Step 179: A40 CI-hygiene micro-wave closeout

---

## Delegated Subtasks and Blockers
- None.
