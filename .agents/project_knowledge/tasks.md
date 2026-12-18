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

- [x] [meta-pc-corp::zcode::zc-main::agent-quality-guardian @ 2026-12-18 21:04] update-meta-project wave 2 (user-direct, full package decision "1"): wrapper v1.0.1 → v1.0.2 — retired the inert `_report_models.py` inline waiver (user-confirmed; file restored byte-identical to upstream and adopted into the lock), applied the 14-component scope via engine companion closure (6 updates + 3 relay-handoff reference migrations + 1 adopt; report `apply-20261218T135811Z-471d1bf5`), lock 66/69 @ `64686e1`, team-prompt resync (4 files, 0 drift), verification battery all green (10/10 @ 149.42s; product gate CLEAN 76; tracked sweep CLEAN 197/1 waived-INFO; boundary 100% @ 206); manual domain now = 3 protected components; session-reload note issued

- [>] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] **Assignment 1:** Product v1.1 hardening wave per meta-pc-corp/docs/review-backlog.md - full backlog mapped and routed (P0 s1-s5, P1 s6-s8)
  - plan: meta-pc-corp/docs/review-backlog.md
  - mode: route
  - status: open — 11 of 14 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 11: product P0-1 recall.py deterministic recall + AGENTS.md working loop (execution tracking for Step 7)
  - goal: Backlog item 1: zero-dependency recall.py --query --budget --json, structured sections, stable IDs, working-loop template update
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: route handoff packet item 1 to dev-lead via relay-handoff (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 12: product P0-2 fail-closed corp-strict / corp-managed access profiles (execution tracking for Step 8)
  - goal: Backlog item 2: named profiles replace wildcard defaults, endpoint allowlist, honest-boundary docs in policies/access.md and hooks/README.md
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: queued behind item 1; dispatcher routes packet on predecessor close (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 13: product P0-3 cross-process attic_lock() + concurrency stress test (execution tracking for Step 9)
  - goal: Backlog item 3: O_CREAT/O_EXCL lockfile in _common.py wrapping all mutators, 6-process zero-lost-update stress test
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: queued behind item 1; dispatcher routes packet on predecessor close (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 14: product P0-4 live harness hook verification, truth-matrix Live column (sister to Step 10)
  - goal: Backlog item 4 remainder: live verification of hook integration per harness, flip Live PENDING cells honestly
  - decided: operator chose REDUCED route (2026-12-18) after host probe - codex/gemini/copilot/claude/agentapi CLIs absent, live verification environmentally blocked; Live cells stay honestly PENDING; local checks + honest blocker documentation instead
  - done: n/a
  - open: steward executes reduced route inside packet h-73d70edfd191 (scope 2, sequential after the C9 commit hop scope 1)
  - next: await steward verdict; record audit findings + documented-PENDING state, flip no Live cell (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 15: product P0-5 privacy engine and export-sanitized hardening (previously unmapped in tasks.md)
  - goal: Backlog item 5: ignore_waivers on final export verification, --include-untracked audit-tree mode, binary refusal, SANITIZED_PENDING_REVIEW status
  - decided: release h-6436a0d5b2ce (12:51Z, TDD RED-first, baseline 06f7889); dev-lead completed pre-relaunch, result h-cac71348dd2b (13:00Z); verification hop interrupted by team relaunch (manage-20261218T142253Z), re-routed post-relaunch
  - done: code in tree (4 product files +556/-31 vs 06f7889; markers verified on disk: --export-verification/ignore_waivers, --include-untracked, REFUSED_BINARY x3 paths, SANITIZED_PENDING_REVIEW); claimed gates battery 10/10 @146.25s, product CLEAN rc=0 76, tracked CLEAN rc=0 200/1 waived-INFO; disclosure: _privacy.py untouched
  - open: guardian independent verification h-81b245924c9d (delivered to the fresh guardian chat recorded in the manage launch section, 14:57Z)
  - next: await guardian verdict; on PASS route commit hop (C9) to github-steward, then close Step 15 and unblock Step 14 (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 16: product P1-6 script lifecycle cards with SHA-256 integrity
  - goal: Backlog item 6: extended lifecycle statuses, tools/scripts meta.json cards, unverified_modified invalidation surfaced in index/inspect/curate/recall
  - decided: P1 routing per open Assignment 1 (full backlog mapped and routed; operator wave authorization 2026-12-18); F2 (guardian h-fdefd3705ccc) folded in as secondary scope, L265 informational out of scope; baseline ab75351 (clean tree after C9)
  - done: dev-lead execution complete (Step 23 [x], result h-98a559d59685): GREEN - battery 10/10 @109.58s, product CLEAN 77, tracked CLEAN 200/0/0/1, 17 additions-only tests, new module _toolcards.py (untracked); F2 root cause found (Windows OSError repr double-backslash escaping) - _scrub_root strengthened for all callers, [runtime] observation recorded
  - open: guardian independent verification h-0dd98e3268b6 (delivered post-result, start_now); C10 surface note - _toolcards.py must be staged explicitly, suggested split product + team-state
  - next: await guardian verdict; on PASS - architecture.md sync (_toolcards line, DoD Step A), close Step 16, propose C10 commit hop to operator (word required) (intake-dispatcher)
- [>] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 17: product P1-7 tune_attic apply tighter controls
  - goal: Backlog item 7: --confirm-sha256 binding, per-target base_sha256 TOCTOU guard, Red-deny refusal without override, IN_PROGRESS/APPLIED/ROLLED_BACK manifest transitions
  - decided: operator-approved sequential routing (2026-12-18): Step 17 release routes after the C10 commit hop closes (settled tree = clean baseline for dev-lead)
  - done: n/a
  - open: C10 in flight (Step 24, steward)
  - next: on C10 verdict + Step 24 close - compose and route Step 17 release packet on the new HEAD (intake-dispatcher)
- [>] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 14:46] Step 18: product P1-8 cross-agent E2E acceptance test
  - goal: Backlog item 8: 10-step Agent A to Agent B discovery/reuse scenario replacing lifecycle smoke test
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: queued after P1 items 6-7 (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 16:45] Step 19: product DOMAIN_ACCOUNT regex alignment to wrapper 1.0.1 (relay from quality-guardian, packet h-a40d39fff94d)
  - goal: Align product _privacy.py DOMAIN_ACCOUNT regex to the wrapper 1.0.1 exclusion form; clear whole-repo walk-mode BLOCK x2 (scripts/_privacy.py L162/L173 self-reference); TDD RED-first, product tree only
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: relay packet to dev-lead; on result route consolidated verification (Step 11 + Step 19) to quality-guardian
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 17:59] Step 20: steward doc parity + commit plan for the uncommitted wave tree (commits only on operator word)
  - goal: Product README/docs parity for recall.py + attic_lock surface + parity notes; logical commit-split plan for the uncommitted tree (team-state, wrapper 1.0.1, Steps 11/13/19, docs); manage-report REVIEW x4 human-review item surfaced
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: route packet to github-steward (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 18:39] Step 21: product follow-up - install.py verify probe profile-awareness (corp-strict verify gap, filed from Step 12 escalation h-4f07d0b9ec64)
  - goal: Make hooks/install.py verify probes work against genuinely corp-strict attics - verify embeds a no-model expectation and reports deny on correctly configured corp-strict workspaces; engine-side, separate from Step 12 fixture adjudication
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: queued after Step 12 result; dispatcher routes packet (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 22:03] Step 22: C9 commit hop - un-mix contaminated tree, logical split plan, execute commits (operator word 2026-12-18); Step 14 reduced route rides the same steward hop
  - goal: Clean the mixed uncommitted tree (Step 15 product + wrapper wave-2 v1.0.2 + knowledge + reports): keep session-id-bearing untracked manage reports out of the commit set, plan the logical commit split, execute commits on the operator word; then Step 14 reduced verification (honest PENDING Live cells, locally possible checks only)
  - decided: n/a
  - done: n/a
  - open: steward packet h-73d70edfd191 delivered (15:04Z, start_now); first 5-min wait: status running
  - next: await steward verdict (doorbell + watch); on arrival cross-check commit surfaces vs plan, close Step 22, then adjudicate F2 follow-up routing (intake-dispatcher)
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-18 22:29] Step 23: dev-lead execution of dispatcher Step 16 (packet h-f92240bffef5): backlog s6 script lifecycle cards + SHA-256 integrity + F2 export-reason micro-fix
- [>] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-18 22:39] Step 24: C10 commit hop - Step 16 wave (product + team-state split, explicit _toolcards.py staging), operator word 2026-12-18
  - goal: Commit the verified Step 16 wave: product commit (5 scripts + 4 tests + untracked _toolcards.py staged explicitly) + team-state commit (knowledge slices, ledger, telemetry); final gates sweep+product; worktree clean; no push
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: route C10 packet to steward; on verdict close Step 24, then route Step 17 (P1-7) to dev-lead (intake-dispatcher)

---

## Delegated Subtasks and Blockers
- None.
