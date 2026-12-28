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


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 13:10] **Assignment 37:** Assignment 37: A35 landing wave - rebuild gh-pages landing from held preview redesign af24bf0 + re-add A34 12-skill/import-attic section + incorporate external review (positioning hero, scenario table, plain-language skill cards, quickstart honesty REFUSED_* notes, Write-Policy clarify, [ID] placeholder, philosophy section, 10-section structure, mobile-nav + hero-spacing + title-localization fixes, MP-vs-MPC differentiation); publish via A25 flow; gates + battery + guardian H11
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 13:24] Step 171: A35 landing wave - rebuild gh-pages landing from held preview af24bf0 + A34 12-skill content + external review incorporation (hero value prop, scenarios table, philosophy + MP/MPC, quickstart honesty REFUSED_* notes, write-policy note, [ID] placeholder, compat honesty, harvest spotlight, 12 plain-language cards); dev 4595c7a + gh-pages 6bdfcfa blob-identity EXACT; live served bytes == blob EXACT; battery 16/16 @388.55s (first launch misfire corrected, disclosed); gates 117/248 CLEAN; tally 788; digest unchanged d6f7c8e2; pixel leg desktop RU / mobile+menu / desktop EN; H11 sent

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 15:29] **Assignment 38:** Assignment 38: A36 release wave - v1.5.0 (operator word «делай новый релиз»): version bump 1.4.2->1.5.0 across manifests/pins (dev + main pair), gates + battery, conventional commit + annotated tag v1.5.0 + GitHub Release with notes (A31-A35 waves) + zip asset per A31 precedent, guardian H12, closeout
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 15:52] Step 172: A36 release wave - v1.5.0: version bump across four manifests + integrity pin 1.4.2->1.5.0 (Red-Zone, 1-line sanction) + annotated tag v1.5.0 + GitHub Release + zip asset from main fceb9e0; dev cbd8d07; digest continuity d6f7c8e2 EXACT -> 49ed7f56 (86 files) two-sided; battery run1 pin flip -> isolated 6/6 -> run2 16/16 @450.20s clean; gates 117/248 CLEAN; tally 788; CI 52259943336 no-op; H12 sent

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 15:53] **Assignment 39:** Assignment 39: A37 architecture wave - auditor W1-W4: W1 unified adapter install (global JS plugin = OpenCode canonical scheme; init-attic deploys local runtime + registers trust; duplicate-adapter detection + managed migration), W2 session-isolation gap-analysis (per-event attic-root; sessionID+atticRoot state; access re-check on model/dir change; no shared memory between attics; injection-stop on exit with history warning), W3 unified diagnostics (verify/inspect/init/update same installation view; Overall READY only with full-chain evidence; NOT_CHECKED honesty), W4 four-parameter versioning (product_version/build_id/adapter_api_version/workspace_schema_version); TDD-first per item
  - plan: n/a
  - mode: route
  - status: closed — 4 of 4 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-28 16:02] Step 173: A37 implementation wave - auditor W2/W1/W3 packets (h-69a57e40a79a / h-92e5680c4b51 / h-0a8df5ee2ba2), order W2->W1->W3, TDD-first per item
  - goal: Land W2 session-isolation e2e pins, W1 duplicate-adapter detection + consent-gated migration + global-first docs, W3 unified installation diagnostics with NOT_CHECKED honesty; gates = isolated modules + full battery (17) + walk 118
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: W2: read plugin.js session maps + test_trust_migration.py e2e harness, write RED pins (a)-(g), fix fail-closed only on genuine gap; executor: dev-lead
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 16:10] Step 174: A37-W4 increment - four-parameter versioning contract (product_version/build_id/adapter_api_version/workspace_schema_version additive in four manifests; check_package versioning block; update_attic fail-closed REFUSED_INCOMPATIBLE_PACKAGE gate at 4 source sites; tests 5 RED->GREEN); dev f3fddc0 + main 86c41db (CI-completed pair, blob-equality verified); digest 49ed7f56 EXACT -> 6ce78aaf (86); battery 17/17 @457.91s; gates 118/249; H13 sent; W1-W3 routed to dev-lead (route topology restored)
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-28 17:01] Step 175: A37 implementation wave closeout - W2/W1/W3 landed TDD-first, gates green at final HEAD 6b2f8db
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 17:22] Step 176: A37 wave closeout - auditor W1-W3 integrated and published (dev d2bf92f + main 8de04e7 complete pair; CI true no-op 52274349634; digest 6ce78aaf EXACT -> 63f68885 87 files; battery 20/20 dispatcher + dev-lead; gates walk 122 / tracked 253; tally 827 EXACT 20 modules); route topology verified (dev-lead RESULT acked); H14 sent

---

## Delegated Subtasks and Blockers
- None.
