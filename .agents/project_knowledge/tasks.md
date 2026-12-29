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


- [>] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-28 20:01] **Assignment 43:** E3 hive wave (backlog E3-A1, v1.3 finale) - operator word «делай» on the A40-closeout HELD line = wave GO + the settled declaration (registry backup REMOVED 71922B, a31-digest.py + manifest retained). Recon ALREADY DONE 2026-12-21 (h-04019f9ac77f -> h-b81eb83a8c92, spot-check PASS): C-contour complete for zero-network exercisability; gap map = no exchange driver / no local-hive fixture generator / privacy pins exist as GATES not scenario TESTS / no metrics instrumentation / --push-verdict remote-shape UNKNOWN phase-2-verified; K1-K5 recommendations drafted (K1c hybrid admin-execution recommended). PENDING: K1-K5 adjudication menu -> phase-2 kickoff routed to dev-lead per E1/E2 precedent. Hive stays OFF: local test Hive = bare repos/fixtures ONLY, NO network; push_policy enablement = fixture attics OS-temp synthetic ONLY (templates stay disabled; product tree untouched)
  - plan: n/a
  - mode: route
  - status: open — 0 of 0 tasks closed
  - goal: E3 hive wave GO was given by «делай» (A40-closeout HELD line); recon already done 2026-12-21 (h-b81eb83a8c92, K1–K5 recs); adjudication was the missing scope
  - decided: OPERATOR ANNOTATIONS (2026-12-29, on the dispatcher's plain-language E3 briefing): (1) REFRAME — «оформи его как тест hive функционала, так понятнее будет» → E3 is now framed as a HIVE-FUNCTIONALITY TEST (mechanism proof: exchange driver + privacy non-transfer pins + A/B attic pair), the grand «главная проверка полезности» usefulness-experiment framing is demoted; (2) DEFER — «а эта часть будет, как только я на линуксе закончу строить чердак» → K1–K5 admin-execution + infra wave is DEFERRED until the operator finishes building the attic on Linux (that build will supply the real multi-client environment E3 envisages: real clients + real Linux Pinentry/Secret-Service paths, currently unverified); (3) relevance question asked — «последние правки исходят из инцидентов при установке и эксплуатации... этот пункт сейчас актуален?» → dispatcher answer: agreed, waves A30–A40 were incident/auditor-driven; E3 stays relevant as the backlog finale but only becomes MEANINGFUL after the Linux build gives it real clients — deferral is the right call, nothing is lost (recon artifacts + K-recs preserved for the resumption)
  - done: adjudication recorded (this checkpoint); Assignment 43 remains OPEN as the carrier for the deferred wave — no implementation work started, no packets routed
  - open: resumption trigger = operator's Linux attic build completed; then re-adjudicate K1 (admin-execution mode likely shifts: real Linux clients available → operator-run/live legs become feasible) and route phase-2 as a «hive-functionality test» wave per the reframe
  - next: none active — A41 credentials-patch wave is the live task; E3 waits for the Linux trigger

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-29 09:59] **Assignment 44:** A41 credentials-input wave - operator patch v2 (Documents/meta-pc-corp-credentials-v2, base dev f6bb687 EXACT): scoped credential use with one reviewed read-only tool, no chat/no export API — credentials.py + _credential_io.py + _credential_windows.py (floor-pinned), 36 tests, README x2, init_attic +6, SKILL hints x2, templates/AGENTS hint; applied via git apply --index --whitespace=error (README-sanctioned flow); verification: new tests 36/36 OK skipped=1, battery run1 22/23 = commit-ordering flip class (4 acceptance fails, floor vs HEAD) -> commit 75c74ab -> run2 23/23 @510.89s rc=0; walk CLEAN 128 (123+5 declared) + tracked CLEAN 259 (254+5, waived x2 standing) + check_package OK; main patch verified in isolated worktree a11fde4: CLEAN 90 staged + blob-identity ALL 10 EQUAL (CRLF artifact disclosed); push strategy: operator picked «Только dev, CI отзеркалит» (CI auto-mirror, 86c41db precedent — no-op proof voided by choice); then CI verify + digest continuity 44b26a2a -> new + H18 + closeout
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-29 10:16] Step 180: A41 credentials-input wave closeout

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-29 12:19] **Assignment 45:** A42 micro-wave - operator words «да» + «делай» on the A41-closeout two-item ask: (1) trust-registry orphan cleanup 21->0 backup-first (H18 INFO-1 guardian recommendation, A38/H15 precedent, atomic replace, schema preserved); (2) e2e self-sandboxing of META_PC_CORP_TRUST_REGISTRY in registering test modules (defense-in-depth so ANY direct invocation cannot pollute the shared registry) TDD-first: RED = structural pin + behavioural canary discriminator (direct invocation pollutes), GREEN = setUpModule/tearDownModule sandbox helper per registering module; scope audited statically; gates+battery+commit+CI+H19+closeout
  - plan: n/a
  - mode: route
  - status: closed — 3 of 3 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-29 12:24] Step 181: A42 registry self-sandboxing - tests/_registry_sandbox.py helper + 17-module wiring (TDD: RED pin module + behavioural canary first), GREEN + canary sweep + battery 24 + gates 130/261
  - goal: Direct unittest invocation cannot pollute the shared trust registry: helper install/restore per module (setUpModule/tearDownModule), 4 existing setups MERGED never shadowed, test_credentials whitelisted with honesty pin, test_integrity wired under the packet's operator-word sanction with disclosure
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: RED: write tests/test_registry_sandbox.py (3 pins) + canary discriminator pre-wiring (packet-suggested test_trust_migration + demonstrated polluter test_acceptance_e2e); then helper + wiring; executor: dev-lead
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-29 12:58] Step 182: A42 closeout - registry self-sandboxing verified at wave-end: canaries 0, battery 24/24, gates green, RESULT packet sent
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-29 13:26] Step 183: A42 registry self-sandboxing closeout

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-29 13:31] **Assignment 46:** A43 release wave v1.5.1 - operator word «делай релиз 1.5.1» (A36/v1.5.0 precedent): two-stage dev bump (commit 1: version+product_version 1.5.0->1.5.1 in four manifests + test_integrity pin 1.5.0->1.5.1 Red-Zone sanctioned by the explicit version word, A36 pattern; commit 2: build_id := prefix12(commit 1) in four manifests — W4 semantics «12-hex build marker of the release commit», regex-only pin so no extra Red-Zone) -> battery 24/24 on committed tree + gates (walk 130/tracked 261 counts, check_package version+versioning) -> main pair (4 manifests flat, COMPLETE-pair rule) push main first then dev -> CI true no-op -> annotated tag v1.5.1 on the dev release commit (A36 shape: tag message = wave summary + battery + digest) -> zip via git archive from the main mirror commit (dist-clean) -> gh release create «meta-pc-corp 1.5.1» with A36-template notes (New in 1.5.1: credentials mechanism A41, four-parameter versioning W4, adapter topology+consent-gated migration W1, unified diagnostics W3 + _diag floor A38, session-isolation pins W2 test-only, docs/skill hints) -> release-state gates in isolated worktree (H12) -> digest continuity 0bde29c4 -> new -> H20 -> closeout
  - plan: n/a
  - mode: route
  - status: closed — 1 of 1 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-29 13:58] Step 184: A43 release wave v1.5.1 closeout

---

## Delegated Subtasks and Blockers
- None.
