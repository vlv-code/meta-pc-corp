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


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 10:52] **Assignment 35:** Assignment 35: A33 bridge skill-load classification wave - P0-1 mutation intent off bare-resources (tool_name/action semantics or patch payload; skill-load/read/question = READ with model-access + endpoint checks preserved), P0-2 regression tests via permission.evaluate, P0-3 audit other non-file OpenCode tools, P0-4 native OpenCode constraints preserved, P0-5 docs; TDD RED first
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 11:41] Step 169: A33 bridge skill-load classification wave - field report 2 (skill loads denied by write-gate on bare resources) -> TDD P0-1..P0-5; dev b57eda9 + main 54b43df; battery flip-history 3x transient + clean run4 15/15; gates 113/244; tally 776; digest c4690511; CI 52225712702 no-op; H9 sent

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 12:06] **Assignment 36:** Assignment 36: A34 import-apply wave - apply operator patch pair (dev 0cb62ca / main aed5183 bases) reconciled with A33: bridge.py hunk EXCLUDED (patch variant would fail-open unknown+resources and drop 2 skill names); landing bundle HELD as preview (operator choice); TDD pins for A32/A33 surfaces re-verified
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 12:39] Step 170: A34 import-apply wave - operator patch pair (dev 0cb62ca / main aed5183 bases) + landing HELD as preview (operator choice); bridge hunk EXCLUDED -> NON_WRITE_PAYLOAD reconciliation (A33/H9 posture preserved, 28/28 pins); dev fb19c79 + main a1829a9; battery run1 flip = commit-ordering artifact (pinned inventory vs uncommitted HEAD) -> run2 16/16 clean; gates 117/248; tally 788; digest d6f7c8e2 two-sided; CI 52232803617 no-op; H10 sent

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 13:10] **Assignment 37:** Assignment 37: A35 landing wave - rebuild gh-pages landing from held preview redesign af24bf0 + re-add A34 12-skill/import-attic section + incorporate external review (positioning hero, scenario table, plain-language skill cards, quickstart honesty REFUSED_* notes, Write-Policy clarify, [ID] placeholder, philosophy section, 10-section structure, mobile-nav + hero-spacing + title-localization fixes, MP-vs-MPC differentiation); publish via A25 flow; gates + battery + guardian H11
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 13:24] Step 171: A35 landing wave - rebuild gh-pages landing from held preview af24bf0 + A34 12-skill content + external review incorporation (hero value prop, scenarios table, philosophy + MP/MPC, quickstart honesty REFUSED_* notes, write-policy note, [ID] placeholder, compat honesty, harvest spotlight, 12 plain-language cards); dev 4595c7a + gh-pages 6bdfcfa blob-identity EXACT; live served bytes == blob EXACT; battery 16/16 @388.55s (first launch misfire corrected, disclosed); gates 117/248 CLEAN; tally 788; digest unchanged d6f7c8e2; pixel leg desktop RU / mobile+menu / desktop EN; H11 sent

---

## Delegated Subtasks and Blockers
- None.
