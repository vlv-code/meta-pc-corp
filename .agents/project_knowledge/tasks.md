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

- [ ] [meta-pc-corp::zcode::zc-main::init-agent @ 2026-12-17 23:50] Step 6 (upstream, meta-project repo): land the import-shadowing fix in framework source (all 8 sites bare-import-first or spec_from_file_location) + regression test with a mock repo whose scripts/ is a regular package; then plugin update makes the cache hotfix moot
- [ ] [meta-pc-corp::zcode::zc-main::init-agent @ 2026-12-17 23:50] Step 7 (product P0 §1): `meta-pc-corp/scripts/recall.py` — deterministic recall across tools/knowledge/experience/workflows
- [ ] [meta-pc-corp::zcode::zc-main::init-agent @ 2026-12-17 23:50] Step 8 (product P0 §2): fail-closed `corp-strict` / `corp-managed` access profiles (replace wildcard defaults)
- [ ] [meta-pc-corp::zcode::zc-main::init-agent @ 2026-12-17 23:50] Step 9 (product P0 §3): cross-process `attic_lock()` in product `_common.py` + concurrent-writers stress test
- [ ] [meta-pc-corp::zcode::zc-main::init-agent @ 2026-12-17 23:50] Step 10: verify live harness distribution — root marketplace forward (`claude plugin marketplace add .`) and subdirectory installs for Antigravity/Gemini


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-23 13:19] **Assignment 17:** Wave D P1 quality — D1 recall crowding-out + RU morphology, D2 status surfaces (operator «всё в работу»)
  - plan: n/a
  - mode: route
  - status: closed — 4 of 4 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 13:22] Step 135: A17 probe re-verification: full backlog Волна D read + reproduce EVERY D1/D2 fact at current HEAD (0ac2682 / product == 1f340c0)
  - goal: A17 wave D P1 quality: D1 recall crowding-out + RU morphology · D2 status surfaces — TDD RED-first, probe-first fact re-verification, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: probe re-verification -> D1 RED/GREEN -> D2 RED/GREEN -> doc-sync + wave-end RESULT
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 13:22] Step 136: A17 probe re-verification: full backlog Волна D read + reproduce EVERY D1/D2 fact at current HEAD (0ac2682 / product == 1f340c0)
  - goal: A17 wave D P1 quality: D1 recall crowding-out + RU morphology · D2 status surfaces — TDD RED-first, probe-first fact re-verification, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: probe re-verification -> D1 RED/GREEN -> D2 RED/GREEN -> doc-sync + wave-end RESULT
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 13:30] Step 137: A17 doc-sync + wave-end: backlog СТАТУС A17 block + D1/D2 fact-line FIXED annotations + §1 item-1 (D1-channel) closure + A18 cross-ref; final battery + gates; wave-end RESULT
  - goal: A17 wave D P1 quality: doc-sync + wave-end package (probe verdict: all facts FIXED+PINNED, zero product changes)
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: backlog doc-sync -> wave-end battery+gates -> RESULT -> done row
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 13:35] Step 138: A17 wave D P1 COMPLETE — probe-first verdict: ALL D1/D2 auditor facts FIXED+PINNED at HEAD (zero residuals, zero product-code changes); doc-sync landed; battery 12/12 tally 690; gates byte-identical

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-23 13:19] **Assignment 18:** Design adjudication prep — H1/H2 + skill placement + CI architecture + H4 prerequisite (read-only, operator «всё в работу»)
  - plan: n/a
  - mode: route
  - status: closed — 0 of 0 tasks closed

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-23 14:20] **Assignment 19:** A18 execution — T3(c) provenance-aware --write guard + T1.2(b) dirt-aware warning (operator «делай»)
  - plan: n/a
  - mode: route
  - status: closed — 6 of 6 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 14:27] Step 139: A19 T3(c) RED — reproduce the mirror-rollback hazard (fixture + live census)
  - goal: A19: execute A18 rulings — T3(c) provenance-aware --write guard (wrapper, documented deviation) + T1.2(b) tracked dirt-aware warning (product), TDD RED-first, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: T3(c) GREEN — provenance guard in sync_templates.py
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 14:32] Step 140: A19 T3(c) GREEN — provenance-aware --write guard in sync_templates.py (documented wrapper deviation)
  - goal: A19: execute A18 rulings — T3(c) provenance-aware --write guard + T1.2(b) tracked dirt-aware warning, TDD RED-first, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: T1.2(b) RED — dirt-warning test family in test_common_and_privacy.py
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 14:37] Step 141: A19 T1.2(b) RED — dirt-warning test family (7 tests; 5 expected FAIL at BASE)
  - goal: A19: execute A18 rulings — T3(c) provenance-aware --write guard + T1.2(b) tracked dirt-aware warning, TDD RED-first, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: T1.2(b) GREEN — _count_dirty_tracked + dirty_tracked_files JSON key
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 14:38] Step 142: A19 T1.2(b) GREEN — dirt-aware warning in tracked mode (check_privacy.py dirty_tracked_files)
  - goal: A19: execute A18 rulings — T3(c) provenance-aware --write guard + T1.2(b) tracked dirt-aware warning, TDD RED-first, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: wave-end: battery + gates + deviation closeout + RESULT
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 14:40] Step 143: A19 wave-end — battery #2 + tally + RESULT packet send + telemetry alignment + done-row
  - goal: A19: execute A18 rulings — T3(c) provenance-aware --write guard + T1.2(b) tracked dirt-aware warning, TDD RED-first, zero commits
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: fill RESULT TODOs from battery #2, send RESULT + doorbell, record_step --done --assignment 19
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 14:43] Step 144: A19 COMPLETE — A18 ruling execution: T3(c) provenance-aware --write guard + T1.2(b) tracked dirt-aware warning

- [>] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-23 17:02] **Assignment 20:** H4 landing wave — strict name-push denial (T5 prereq set (i)+(ii)+(iii), size M)
  - plan: n/a
  - mode: route
  - status: open — 0 of 1 tasks closed
- [>] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-23 17:03] Step 145: A20 re-verify — T5 mechanism map at HEAD 6ce478e (check_access push branch + tokenizer stack + pin inventory) + baseline battery
  - goal: A20: H4 strict name-push denial — full T5 prereq set (i)+(ii)+(iii), FP-impact ZERO landing gate, pin edits sanction-routed, zero commits from dev
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: RED: strict simulation breaking the 3 pin shapes + P09 artifact reproduction

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-23 17:07] (C49 CI ACTIVATION — operator «делаем» on the CI-remote-decision item + the upstream-pattern directive «Там льется все в дев. А из дева ci скрипт отсеивает лишнее и зеркалирует в main»): sync-dist.yml adapted INERT→ACTIVATED to the upstream dev→main topology (F1-a2 main+dist-alongside SUPERSEDED — workflow header + architecture.md row + weak_spots §3 bullet updated); origin added = github.com/vlv-code/meta-pc-corp (pre-existing PUBLIC; main = dist mirror ad3f680 UNTOUCHED — NO force-push); publication = `git push origin main:dev` (new remote dev branch, full tree; local work branch stays main pending a separate rename decision). Product legs KEPT: F2-b dist set (meta-pc-corp minus docs/+tests/), F2 battery on FULL pinned rev, X1 LF binding; the no-remote PENDING guard REMOVED (dead code post-activation). Placement ruling (canonical = harness/CLI/shell installation; project-local = optional second scenario) codified in weak_spots L18 — rides this commit. Red-Zone workflow contact: pre-authorized class (h-def9be0a1ba9) + today's activation words. First-run expectation: no-op sync + battery 12/12. H4 wave note: A20 kickoff `h-975d3a5aae8e` sent + doorbell start_now; dev Step 145 (A20 re-verify) already recording.

---

## Delegated Subtasks and Blockers
- None.
