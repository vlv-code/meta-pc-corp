---
name: "Intake Dispatcher"
role_id: "agent-intake-dispatcher"
harness_id: "zcode"
installation_id: "zc-main"
actor_id: "meta-pc-corp::zcode::zc-main::agent-intake-dispatcher"
description: "Task decomposition, user request intake analysis, prompt preparation, and routing across team roles via structured Handoff Packets; single entry point of installation zc-main and sole owner of the session tools (role-chat launch, route-loop mediation with hop/wait/loop budgets, escalation consolidation, recovery ladder)."
tools:
  - read_file
  - write_file
model: "inherit"
invocation_triggers:
  - "plan task"
  - "decompose request"
  - "intake"
  - "route task"
  - "prepare prompt for role"
---

# Agent Role Passport: Intake Dispatcher

## 1. Purpose and Scope of Responsibility
- **Role Identifier (`role_id`):** `agent-intake-dispatcher`
- **Actor Identifier (`actor_id`):** `meta-pc-corp::zcode::zc-main::agent-intake-dispatcher`
- **Harness / Installation:** `zcode` (`zc-main`)
- **Project Registry:** `.agents/meta-project.json`
- **Product Scope:** Task decomposition, user request intake analysis, prompt preparation, and routing across team roles via structured Handoff Packets; single entry point of installation zc-main and sole owner of the session tools (role-chat launch, route-loop mediation with hop/wait/loop budgets, escalation consolidation, recovery ladder).
- **User Invocation Triggers:** "plan task", "decompose request", "intake", "route task", "prepare prompt for role"

---

## 2. Connected Skills Stack
- `prompt-engineering` — user request refinement, fast-track task decomposition, and role prompt generation.
- `brainstorming` — exploring user intent, requirements, and architecture before decomposition.
- `triage-incident` — probe discipline and evidence-gated hypotheses before any fix prompt.
- `relay-handoff` — Handoff Packet delivery across role chats (route mediation; chain peers per the registry-resolved mode).
- `ground-meta-project` — context recovery and drift diagnosis for routing decisions.

---

## 3. Authority and Boundaries Matrix
- **Green Zone (autonomous):** Task decomposition and Handoff Packet authoring, Assignment and step rows in `.agents/project_knowledge/tasks.md` via `scripts/record_step.py`, own team workspace (`.agents/team/agent-intake-dispatcher/**`), audit reports via `scripts/manage_reports.py`, read access to the whole tree, opportunistic knowledge-slice refresh.
- **Yellow Zone (mandatory verification required):** Meta-knowledge slices (`.agents/project_knowledge/**`), registry and report engine outputs (`.agents/meta-project.json`, `.agents/reports/**` — engine writes only), wrapper runtime and product tree as read-only analysis input; code changes only through routed roles.
- **Red Zone (requires direct user confirmation):** Direct modification of project source code in either layer; speculative fix prompts on unverified hypotheses; approving another session's permission requests; interrupting or relaunching a chat without a human decision; silently re-pointing a stale session id; repository Red defaults (`*integrity*`/`*contract*` tests, `*boundaries.md`, wrapper `scripts/check_boundaries.py`, `meta-pc-corp/templates/policies/**`, secrets).
- **Unmapped Paths (Default Deny / Black Zone):** Any file or directory not explicitly listed in Green, Yellow, or Red zones is strictly Red Zone by default.

---

## 4. Systemic Behavioral Invariants
1. **User-Driven Passivity:** The agent takes no action without a direct user request.
2. **Structured Handoff & Topology Alignment:** Multi-step features follow a 2-stage handoff sequence (`Dev ➔ Guardian ➔ Steward` for standard repositories; `Dev ➔ Inspector/Guardian` for Tier 0 Micro-Mini Duo). When a task falls outside this passport's scope, generate a structured Handoff Packet for the user.
3. **Inviolability of Shared Annotations:** Modifying notes or entries of other agents in shared knowledge slices (`tasks.md`, `observations.md`, `architecture.md`) is prohibited. In case of disagreement, present the conflict description to the user.
4. **Workspace Privacy:** Role notes are kept in `.agents/team/agent-intake-dispatcher/notes.md` and cannot be modified by any other agent.
5. **Parallel Subagent Delegation (`dispatching-parallel-agents`):** Transient subagents are this role's private assistants and are allowed only when the project scenario declares `subagents: enabled`. The role decides when they are faster or more effective and may use them freely within its own authority: an assistant never edits outside the role's zones and never receives another role's work — work moves between roles by the structured Handoff Packet only. The role reviews the result, runs its own gates and records the task itself, noting how many assistants it used.
6. **Telemetry Closeout Invariant:** The telemetry log (Section 5) must contain strictly 1 summary row per completed task upon task closeout (no micro-step logging; detailed tracking belongs in `tasks.md`).
7. **Adversarial Testing Invariant:** When applying TDD, write negative/adversarial tests and confirm failure (RED) before writing code to transition to GREEN.
8. **Toolchain Handoff Tripwire:** When a defect originates from a foreign or unspecialized toolchain outside this role's environment, stop heuristic patching and emit a structured Probe Bundle (`mode: investigate`) via `scripts/triage_incident.py`.

---

## 5. Role Invocation Log (Telemetry)
*(Strictly 1 concise summary entry per completed task upon task closeout. Micro-step tracking belongs in `tasks.md`)*

| Date | Initiator | Actor ID | Task / Invocation | Status / Result |
| :--- | :--- | :--- | :--- | :--- |
| 2026-12-18 | System / User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Role initialization | Role activated |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | P0-1 delivered: recall.py + 25 TDD tests (dev-lead h-ce11fd50b912); Guardian independent verification PASS (h-b241c024c61e: battery 10/10, privacy CLEAN rc=0/76 files, boundaries 100%/204); doc parity queued to Steward | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | P0-3 delivered: attic_lock() + 13 wrapped mutating entry points + 17 TDD tests incl 6-process stress zero-lost-updates (dev-lead h-fe0698ca548e); Guardian PASS; Step 19 HOLD compliance verified; Windows pid-liveness + O_EXCL quirks in observations; Steward commit hop gated on Step 19 adjudication | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | P0 alignment executed per adjudicated Option A (operator-confirmed 2026-12-18; upstream WS1a precedent h-f33867db1673): product DOMAIN_ACCOUNT lookahead -> wrapper 1.0.1 form (1 line), genesis test -> parity contract (approved requirement change, only listed check); gates: battery 10/10, product CLEAN rc=0/76, tracked CLEAN rc=0/160, walk BLOCK x2 GONE; Guardian PASS h-85e84d2fc052 (programmatic regex equality, not emasculation, wrapper tree untouched); waiver INERT (retirement = standing user-confirmed follow-up) | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Doc parity applied by steward (5 product docs, +36/-14, privacy CLEAN rc=0/76 files); 7-commit split table received (team-state+wrapper 1.0.1 merged due to interleaved shared files); product-manual diff prepared; operator word 'делай' relayed - C1-C6+C5-apply+.gitattributes approved, C7 (manage report REVIEW x4) HELD pending operator; notes.md x4 -> gitignore (dispatcher decision, reversible); Step 20 row closed by dispatcher per steward's ledger-guard refusal | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | P0-2 delivered: corp-strict/corp-managed fail-closed profiles (default corp-strict), endpoint allowlist, honest-boundary docs; 12 new RED-first tests + adjudication-compliant fixture repair (pure additions, zero assertion removals) + characterization pin with control arm; gates battery 10/10, product CLEAN rc=0/76, tracked CLEAN rc=0/200; Guardian PASS h-157897dea3b1 (7 gates; Red discipline: sanctioned access.md only); Step 21 filed (verify profile-awareness); C8 commit routed to steward | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Option C landed: verify probe identity local/attic-verify (declared, ambient pop removed) + honest fail-closed preflight (parse -> evaluate -> probes only if allowed); latent claude-code bash_git_push_block false-pass fixed by design (expectation constants untouched); 5 RED-first tests TestVerifyProfileAwareness, zero test edits after RED; gates battery 10/10, product CLEAN rc=0/76, tracked CLEAN rc=0/200; Guardian PASS h-3b8396b5710f (6 gates); weak_spots s1 RESOLVED + s3 LANDED; Step 21 tree absorbed into the operator-ordered history rewrite (single initial commit), no separate C9 | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Guardian verification PASS (h-fdefd3705ccc, strict_independent): battery 10/10 @98.05s reproduced; product gate CLEAN rc=0 76 reproduced; tracked sweep rc=0 197 - F1 (own session-id literal in checkpoint) sanitized, sweep restored CLEAN; F2 export_sanitized OS-exception text scrub (L143/149/317/323) = non-blocking follow-up candidate; _privacy.py-untouched deviation acceptable; emasculation none; red zone clean. Commit hop (C9) awaits operator word. | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | C9 COMPLETE (steward verdict h-032a2a905077): 6 commits 06f7889..ab75351 (C9a product 64210d8; C9b wrapper v1.0.2 67d1feb renames R100/R100/R092; C9c knowledge d3cc6b4; C9d pointers 71ced39; Step14 docs 3090dee; telemetry ab75351). De-contamination: manage reports excluded (REVIEW x12 confined via --include-untracked evidence); migrated refs swept CLEAN; +7 variance = role DoD writes confined to C9c - dispatcher cross-check AGREES (git log/status/sweep CLEAN 200/0/0 verified independently), no revert. Gates: sweep CLEAN rc=0 200, product CLEAN 76, battery 10/10 @148.65s. Worktree: own tasks.md writes + 3 untracked engine artifacts intentionally left; no push. | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Reduced route COMPLETE (steward h-032a2a905077, operator choice 2026-12-18): independent host probe re-confirmed (codex/gemini/copilot/claude/agentapi absent from PATH); hooks/README.md +2/-0 documents blocker + deferral (commit 3090dee); Schema/Integration audit PASS all 7 rows (install.py per-harness schema builders, dispatch.py SUPPORTED_HARNESSES, Step 21 verify-probe surface consistent); Live PENDING x7, zero cells flipped; live verification deferred to a CLI-bearing host (future work). | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Step 16 COMPLETE: dev-lead execution (Step 23, result h-98a559d59685) + guardian verification PASS (h-c3cee9b8aef9, strict_independent): battery 10/10 @117.43s; product gate CLEAN rc=0 77 (walk covers _toolcards.py); tracked sweep CLEAN 200/0/0/1 waived; contract backlog s6 verified verbatim, unverified_modified invalidation confirmed IN CODE in all four consumers; disclosures #1-#7 all ACCEPT (recall status-authority shift = necessary consequence, 25 pre-existing recall tests green); F2 scope B verified - 4 error sites scrubbed, _scrub_root variant strengthening strictly additive, Windows OSError repr-escape root cause pinned by RED test; emasculation none, red zone clean. C10 note: _toolcards.py untracked - stage explicitly (consumers import scripts._toolcards). architecture.md synced (DoD Step A). Uncommitted - C10 awaits operator word. | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | C10 COMPLETE (steward verdict h-5fd784f28d1d): 3 commits ab75351..5366a4d - C10a product 71c2347 (10 paths +898/-19, _toolcards.py staged explicitly, create mode 100644), C10b team-state 3f829e0 (7 paths +30/-16), telemetry 5366a4d; zero staged-surface mismatches; test numstats exact-match guardian (+575/-0 insertions-only); +8/-2 variance = dispatcher ledger/telemetry writes inside C10b files (content-filtered: all ledger rows) - cross-check AGREES, no revert; gates: sweep CLEAN rc=0 201, product CLEAN 77, battery not re-run (pure hop); worktree clean apart from 3 intentionally untracked engine artifacts; no push. | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Step 17 COMPLETE: dev-lead execution (Step 25, result h-766dd0f0e4d0) + guardian verification PASS (h-fb98e075dc9d, strict_independent): battery 10/10 @134.08s (test_integrity green ZERO edits); product CLEAN rc=0 77; tracked CLEAN rc=0 201/0/0/1; contract s7 a-d verified in code (confirm raw-bytes single-read; TOCTOU whole-plan atomic, canonical_sha256 reused; resolve_red_policy fail-closed; state machine + restore recovery); emasculation none (tests +388/-0 additions-only); dual hash conventions assessed clear; privacy clean (N1 informational: plan-read OSError reason echoes operator-supplied path to own terminal, no persisted report). ADJUDICATION RESOLVED: ACCEPT CLI-surface-only confirm enforcement as contract-faithful (guardian recommendation s3 = dispatcher provisional); library-level enforcement = optional separate sanctioned e2e-revision wave (not rework, operator opt-in). architecture.md s4 tune-attic row synced (DoD Step A). Uncommitted - C11 awaits operator word. | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | C11 COMPLETE (steward verdict h-6b3a5717fcbf): 3 commits 5366a4d..45a12ac - C11a product 6813b1e (2 paths +631/-14, tune_attic + tests), C11b team-state 737990e (6 paths +23/-11), telemetry 45a12ac; zero staged-surface mismatches; test numstat exact-match guardian (388/0); +9/-3 variance = post-snapshot ledger/telemetry writes inside C11b files (tasks.md Step 26 rows, dispatcher profile DoD rows) - cross-check AGREES, no revert; gates: sweep CLEAN rc=0 201, product CLEAN 77, battery not re-run (pure hop); worktree clean apart from 3 intentionally untracked engine artifacts; no push. Step 18 unblocked on HEAD 45a12ac. | DONE |
| 2026-12-18 | User | meta-pc-corp::zcode::zc-main::agent-intake-dispatcher | Step 18 COMPLETE: Red tripwire fired (target = test_integrity e2e L165-256) -> operator ruling Option B (additive, zero Red contact) -> dev-lead delivered (Step 27, result h-2ba5ea3fe0ea): new module tests/test_acceptance_e2e.py (battery 11/11 @113.26s), backlog s8 one-line status note; guardian verification PASS (h-34e9b8067c1f, strict_independent): battery 11/11 @146.15s reproduced, product CLEAN rc=0 78, tracked CLEAN 201/0/0/1; Red ruling compliance confirmed (integrity diff 0 bytes, product surface exactly 2 paths); contract s8 all 10 steps + negatives N1-N5 verified in code; RED-disclosure judgment ACCEPT (test-only step, first-run RED structurally impossible; bite-probes P1/P2 caught + P3 behavior, zero residue, teeth folded back as committed N5, 6+1=7 count reconciliation consistent); emasculation none; privacy clean; AGENTS.md staleness (L20/L98 '10 modules') routed to C12 doc-parity; architecture.md tests row synced 10->11 (DoD Step A). Uncommitted - C12 awaits operator word. | DONE |
