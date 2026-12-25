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


- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 11:17] **Assignment 27:** A26 H2: site rework (agent-first, mobile/RU/zones/honesty, copy buttons) + README clarifications + bump 1.4.0 TDD
  - plan: n/a
  - mode: route
  - status: closed — 2 of 2 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-25 11:19] Step 158: A26 H2: site rework + README clarifications + bump 1.4.0 TDD
  - goal: Scope A (agent-first landing: 4 copyable prompts, hooks table to details, hero variant, mobile/RU/zones-completion/honesty/caption fixes, nav 960, copy buttons); Scope B (README EN/RU timing + cwd notes, e1 pins verbatim); Scope C (bump 1.4.0 strictly TDD: RED pin -> 4 manifests GREEN + gates). Commits on dev, NO push; history/refs/knowledge-docs/workflows untouched.
  - decided: n/a
  - done: n/a
  - open: n/a
  - next: commit the three surfaces on dev (site / README EN+RU / bump+pin), then verdict packet to dispatcher inbox; executor: dev-lead
- [x] [meta-pc-corp::zcode::zc-main::agent-dev-lead @ 2026-12-25 11:20] Step 159: A26 H2 wave-end dev-side: A/B/C complete and committed on dev (c6dd553 + 3dc75f7 + ef470b8), NOT pushed; verdict packet to dispatcher

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 11:50] **Assignment 28:** A26 H1b+H3: identity-rewrite push leg (LANDED, <SERVER_89a35109>=0 on all refs) + release v1.4.0 pipeline + gh-pages republish
  - plan: n/a
  - mode: route
  - status: closed — 0 of 0 tasks closed

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 12:49] **Assignment 29:** v1.4.2 wave: apply operator-supplied patch pair (dev+main) — OpenCode adapter, install/init separation, W0-W8 hardening; gates + battery + main pair + gh-pages republish
  - plan: n/a
  - mode: route
  - status: closed — 3 of 3 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 13:23] Step 160: A27 v1.4.2 patch wave - governance review + apply dev patch (64793f4, 43 files) + battery 11/13 triage (3 Windows defects)
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 13:23] Step 161: A27 fix-forward b7a5e14 - Windows trust-key form + X1-safe t17 fixture + EOL-normalized drift compare; modules GREEN, gates CLEAN, battery 13/13
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 13:24] Step 162: A27 push chain - main pair (5479f49+889afc8, MIRROR/DIGEST-EQUAL 82 files) + dev b7a5e14 + gh-pages 664e89e; CI no-op proof; live site sha verified

- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 13:55] **Assignment 30:** A28 field-fixes wave: apply operator-supplied field-fixes patch pair (dev 17 + main 16 files) - W5 P1 manage_policy editor + TestFieldExperimentRegressions; gates + battery + main pair + CI + guardian H5 + closeout
  - plan: n/a
  - mode: route
  - status: closed — 2 of 2 tasks closed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 14:20] Step 163: A28 field-fixes wave - governance review + --3way apply (aa4941f dev 17 files / da4ceec main 16) + modules GREEN + gates 108/239 + battery 13/13 + two-sided digest 8cc84da9 + pushes landed
- [x] [meta-pc-corp::zcode::zc-main::agent-intake-dispatcher @ 2026-12-25 14:21] Step 164: A28 CI no-op proof + guardian H5 + knowledge segment - run 51746367744 SUCCESS main UNCHANGED (bot-identity flag dormant); H5 h-3b8ed66e7e48 sent; weak_spots A28 + re-pin 108/239; architecture manage_policy row

---

## Delegated Subtasks and Blockers
- None.
