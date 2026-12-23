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


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-22 11:55] **Assignment 13:** Audit-residual wave 3: transient-class triage probe + C2 lookahead adjudication + doc-sync + re-publish (operator-bundled)
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 12:42] Step 120: A13 wave complete — W7 fail-closed LANDED + C2 fallback (i) + diagnostics; battery 12/12, tally 648, gates EXACT

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-22 14:24] **Assignment 14:** Audit-residual wave 4 — diagnostics fixes (MINOR-1 + #9) + security batch (H3/H4/H19/C4-full/C6, C3(b) triage) + refined C2 (ii) detection-core (operator-bundled)
  - plan: n/a
  - mode: route
  - status: closed — 4 of 4 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 14:27] Step 121: A14 Phase-1: MINOR-1 census fix + ruling-#9 derivation — diagnostics helper TDD RED-first
  - goal: ID-first collision fixture RED (SIGNATURE fires); id-presence census matcher; module-level fixture constants; module green before/after; battery + gates at phase end
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: Phase-2 security batch (H3/H4/H19/C4-full/C6 + C3(b) probe-first)
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 14:36] Step 122: A14 Phase-2: security batch — H3 userinfo / H4 shell-guard / H19 dry-run write / C4-full tune_attic restore / C6 PreToolUse contract / C3(b) probe-first
  - goal: Audit findings with line refs; each item RED-first family (C3(b): probe-first, record-not-fixed valid); split-literal fixture discipline; battery + gates at phase end
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: A14 Phase-3 refined C2 (ii) detection-core (pin-sweep first per condition (c))
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 15:34] Step 123: A14 Phase-3: refined C2 (ii) detection-core — INTERNAL_DNS fullmatch + hyphen-only slug exclusion
  - goal: Pin-sweep FIRST per condition (c) (every C2/C3/S2 pin + s1 characterization + A12 pins; conflict -> STOP + report BEFORE touching the core); QUOTED forms pre-measured per (f); RED-first matrix family staged+revertible (48-comparison re-run + dotted-slug tightening QUANTIFIED); s1 FP class stays excluded via hyphen-only slug exclusion (a); case-sensitive fullmatch (b); A12 DNS-carrier re-adjudication (count 1) rides; locality (d); honest status labels (e); (f) STOP rule on any new walk/tracked finding; (g) pre-approved fallback (i); gates EXACT walk 96 / tracked 221 af19fb81; 0-under-blocks target; separate phase-end RESULT
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: Phase-3 implementation -> matrix GREEN -> battery + gates -> Step 123 close + telemetry -> wave-end RESULT + record_step --done --assignment 14
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 15:46] Step 124: A14: audit-residual wave 4 — diagnostics (MINOR-1 + ruling-#9) + security batch (C3(b)/H19/H3/C4-full/C6/H4) + refined C2 (ii) detection-core — COMPLETE

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-22 16:27] **Assignment 15:** Audit-residual wave 5: JC-5 C4 library-side restore gating (sanctioned single e2e pin edit in test_integrity.py L166, promote_draft precedent) + JC-9 H4 name-push strict-denial experiment (FP-impact data, landing adjudicated) (operator-scheduled)
  - plan: n/a
  - mode: route
  - status: closed — 3 of 3 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 16:29] Step 125: A15: JC-5 C4 library-side restore directive-gating (sanctioned single e2e pin edit) + JC-9 H4 name-push strict-denial experiment (data-first, landing adjudicated)
  - goal: JC-5: library-side authorize_write for restore_tune_plan (bare call under deny -> REFUSED_WRITE_POLICY, s4/migrate_ids precedent) with CLI gate KEPT (two-layer end-state); sanctioned Red-Zone contact EXACTLY the single e2e pin L265 call-site wrapper (promote_draft precedent); conditions (a)-(f): TDD RED-first, locality, pin-sweep BEFORE implementation, honest labels, baseline-integrity STOP, pre-approved fallback (i); C4 deny driver re-adjudicates to FINAL contract (before/after disclosed). JC-9: strict-denial experiment — FP-impact + coverage-gain DATA; landing routes to dispatcher adjudication; no unilateral contract change; gate-EXACT end-state either way (diff-empty attestation if reverted).
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: JC-5 pin-sweep (condition (c)) -> RED driver -> library gating -> sanctioned pin edit -> GREEN + family + battery + gates -> JC-9 experiment -> data -> revert-or-land -> wave-end battery+gates -> RESULT + --done --assignment 15
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 16:56] Step 126: A15: JC-9 H4 name-push strict-denial EXPERIMENT — FP-impact data collected; RECORD-NOT-LANDED routing per the decision rule; zero tree mutation
  - goal: Implement the strict-denial variant as an in-process harness (zero tree mutation), run the REAL pin battery + coverage probes, produce the FP-impact data for dispatcher adjudication
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: data -> attestation -> RESULT routing
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-22 17:01] Step 127: A15: audit-residual wave 5 — JC-5 C4 library-side restore gating LANDED (sanctioned single e2e pin edit, exact scope) + JC-9 H4 name-push strict-denial experiment COMPLETE (data-first; RECORD-NOT-LANDED routing per decision rule)


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-23 09:45] Step 119 (maintenance hop - operator words «делай» + «ппж» on the 5-item menu; items 2+3 answered as explanations in the report, no action): **MEMORY COMPACTION EXECUTED** (canonical tool, backups taken pre-run to OS-temp): observations 42 data rows -> 11 primary (newest 10 + pinned L10) + 31 archived into the NEW `archive/observations_202612.md` - **the L11 waived DOMAIN_ACCOUNT row RELOCATED with it** (inline waiver + digest8 af19fb81 invariant moved with the content); C1 VERIFIED-OPEN finding row + the WinError-5 quirk row + the pin all retained in primary. Tasks 198 `^- [` rows -> 16 primary: markers 13/14/15 + closed-status lines (1/4/3 of N) + open Steps 6-10 + dev Steps 120-127 retained (keep_assignments=3 + keep_completed=5 defaults); **my Step-119 dispatcher rows (A13-A15 era, ~24) archived into `archive/tasks_archive.md`** - disclosed: content preserved, archive is tracked, the marker blocks keep the assignment narratives. **Baseline relocation documented**: tracked gate pre-commit = CLEAN 221 findings [] (the waived row now lives in the untracked archive); post-commit = CLEAN 222 EXACT sole af19fb81 @ archive/observations_202612.md; weak_spots §2 privacy-gate bullet updated surgically (relocation note). **Slice refresh rides this hop** (architecture tune-attic restore contract A14-A15 two-layer + weak_spots L15 apply/restore asymmetry + weak_spots §3 JC-9 strict-denial bullet + observations WinError-5 quirk). **COMMIT**: single maintenance hop, explicit paths ONLY (tasks.md + architecture.md + observations.md + weak_spots.md + dispatcher profile + archive/tasks_archive.md + archive/observations_202612.md), message `docs(knowledge): maintenance hop — A15 rows + slices + compaction` (65 chars, scanned fail-closed per the steward Disclosure-1 process fix); wrapper layer ONLY - no product/dist surface, dev-repo remotes EMPTY (local-only, NO push); the 3 standing untracked engine artifacts NEVER staged. Post-commit verification: porcelain == the 3 standing untracked ONLY + tracked gate CLEAN 222 sole af19fb81.

---

## Delegated Subtasks and Blockers
- None.
