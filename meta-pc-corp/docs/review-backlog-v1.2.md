# Architectural Review Backlog (`meta-pc-corp` v1.2 Wave — Single Wave, Six Items)

- **Recorded:** 2026-12-19
- **Source:** Brainstorming design session 2026-12-18/19 (architectural path; operator-approved item-by-item: «ок, ехай» + five binding annotations, 2026-12-19). Materialized design: `docs/superpowers/specs/2026-12-19-attic-v12-design.md`. Format precedent: `docs/review-backlog.md` (v1.1).
- **Status:** Planned — single wave v1.2, all five clusters (s1–s5) + skill integration (s6). Dependency order **A → B → C → D → E+F** stays visible in execution (s1 grounds s2's ethics, s2 grounds s3's authorization vocabulary, s3's books ground s4's push exclusions, s4+s5 land together, s6 wires everything into the skills). Operator annotations are binding; their verbatim intents are transcribed in the spec §0. Personal-data examples stay anonymized/abstract in every document of this wave (privacy rule 16).

---

## 1. Zero Secrets + Two-Tier Private PII Privacy Policy (§A / s1) — Priority: P0

- **Scope:**
  - New North Star in `AGENTS.md` §1 (product manual) + rule mirror in `templates/AGENTS.md` (deployed-workspace rule): «0 секретов и ключей» inside the attic; ПДн (personal data) only within corporate ethics. Wording per the spec §1; the operator's two-tier intents are binding.
  - **Two-tier PII policy** (operator example, anonymized): BUSINESS tier — professional context about internal internals (a named executive's role/department affiliation) is legitimate knowledge, useful, and pushable to the hive attic. PRIVATE tier — private-life data (home address with apartment number, private phones, similar) is **absolutely inadmissible in the repository**. This is NOT "all REVIEW categories escalate at push" — only the private tier does; business context passes.
  - New privacy category **`PRIVATE_PII`** (private tier) with **BLOCK / REFUSE-WRITE** posture in both profiles (same posture as secrets); curated patterns for address-form structures (ул./улица/кв./дом/пр-т + numbering) and private-phone forms.
  - Secret categories extension: `SECRET_CATEGORIES = {PRIVATE_KEY, CREDENTIAL}` grows curated provider prefixes (`sk-…`, `ghp_…`, `AKIA…`, `xox*`, `glpat-…`), PRIVATE KEY blocks, `.env`-style secret names, password-like assignments (`API_KEY`, `TOKEN` classes) — BLOCK/REFUSE-WRITE in `corp-attic` and `portable-export`.
  - Existing REVIEW tiers (`DOMAIN_ACCOUNT`, `EMAIL`, `SESSION_ID`) stay REVIEW/REVIEW-HUMAN inside the attic (unchanged posture).
  - New template page `policies/privacy.md`: the two principles, two-tier PII semantics, honest boundaries.
- **Acceptance criteria:** `PRIVATE_PII` private-tier fixture (abstract address/phone forms) refuses write in `corp-attic` and blocks in `portable-export` and in the future `hive-push` profile (item 4); business-tier fixture (role/department prose) passes `corp-attic` and is push-eligible; extended secret-prefix fixtures BLOCK in both profiles; `policies/privacy.md` deploys from templates and passes template-completeness pins; RED-first tests in `tests/test_common_and_privacy.py` (battery stays 11 modules).
- **Honest boundary:** regex patterns are not exhaustive — a curated-form detector, never a semantic PII classifier; the human filter (REVIEW-HUMAN posture, `SANITIZED_PENDING_REVIEW` discipline) remains mandatory. Two-tier semantics are an ethics ruling, not an enforceable distinction: enforcement detects PRIVATE-tier FORMS; business-vs-private judgment at the margins stays human.

## 2. Read-Only by Default — Both Layers + Codification (§B / s2) — Priority: P0

- **Scope:**
  - New template `policies/work.md`: `Write Policy: deny` default + the explicit-authorization vocabulary (per-call CLI confirm flag + `ATTIC_ALLOW_WRITE=1`, Step 17 logging pattern).
  - **CLI layer (the enforceable core):** every mutator (`record_exp`, `curate_inbox promote`, `tune_attic apply`, `update_attic`, `compact_memory`, `triage_incident promote`, `init_attic`, task-ledger writes) checks the Write Policy BEFORE mutating; `deny` → honest refusal naming the authorization path. Authorization logged in the result AND the report (honest visibility, same posture as `ATTIC_ALLOW_RED_ZONE`).
  - **Pre-sanctioned exception:** agent task-book writes (mandatory tracking — the principle itself sanctions them); user task book = explicit user instruction only (flag + log).
  - **Hooks layer (best-effort):** new mutation-blocking decision class in `hooks/dispatch.py` across the 7 harnesses; honest boundary (cooperative agents only) documented in `hooks/README.md`.
  - **Codification in BOTH `AGENTS.md` files** (product manual + deployed-workspace template), binding wording: «Никаких действий на изменение без явного указания пользователя; по умолчанию — только read-only».
- **Acceptance criteria:** a deny-default workspace refuses every listed mutator with an honest refusal naming the authorization path (RED-first); `ATTIC_ALLOW_WRITE=1` + flag authorizations apply AND log (result + report); agent-book writes proceed pre-sanctioned; user-book writes refuse without the explicit flag; hooks decision class blocks mutation-shaped tool calls cooperatively and no-ops outside attics; both AGENTS.md carry the codification line; battery module count unchanged (tests extend `tests/test_boundaries_and_access.py` + `tests/test_hooks.py`).
- **Honest boundary:** the hooks layer is best-effort — it governs cooperative agents and harnesses that deliver mutation payloads; a determined or payload-blind path mutates regardless. The CLI layer is the enforceable core; the Write Policy is a policy gate, not an OS sandbox (true isolation needs filesystem-level controls). Enforcement activates when `policies/work.md` exists; `init-attic` on an UNinitialized target is exempt (it scaffolds the policy itself); re-init of an initialized workspace is subject to the policy.

## 3. Task System — MD Ledger + Validating CLI, Two Books, Archive (§C / s3) — Priority: P0

- **Scope:**
  - `tasks/` as a new `_WORKSPACE_DIRS` entry (in `scripts/init_attic.py`) + template seed + **gitignore exclusions** (task books and archive are local, never in git).
  - `tasks/agent.md` — the agent book (MANDATORY): row format `[status] [actor + timestamp] title` + checkpoint block (goal / decided / done / open / next — wrapper convention); statuses `[ ]` / `[>]` / `[x]`; ANY agent from ANY chat writes through the shared CLI (chat-agnostic); concurrency via `attic_lock()`.
  - `tasks/user.md` — the user's task book: agents write ONLY on explicit user instruction (CLI flag + log), otherwise read-only.
  - `scripts/task_ledger.py` CLI: `add / list / update / close / compact`; validating (malformed rows refused, write-time `corp-attic` privacy gate).
  - **Archiving per annotation 3** («аналогично тому, как это реализовано в meta-project»): compaction moves closed entries into `tasks/archive/` — newest N closed + all open stay live, the rest archives (N and rationale in the spec §3.5); archive local, never in git.
  - Tasks NOT indexed into recall (working state, not knowledge) BUT the zero-secrets privacy scan covers them (write-time gate + walk-mode audit; gitignored ⇒ never pushed).
  - Grounding integration: `templates/AGENTS.md` working-loop preload + `ground-attic` procedure gain the mandatory read of active agent tasks (joint preload with §5: personalization + active agent tasks + Write-Policy state).
- **Acceptance criteria:** new module `tests/test_tasks_ledger.py` (battery 11 → 12): row/checkpoint round-trip; malformed-line refusal; concurrent writers under `attic_lock()` (zero lost updates); user-book refusal without the explicit flag + log presence on sanctioned writes; compaction boundaries (newest N closed stay, overflow lands in archive, open never archived); `tasks/` gitignored by the deployed template; init scaffolds `tasks/` (template-completeness pins hold — subset-based); recall does NOT index task books.
- **Honest boundary:** the ledger is a plain-text convention enforced by one validating CLI — other tools may read but not validate it; MD parsing is line-oriented (no rich query language). Task books are local working state: a lost disk loses them (no remote backup — push exclusions are deliberate). Privacy coverage is write-time + walk-mode, never tracked-mode (gitignored by design).

## 4. Push to Hive Attic — Optional Skill + Second Filter (§D / s4) — Priority: P1 — depends on s1, s3

- **Scope:**
  - **Push is OPTIONAL (annotation 2):** disabled by default for already-initialized attic workspace repositories — no remote/push config out of the box; `push_policy: disabled` default in `policies/access.md` (egress governance stays in one place). The `meta-pc-corp` framework repo itself CAN be pushed (corporate git / hive attic) «можно спокойно пушить» — through gates, not around them.
  - **New 11th skill `push-to-hive-attic`** (optional, attic-scoped name): the single source of truth for all push subtleties — remote configuration ONLY on explicit operator instruction (URL never hardcoded anywhere), per-push explicit operator instruction, pre-push gates = tracked sweep CLEAN + battery + second filter.
  - **Second filter (push-stage, over the whole pushed set):** secrets/keys BLOCK; `PRIVATE_PII` (private tier) BLOCK; business context ALLOWED (it is the point of the hive push); paths `tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/` and any not-promoted draft content BLOCK (drafts not formalized via `curate-attic`/`harvest-artifact` never leave); fail-closed with an honest report. Implemented as a new `hive-push` profile in the existing dual-profile engine + a push-scope path-exclusion layer (no parallel scanner).
  - Pushed content when enabled: the whole tracked repo (history + wrapper + product + knowledge = the «внутрянка» base); privacy already guaranteed by the tracked sweep (session-id artifacts are untracked and never pushed).
- **Acceptance criteria:** fresh attics ship with no remote and `push_policy: disabled`; the `hive-push` profile matrix is RED-first tested in `tests/test_common_and_privacy.py` (private-tier fixtures BLOCK, business-tier fixtures pass, secret prefixes BLOCK, REVIEW tiers stay non-blocking per item 1); path exclusions refuse `tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/` content fail-closed; `skills/push-to-hive-attic/SKILL.md` passes the canonical skill-section pins (name/license/compatibility/description/When-to-invoke/Execution-steps/Responsibility-Boundaries) and contains no hardcoded remote URL; roster sync per item 6.
- **Honest boundary:** the second filter is pattern-based — the same regex honesty as the whole privacy engine; business-vs-private judgment at the margins stays human (the filter blocks PRIVATE-tier forms, it does not understand biography). Push enables the «внутрянка» exchange — operators own what the hive is; the skill enforces gates, not ethics. Git-level push is additionally governed by the existing `git_remote_policy` hook guards.

## 5. Personalization — Size-Bounded, Always Consulted, Ethics-Gated (§E / s5) — Priority: P1 — depends on s1, s2, s3, s4

- **Scope:**
  - `personalization/` attic section (template seed): preference pages (communication style, recurring instructions, favorite tools/recipes) with knowledge-like frontmatter conventions; gitignored (local only, excluded from push by item 4).
  - **Size budget (annotation 4):** per-page cap and section total with justification (numbers in the spec §5.2); overflow → compaction/archiving of old preferences (the same mechanism as tasks — item 3's compaction pattern).
  - **Always consulted (annotation 5):** deterministic grounding preload — the `templates/AGENTS.md` working loop (Orient → Recall → Reuse → Work → Capture) gains an explicit preload step: personalization + active agent tasks + Write-Policy state; `ground-attic` and the init scaffolding enshrine it. Not opt-in recall — mandatory reading at every agent entry.
  - Updates ONLY on explicit user instruction (Write-Policy gate + dedicated personalization flag); stored under the §A PII ethics (write-time `corp-attic` gate — personalization is where private data would naturally land, so `PRIVATE_PII` refusal applies here first); excluded from the hive push (§D second filter).
- **Acceptance criteria:** init scaffolds `personalization/` (+ gitignore); budget enforcement refuses overflow writes past the cap and the compaction path archives oldest preferences (RED-first, extending existing compaction coverage); the preload step is encoded in both AGENTS.md files and the `ground-attic` procedure; personalization writes refuse without the explicit flag and refuse `PRIVATE_PII` fixtures at write time; `personalization/` content is excluded by the `hive-push` second filter; battery module count unchanged (tests extend `tests/test_inspect_and_init.py` + existing compaction coverage).
- **Honest boundary:** "always consulted" is a codified discipline (mandatory preload in the working loop + grounding procedure), not a technical interception — an agent that skips its own manual skips the preload; the hooks layer can remind (advisory digest) but cannot force reading. The size budget bounds context cost, not quality; compaction archives (never deletes) old preferences.

## 6. Skill Integration — the Four Exist; Integrate the v1.2 Surfaces (§F / s6) — Priority: P1 — last; wires s1–s5

- **Scope:**
  - Canonical 10 skills confirmed present (`init-attic`, `scan-attic`, `curate-attic`, `tune-attic`, `harvest-artifact`, `export-sanitized`, `ground-attic`, `record-experience`, `triage-attic`, `update-attic`) — the directive was «интегрировать аккуратно в это репо (если их ещё нет)»; they exist, so the work is careful SKILL.md procedure updates:
    - `init-attic`: scaffolds `tasks/`, `personalization/`, `policies/work.md`, `policies/privacy.md` (+ gitignore updates).
    - `ground-attic`: mandatory preload (§5 / annotation 5) — personalization, active agent tasks, Write-Policy state.
    - `triage-attic`: promoted FIX items cross-referenced into the agent task book (light integration).
    - `update-attic`: subject to the Write Policy; records its own work as tasks.
  - New skill `push-to-hive-attic` (§4) → **North Star #2 «all 10 skills» → 11** (roster + passport sync inside the wave).
- **Acceptance criteria:** the four SKILL.md files carry the v1.2 procedure updates with unchanged responsibility-boundary semantics; the new skill directory passes all canonical skill-section pins; **roster sync:** `EXPECTED_SKILLS` in `tests/test_integrity.py` 10 → 11 — a Red-Zone pin under set-equality assertion, therefore requiring operator sanction at execution time (Step 19 golden-rewrite precedent); North Star #2 wording and every passport/manual count reference synced (product `AGENTS.md`, deployed template, wrapper passport §2/§4 — wrapper-file edits ride the wave decision, engine-managed components untouched); battery stays 12 modules (no new test module for s6; the roster pin IS the test).
- **Honest boundary:** the Red-Zone roster pin is a deliberate checkpoint, not an obstacle: it forces an explicit operator decision at the exact moment the skill count changes (sanction recorded in the ledger, like Step 19). SKILL.md updates are procedure text — enforcement lives in the CLI/hooks layers (items 2–4); a skill that ignores its manual cannot be technically stopped.

---

## Wave execution order (dependency contract)

`s1 (§A privacy principles + PRIVATE_PII + secret extension)` → `s2 (§B read-only default, both layers)` → `s3 (§C task system)` → `s4 (§D push + second filter)` → `s5 (§E personalization) + s6 (§F skill integration, last)`. Each item's acceptance criteria gate the next; s6 requires every precedent to be shipped. Test strategy per item and the battery-growth ledger (11 → 12 at s3, unchanged after) live in the design spec §1.6/2.6/3.9/4.5/5.5/6.4 and §7.