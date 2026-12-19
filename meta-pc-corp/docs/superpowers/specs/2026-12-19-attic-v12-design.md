# Design Specification: `meta-pc-corp` v1.2 — Zero-Default-Write Attic (Privacy Ethics, Task Ledger, Hive Push, Personalization)

- **Date:** 2026-12-19
- **Status:** Approved — brainstorming design session 2026-12-18/19 (architectural path); operator approval «ок, ехай» + five binding annotations (2026-12-19); routed as Assignment 2 / Step 29 (docs-only authoring; documents ride the C13 commit hop)
- **Repository:** `meta-pc-corp`
- **Predecessor:** `docs/superpowers/specs/2026-12-17-meta-pc-corp-design.md` (v1); backlog wave file `docs/review-backlog-v1.2.md`
- **Scope:** v1.2 — a single wave of six items across five clusters: §A zero-secrets + two-tier PII ethics, §B read-only by default (both layers), §C task system (MD ledger + validating CLI), §D optional hive-attic push with a second filter, §E size-bounded always-consulted personalization, §F skill integration. Dependency order **A → B → C → D → E+F**.

---

## 0. Operator Annotations (binding — verbatim intents)

| # | Annotation (intent) | Decision materialized in |
|---|---|---|
| 1 | **PII two-tier** (operator example, anonymized per privacy rule 16): BUSINESS context — e.g. a named executive's role/department affiliation («внутрянка» knowledge) — is legitimate, useful, and pushable. PRIVATE info — e.g. home address with apartment number, private phone — is **absolutely inadmissible in the repository**. Not "all REVIEW categories escalate at push": the private tier does; business context passes. | §1 (PRIVATE_PII category, two-tier policy, `policies/privacy.md`); §4 second filter |
| 2 | **Push scope:** disabled-by-default applies to already-initialized attic workspace repositories; **this framework repo can be pushed calmly** (corporate git / hive attic) via gates («можно спокойно пушить»). | §4 (push_policy default, skill, pre-push gates) |
| 3 | **Task archiving:** «аналогично тому, как это реализовано в meta-project» — compaction into an archive file; wrapper convention (newest N closed + all open stay live, the rest archives). | §3.5 (compaction design, N with justification) |
| 4 | **Personalization size limit:** a budget constraint must be added (overflow → compaction/archive of old preferences). | §5.2 (cap numbers with justification) |
| 5 | **Personalization always consulted:** integrate so that the agent ALWAYS turns to this information too — mandatory grounding preload, not opt-in recall. | §5.3 (preload in working loop + grounding) |
| + | **Push in this repo must be OPTIONAL (disabled by default).** | §4.1 |
| + | **Skill integration:** the init/ground/triage/update skills «интегрировать аккуратно в это репо (если их ещё нет)» — they DO exist (canonical 10); add an OPTIONAL `push-to-hive-attic` skill taking on all push subtleties. | §6 (four SKILL.md updates + 11th skill) |

---

## 1. Principles: «0 секретов и ключей» + ПДн в рамках корпоративной этики (§A / s1)

### 1.1 New North Star + mirrors
- Product manual `AGENTS.md` §1 gains North Star #6 (wording per operator intents; binding): **zero secrets and keys inside the attic; personal data only within corporate ethics** — private-tier data never enters the repository, business context («внутрянка») is legitimate attic knowledge.
- `templates/AGENTS.md` (deployed-workspace manual) mirrors the rule as a workspace-level invariant, in the same spirit as the read-only codification (§2.5).
- Existing North Star #3 (repository privacy hygiene) and #4 (fail-closed gates) are unchanged and remain the enforcement backbone.

### 1.2 Two-tier PII policy + `PRIVATE_PII` category
- **BUSINESS tier** (roles, departments, professional context): legitimate, useful, push-eligible. No new engine surface — business prose is ordinary `corp-attic` content and passes the push filter.
- **PRIVATE tier** (home addresses incl. apartment numbers, private phones, similar private-life data): **absolutely inadmissible** → new privacy category **`PRIVATE_PII`** with **BLOCK / REFUSE-WRITE** posture in `corp-attic` and `portable-export` (same posture as `PRIVATE_KEY`/`CREDENTIAL`), and BLOCK in the future `hive-push` profile (§4.3).
- Curated patterns (form-based, stdlib `re`): address-form structures — `ул.`/`улица`/`кв.`/`дом`/`пр-т` (+ abbreviations) combined with numbering; private-phone forms (local/mobile number shapes). Patterns are curated for the corporate-Russian context first, extended conservatively.
- Existing REVIEW tiers (`DOMAIN_ACCOUNT`, `EMAIL`, `SESSION_ID`) keep their attic posture (REVIEW / REVIEW-HUMAN) — annotation 1 explicitly does NOT escalate them at push.

### 1.3 Secret categories extension
- `SECRET_CATEGORIES = {PRIVATE_KEY, CREDENTIAL}` extends coverage (still BLOCK/REFUSE-WRITE in both profiles):
  - curated provider prefixes: `sk-…`, `ghp_…`, `AKIA…`, `xox*`, `glpat-…` (beyond the existing ghp/glpat/xox coverage, `sk-`/`AKIA` join);
  - `-----BEGIN … PRIVATE KEY-----` blocks (existing pattern retained);
  - `.env`-style secret names (`SECRET_…`, `API_KEY`, `TOKEN`, `ACCESS_KEY` assignments);
  - password-like assignments (`password = …` family — existing pattern retained and tightened around it).
- Findings keep the never-echo discipline (category/line/column/digest8 only).

### 1.4 `policies/privacy.md` template page
- New deployed-workspace page (Red Zone like its policy siblings): the two principles, the two-tier PII semantics with abstract examples (anonymized), the category/posture table, and the honest-boundary statement (§1.5).

### 1.5 Honest boundary
- Regex patterns are **not exhaustive**: `PRIVATE_PII` detects curated private-life FORMS, it is not a semantic PII classifier. The two-tier business-vs-private distinction is an ethics ruling enforced at the margins only by form detection — the human filter (REVIEW-HUMAN posture, `SANITIZED_PENDING_REVIEW` discipline) remains mandatory.
- The engine does not decide "is this biography" — operators and the human review gate do.

### 1.6 Test strategy (s1)
- TDD RED-first in `tests/test_common_and_privacy.py` (battery stays **11** modules): private-tier address/phone fixtures refuse-write in `corp-attic`, block in `portable-export`; business-tier fixture passes both; extended secret-prefix fixtures BLOCK; REVIEW-tier posture unchanged (existing pins keep their intent); `policies/privacy.md` deploys and passes template-completeness pins (subset-based — additions are safe).

## 2. Read-only by default — BOTH layers + AGENTS.md codification (§B / s2)

### 2.1 `policies/work.md` (new template, Red Zone)
- Machine-readable directive block, boundaries.md-style: `Write Policy: deny` **default** + the explicit-authorization vocabulary: per-call CLI confirm flag and `ATTIC_ALLOW_WRITE=1` (exact-value env check, never implicit — Step 17 `ATTIC_ALLOW_RED_ZONE` precedent).
- Malformed/missing directive fails closed to `deny` for initialized workspaces (same resolver posture as `resolve_red_policy`).

### 2.2 CLI layer (the enforceable core)
- Every mutator checks the Write Policy BEFORE mutating: `record_exp`, `curate_inbox promote`, `tune_attic apply`, `update_attic`, `compact_memory`, `triage_incident promote`, `init_attic`, task-ledger writes (§3).
- `deny` → honest refusal dict/exit naming the authorization path (flag + env), zero mutations performed.
- **Logging:** every authorization (flag or env) is logged in the result AND the report — honest visibility, same posture as the Red-Zone override logging (Step 17).
- **Enforcement activation:** the gate engages when `policies/work.md` exists. `init_attic` on an UNinitialized target is exempt — it scaffolds the policy itself (otherwise initialization deadlocks); re-init/upgrade of an initialized workspace is subject to the policy.

### 2.3 Pre-sanctioned exception (task books)
- **`tasks/agent.md` writes** (add/update/close/compact via `task_ledger.py`): pre-sanctioned — mandatory tracking is itself the authorization (the principle sanctions its own bookkeeping).
- **`tasks/user.md` writes**: ONLY on explicit user instruction — dedicated CLI flag + log entry; otherwise read-only like everything else.
- Personalization writes (§5.4) follow the same explicit-instruction pattern.

### 2.4 Hooks layer (best-effort)
- New mutation-blocking decision class in `hooks/dispatch.py` across the 7 supported harnesses: Edit/Write-shaped tool calls targeting non-Green-Zone paths in a deny-default workspace are denied; Bash-shaped mutation commands are denied by the existing guard family extended with the Write Policy check.
- Silent no-op outside attics (existing invariant); `SessionStart` advisory digest surfaces the Write-Policy state (feeds the §5.3 preload).

### 2.5 Codification (both manuals)
- Binding wording into product `AGENTS.md` and `templates/AGENTS.md`: «Никаких действий на изменение без явного указания пользователя; по умолчанию — только read-only».
- `hooks/README.md` gains the honest-boundary paragraph: hooks govern cooperative agents; the CLI layer is the enforceable core; hard isolation requires OS/filesystem-level controls.

### 2.6 Honest boundary + test strategy (s2)
- **Boundary:** best-effort hooks vs enforceable CLI (as above); the Write Policy is a policy gate, not a sandbox — a payload-blind or determined path mutates regardless. Green-Zone paths (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) stay free-write (North Star #3 of v1: zero-ceremony raw intake survives the wave).
- **Tests:** RED-first extending `tests/test_boundaries_and_access.py` (policy parsing incl. malformed→deny, per-mutator refusal, activation rules, authorization logging) and `tests/test_hooks.py` (decision class blocks mutation-shaped calls, no-op outside attics); battery stays **11** modules.

## 3. Task system — MD ledger + validating CLI, two books, archive (§C / s3)

### 3.1 Layout
```text
<attic>/tasks/                  # NEW _WORKSPACE_DIRS entry; local-only (gitignored)
├── agent.md                    # the agent book (MANDATORY tracking)
├── user.md                     # the user's task book (write = explicit instruction only)
└── archive/                    # compacted closed entries (meta-project analog)
```
- New entry in `_WORKSPACE_DIRS` (`scripts/init_attic.py`) + template seeds + `.gitignore` exclusions (`tasks/` — books AND archive never enter git; they are working state, and §4 push excludes them regardless).

### 3.2 `tasks/agent.md` — row and checkpoint convention
- Row: `[status] [actor + timestamp] title` with statuses `[ ]` (open) / `[>]` (in flight / checkpointed) / `[x]` (done) — the wrapper ledger convention.
- Checkpoint block under each `[>]` row: `goal / decided / done / open / next` (single next step + executor) — wrapper convention.
- Chat-agnostic: ANY agent from ANY chat writes through the shared CLI (no session identity in rows beyond the actor label); concurrency serialized by `attic_lock()`.

### 3.3 `tasks/user.md` — the user's book
- Agents write ONLY on explicit user instruction: `task_ledger.py` dedicated flag (`--user-book`) + log entry; without the flag, writes to the user book refuse (Write Policy §2.3) and reads remain free.

### 3.4 `scripts/task_ledger.py` CLI
- Subcommands: `add / list / update / close / compact`; `--root`, `--json`, deterministic exit codes (0 ok / 1 refusal / 2 usage-fail-closed).
- Validation: row format + status vocabulary checked on every write; malformed existing content → honest refusal naming the offending line (never silent repair); write-time `corp-attic` privacy gate (zero-secrets extends to task books — `PRIVATE_PII` refusal applies here first, §1.2).
- Wrapping: `@workspace_lock` on every mutator (Step 13 locking surface extended to the new script).

### 3.5 Compaction / archiving (annotation 3 — meta-project analog)
- `compact` moves closed entries into `tasks/archive/` following the wrapper convention: **newest N = 20 closed rows per book stay live; all open/in-flight rows never archive**; overflow moves to `tasks/archive/<YYYY-MM>.md` (append-only, timestamped).
- **N justification:** the wrapper precedent keeps newest-3 closed Assignments (coarse granularity); the attic book operates at daily task granularity, so 20 ≈ one month of typical closure volume keeps the live book scannable in a single grounding read while the archive preserves everything (never destructive).
- Same mechanism family as `compact_memory.py` table archival; personalization reuses it (§5.2).

### 3.6 Recall exclusion + privacy coverage
- Task books are **NOT** indexed into recall and NOT rendered into `.attic/index.md` (working state, not knowledge — recall stays a knowledge surface).
- Privacy coverage: write-time gate (§3.4) + walk-mode audit; gitignored ⇒ never visible to tracked mode and never pushed (§4.3 exclusions).

### 3.7 Grounding integration
- `templates/AGENTS.md` working loop + `ground-attic` gain the mandatory preload: personalization + **active agent tasks** + Write-Policy state (joint preload with §5.3 — one read at agent entry).

### 3.8 Relationship to `experience/tasks.md`
- `experience/tasks.md` REMAINS the epistemic PROBE/FIX ledger (triage discipline, v1 surface — untouched). `tasks/agent.md` is the operational task book. Cross-reference: `triage_incident.py promote` cross-links promoted FIX items into the agent book (§6.1 `triage-attic` update) — the two books never merge.

### 3.9 Honest boundary + test strategy (s3)
- **Boundary:** plain-text convention enforced by one validating CLI; other tools may read but not validate. MD parsing is line-oriented (no query language). Books are local: a lost disk loses them (no remote — deliberate, §4.3). Privacy is write-time + walk-mode only.
- **Tests:** NEW module `tests/test_tasks_ledger.py` — battery **11 → 12** (honest growth): round-trip add/list/update/close; checkpoint block preservation; malformed-line refusal (adversarial: broken statuses, injected fence rows); concurrent writers under `attic_lock()` (zero lost updates); user-book refusal without `--user-book` + log presence on sanctioned writes; compaction boundaries (newest-20-closed stay, overflow archived, open never archived); privacy refusal on a `PRIVATE_PII` fixture row; init scaffolds `tasks/` + gitignore; recall ignores task books.

## 4. Push — optional, hive-attic skill, second filter (§D / s4)

### 4.1 Push is OPTIONAL (annotation 2)
- Initialized attic workspace repositories ship with **no remote and no push config** out of the box; `policies/access.md` gains `push_policy: disabled` as the default (egress governance stays in the one egress page; `git_remote_policy` hook guards unchanged).
- The `meta-pc-corp` **framework repo** itself CAN be pushed — to corporate git / the hive attic — «можно спокойно пушить», **through gates**: tracked sweep CLEAN + battery + second filter (§4.3/4.4). Gates, not around them.

### 4.2 New 11th skill: `push-to-hive-attic` (optional, attic-scoped)
- Single source of truth for all push subtleties:
  - remote configuration ONLY on explicit operator instruction — **URL never hardcoded anywhere** (skill, scripts, docs, fixtures);
  - **per-push explicit operator instruction** (each push, not a standing permission);
  - pre-push gates = tracked sweep CLEAN + battery + second filter over the whole pushed set;
  - canonical SKILL.md sections (name/license/compatibility/description/When-to-invoke/Execution steps/Responsibility Boundaries) per the roster pins.

### 4.3 Second filter (push stage, whole pushed set) — `hive-push` profile
- Implemented as a **third profile in the existing dual-profile engine** (`_privacy.py` + `check_privacy.py`) — no parallel scanner:
  - secrets/keys (`PRIVATE_KEY`, `CREDENTIAL`, extended prefixes): **BLOCK**;
  - `PRIVATE_PII` (private tier): **BLOCK**;
  - business context (internal IPs/DNS/HOSTNAME/UNC, domain accounts, emails): **ALLOWED** — it is the point of the hive push («внутрянка» base); REVIEW-tier posture per item 1 stays non-blocking;
  - **path exclusions (fail-closed):** `tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/` and any not-promoted draft content never leave (drafts not formalized via `curate-attic`/`harvest-artifact` are unbounded work-in-progress); `personalization/` excluded as well (§5.4).
- Pushed content when enabled: the **whole tracked repo** (history + wrapper + product + knowledge); privacy already guaranteed by the tracked sweep — session-id artifacts are untracked and never pushed.

### 4.4 Pre-push gates (skill-orchestrated)
1. tracked-mode sweep CLEAN (`portable-export` for the framework repo posture / `hive-push` second filter for the pushed set);
2. product battery full pass;
3. `push_policy` + `git_remote_policy` check (disabled ⇒ refuse without explicit operator instruction);
4. honest report (`.attic/reports/` in attics; operator-visible summary for the framework repo).

### 4.5 Honest boundary + test strategy (s4)
- **Boundary:** the second filter is pattern-based — the same regex honesty as the whole engine; it blocks PRIVATE-tier forms, it does not understand biography; business-vs-private judgment at the margins stays human. Push enables the «внутрянка» exchange — operators own what the hive is; the skill enforces gates, not ethics.
- **Tests:** RED-first extending `tests/test_common_and_privacy.py` (hive-push matrix: private-tier BLOCK, business-tier pass, secret prefixes BLOCK, REVIEW non-blocking; path-exclusion refusal fixtures) and `tests/test_curate_tune_export_update.py` (export/push interplay); battery stays **12**; the skill directory passes the canonical section pins; a fixtures-scan assertion pins "no hardcoded remote URL anywhere in the skill tree".

## 5. Personalization — size-bounded, always consulted, ethics-gated (§E / s5)

### 5.1 `personalization/` attic section
- Template seed: `personalization/README.md` (section guide) + starter page `personalization/preferences.md`; knowledge-like frontmatter conventions (`kind`, `last_verified`); content taxonomy per the operator design: communication style, recurring instructions, favorite tools/recipes.
- Gitignored (local only) + excluded from the hive push (§4.3) — personal information does not leave the attic.

### 5.2 Size budget (annotation 4) — numbers + justification
- **Per page: 120 lines (~6 KB); section total: ≤ 360 lines (~18 KB, ≈ 3 pages).**
- **Justification:** the preload is mandatory at EVERY agent entry (§5.3) — the budget must fit a single grounding read alongside active agent tasks and the Write-Policy state without squeezing the working budget; 3 pages map exactly onto the design's own taxonomy (style / standing instructions / tools-recipes); ~6 KB per page keeps one page inside the recall budget scale (4000 chars/query) for spot reads.
- **Overflow → compaction/archive of old preferences** — the same mechanism as tasks (§3.5): oldest pages/preferences move to `personalization/archive/` (local, gitignored, never pushed); never destructive.

### 5.3 Always consulted (annotation 5) — mandatory grounding preload
- The `templates/AGENTS.md` working loop (Orient → Recall → Reuse → Work → Capture) gains an explicit **preload step inside Orient**: personalization pages + active agent tasks (`tasks/agent.md`) + Write-Policy state (`policies/work.md`) — one deterministic read at every agent entry.
- `ground-attic` and the init scaffolding enshrine the same preload. **Not opt-in recall — mandatory reading.**

### 5.4 Write gate + ethics + push exclusion
- Updates ONLY on explicit user instruction: Write-Policy gate (§2) + dedicated personalization flag; every write logged (authorization visibility).
- Stored under the §A PII ethics: write-time `corp-attic` gate with `PRIVATE_PII` refusal — personalization is where private data would naturally land, so the private tier is enforced at the door, first.
- Excluded from the hive push (§4.3 path exclusions).

### 5.5 Honest boundary + test strategy (s5)
- **Boundary:** "always consulted" is a codified discipline (manual preload + grounding procedure + advisory SessionStart digest), not a technical interception — an agent that skips its own manual skips the preload; hooks can remind, never force. The budget bounds context cost, not quality; compaction archives old preferences, never deletes.
- **Tests:** RED-first extending `tests/test_inspect_and_init.py` (scaffold: section, seeds, gitignore) + existing compaction coverage (budget refusal past cap, archive placement, oldest-first); preload encoding asserted in the template-content pins' spirit (pinned strings preserved); write-gate refusal fixtures (no flag; `PRIVATE_PII` row); battery stays **12**.

## 6. Skill integration — the four exist; integrate the v1.2 surfaces (§F / s6)

### 6.1 The canonical 10 — careful SKILL.md updates
| Skill | v1.2 update |
|---|---|
| `init-attic` | scaffolds `tasks/` (books + archive), `personalization/` (+ seeds), `policies/work.md`, `policies/privacy.md`; gitignore updates; preload encoding (§5.3) |
| `ground-attic` | mandatory preload procedure: personalization + active agent tasks + Write-Policy state (§5.3/§3.7) |
| `triage-attic` | promoted FIX items cross-referenced into `tasks/agent.md` (light integration; books never merge — §3.8) |
| `update-attic` | subject to the Write Policy (§2.2 activation rules); records its own work as tasks (§3) |

- The directive «интегрировать аккуратно в это репо (если их ещё нет)» is satisfied: all four exist; responsibility-boundary semantics (Owns / Must NOT Do) stay intact — the updates add procedures, never widen authority.

### 6.2 New skill + roster sync — **Red-Zone sanction flag**
- `skills/push-to-hive-attic/SKILL.md` (§4.2) → North Star #2 «all 10 skills» → **11**.
- **Flag (honest, pre-declared):** `tests/test_integrity.py::test_all_ten_skills_canonical_and_disjoint_from_meta_project` asserts SET EQUALITY on `EXPECTED_SKILLS` (10) — adding the 11th skill breaks a **Red-Zone pin**. Execution-time requirement: operator sanction for the roster revision (10 → 11, name/count in the pin + the test's own name), Step 19 golden-rewrite precedent. Not a blocker for the wave plan; a scheduled, explicit checkpoint.
- Passport/manual sync inside the wave: product `AGENTS.md` (North Star #2 wording, skills count, CLI suite list `task_ledger.py`, test module count), `templates/AGENTS.md` mirror, wrapper passport §2/§4 counts («10 attic skills» → 11; «11 unittest modules» → 12) — wrapper-document edits ride the wave decision; engine-managed lock components stay untouched.

### 6.3 Template-completeness surface
- New template files (policies pages, task seeds, personalization seeds) extend `EXPECTED_TEMPLATES`-governed completeness: the v1 pin is subset-based (`assertTrue(is_file)` per expected entry) — additions are safe without editing it; the spec records the new expected entries for the wave's own acceptance checklist.

### 6.4 Honest boundary + test strategy (s6)
- **Boundary:** SKILL.md updates are procedure text — enforcement lives in the CLI/hooks layers (§2–§4); a skill that ignores its manual cannot be technically stopped. The Red-Zone roster pin is a deliberate checkpoint forcing an explicit operator decision exactly when the skill count changes.
- **Tests:** no new test module (battery stays **12**); the roster pin IS the test (sanctioned 10 → 11 revision); canonical section pins run over the new skill automatically; template-completeness pins re-run green with the added seeds.

## 7. Wave execution order + battery-growth ledger

| Order | Item | Cluster | Priority | Battery after item | New modules |
|---|---|---|---|---|---|
| 1 | s1 privacy ethics + PRIVATE_PII + secrets extension | §A | P0 | 11 | — (extends test_common_and_privacy) |
| 2 | s2 read-only default, both layers | §B | P0 | 11 | — (extends test_boundaries_and_access, test_hooks) |
| 3 | s3 task system + ledger CLI + archive | §C | P0 | **12** | `tests/test_tasks_ledger.py` |
| 4 | s4 push optional + hive-push filter + skill | §D | P1 | 12 | — (extends test_common_and_privacy, test_curate_tune_export_update) |
| 5 | s5 personalization (budget + preload + gate) | §E | P1 | 12 | — (extends test_inspect_and_init, compaction coverage) |
| 6 | s6 skill integration + roster sync | §F | P1 | 12 | — (sanctioned Red-Zone roster revision) |

Every code item is TDD RED-first (contract written before implementation, adversarial cases in the same phase); docs/records-only sub-work is TDD-exempt per the North Star.

## 8. Consolidated honest-boundary statement

The v1.2 wave strengthens governance without overclaiming: the privacy engine stays pattern-based (human review remains the semantic filter); the Write Policy is enforced by the CLI core with best-effort hooks around it (a sandbox is an OS concern); task books are local plain-text state (lost disk = lost tasks, by design); the hive push is operator-gated and pattern-filtered (ethics stay human); personalization "always consulted" is codified discipline, not interception; and the one Red-Zone pin the wave must revise (skill roster 10 → 11) does so under an explicit, ledger-recorded operator sanction.