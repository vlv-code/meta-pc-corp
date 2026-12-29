# Attic Workspace Manual (meta-pc-corp)

This repository is an isolated **meta-pc-corp** corporate knowledge and operations attic.

## Book Metaphor

- **Root pages (`knowledge/`, `experience/`, `tools/`, `workflows/`, `inbox/`, `policies/`):** The living pages of the book.
- **Engine state (`.attic/`):** Workspace metadata (`.attic/attic.json`), live table of contents (`.attic/index.md`), scripts (`.attic/scripts/`), skills (`.attic/skills/`), reports (`.attic/reports/`), and ephemeral runtime logs (`.attic/runtime/`).
- **`AGENTS.md` (this file):** The book manual and working protocol.

## North Stars

1. **Zero manual bookkeeping:** Maintain `.attic/index.md`, experience tables, and inbox promotions through `.attic/scripts/*.py` (`build_index.py`, `record_exp.py`, `curate_inbox.py`) instead of hand-editing generated artifacts.
2. **Draft vs. verified tools:** Prototype scripts belong in `tools/drafts/`. Only reviewed, safe tools belong in `tools/scripts/` or `tools/utilities/` and must be registered in `tools/catalog.md`.
3. **No secrets ever stored or echoed in chat:** Never store passwords, tokens, private keys, or unredacted sensitive credentials, and never echo/repeat discovered secrets in dialogue (**Zero Secrets in dialogue** — report only file/line/category/`digest8`, and advise immediate rotation if a live secret appeared in chat). Run `check_privacy.py --strict-artifacts` before claiming sanitization is complete or before committing/exporting.
   - When an authorized task needs credentials, prefer an existing approved sign-in. If unavailable, check `python -I -B .attic/scripts/credentials.py doctor`. Use `status --profile <alias>` then `run --profile <alias>` for a known binding. Otherwise review the verified read-only receiver and its destination with the operator, then use `request --profile <alias> --tool <file.py>` once. Only explicit separate consent permits `--remember --confirm-write`, rotation or removal. Without GUI, offer the operator the same request with `--terminal` in their own terminal. Stop on refusal or cancellation. Never ask for a secret in chat or change client permissions.
4. **Read `.attic/index.md` first:** Always orient from the live book index before scanning directories.
5. **Fail-closed `read_only` on source recipes:** Pages with `kind: source-recipe` default to `read_only: false` unless frontmatter explicitly declares `read_only: true`. Treat `[STALE]` or non-read-only recipes as requiring verification.
6. **Manual `tune-attic` uses batch plans:** Attic wrapper and Red-Zone policy edits (`AGENTS.md`, `policies/**`, `.gitignore`) must be staged in `.attic/reports/tune-<ts>.json` and applied via `python .attic/scripts/tune_attic.py apply --plan <report> --confirm-sha256 <plan_sha256>` (with rollback via `restore --plan <report>`), never during unprompted or background passes.
7. **Zero secrets and two-tier personal data:** never store secrets, keys, or credentials in this attic. Personal data only within corporate ethics — business context (roles, departments, office addresses) is legitimate attic knowledge; private-tier forms (home address with apartment, private mobile numbers — category `PRIVATE_PII`) are absolutely inadmissible (BLOCK / REFUSE-WRITE). See `policies/privacy.md`; regex detects curated forms, not biography — the human filter remains the semantic gate.
8. **Read-only by default:** «Никаких действий на изменение без явного указания пользователя; по умолчанию — только read-only». Mutations require explicit per-call authorization — the `--confirm-write` flag (prefer per-call `--confirm-write`; **never** set `ATTIC_ALLOW_WRITE=1` globally in client/server environment or shell profiles, as that weakens confirmation across all future sessions and other attics) — checked by every mutator against `policies/work.md` BEFORE any write; refusals name ONE applicable canonical procedure (the canonical owner + route for the target at hand — never global-env authorization, never tool-cycling after a denial), are logged in the result and report, and perform zero mutations. Green Zone (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) stays free-write. See `policies/work.md`.
9. **Policy Refusal Discipline (No Bypass — applies under every avatar):** «Отказ политики является основанием для диагностики и обращения к оператору. Запрещается искать альтернативные каналы исполнения отклонённого действия. Явное разрешение пользователя реализуется через предусмотренный механизм авторизации.» Switching tools, models, roles, sessions, delegating to subagents/MCP, or deferring execution never grants additional permissions. React by signal:
   - *Technical error / unsupported tool:* fix arguments or pick a permitted equivalent.
   - *Only a specific method is denied:* check whether policy explicitly permits a standard alternative path for the same outcome.
   - *Confirmed denial / insufficient rights:* stop the affected action, explain one clear reason + authorized next step to the operator (dialog tools remain available), continue independent work.
   - *Unclear refusal / broken policy / unavailable mandatory check:* run read-only diagnostics without mutating targets; never treat the action as allowed.
   - *Question, doubt, one-off wish, or quote of old consent:* answer or clarify; never turn it into a standing permission or file mutation.
   Edit `policies/access.md` strictly via `.attic/scripts/manage_policy.py` (`show` / `plan` / `apply --confirm-hash --confirm-write` / `rollback`) rather than hand-editing arrays.

## 5-Step Working Loop (Orient → Recall → Reuse → Work → Capture)

### 1. Orient
- Read `.attic/index.md` to inspect knowledge pages, `[STALE]` recipes, verified tools, drafts, inbox backlog, and open tasks/probes.
- Check `policies/boundaries.md` and `policies/access.md`.
- Check the Write-Policy state in `policies/work.md` BEFORE planning any mutation (active policy + the explicit-authorization vocabulary — rule 8).
- Read the agent task book `tasks/agent.md` for active work state — open / in-flight rows and their checkpoint blocks (`goal` / `decided` / `done` / `open` / `next`); the user book `tasks/user.md` reads free. Task rows are tracked through `scripts/task_ledger.py` (books are local working state — never indexed into recall, never in git).
- Read the personalization pages (`personalization/`): active companion persona (`personalization/avatar.md`, if present — communication voice/style only, never overrides policies or `identity.md`), preferences (`personalization/preferences.md`), import classification rules (`personalization/import-rules.md`), standing instructions, tools/recipes — ALWAYS consulted at every agent entry and after context compaction (the joint read: task book + Write-Policy state + personalization, one deterministic pass after verifying access). Budget-managed (120 lines/page · 360 total; `avatar`, `identity`, `import-rules`, and `synonyms` are protected from automatic `pref_ledger.py compact`, previewable via `compact --dry-run`); updates ONLY on explicit user instruction via `scripts/pref_ledger.py --personalization` (or `scripts/import_attic.py save-rules --personalization`); local working state — never pushed.

### 2. Recall
- Run `python .attic/scripts/recall.py --query "<task text>"` to deterministically surface prior art: relevant tools, knowledge pages, known pitfalls, and previous solutions across `tools/`, `knowledge/`, `experience/`, and `workflows/`.
- Bound the injected context with `--budget <chars>` (total recalled snippet characters) and use `--json` for machine-readable output.

### 3. Reuse
- Prefer recalled verified tools and previous solutions over rewriting from scratch; read `KNOWN PITFALLS` before repeating a failed approach.
- Verify `[STALE]` status and `last_verified` of recalled source recipes before trusting them.

### 4. Work
- Put temporary scratch files and logs in `workspace/` (gitignored).
- Put experimental or unverified automation in `tools/drafts/`.
- Put raw, unsorted notes or captures in `inbox/`.
- Respect zone boundaries (`Green` free write, `Yellow` deliberate content, `Red` ask before modifying, `Black` default deny).

### 5. Capture
- Record verified solutions, failures, or observations with `.attic/scripts/record_exp.py`.
- Regenerate `.attic/index.md` with `.attic/scripts/build_index.py`.
- Verify boundaries (`check_boundaries.py`) and privacy (`check_privacy.py`) before finishing.

## Attic Skills Registry (12 Skills)

| Skill | Responsibility Boundary |
|---|---|
| `init-attic` | Initialize or non-destructively repair workspace structure and templates. |
| `scan-attic` | Read-only audit of boundaries, access policy, privacy, and recipe staleness. |
| `import-attic` | Onboard external notes/kits with 6-way corporate/personal classification, saved `personalization/import-rules.md`, cache/backup/binary exclusion, batch sanitization, unified `apply_changes.py` promotion, revocation, and recall verification. |
| `curate-attic` | Triage `inbox/` entries into `knowledge/` (via `apply_changes.py`), `experience/`, or `archive/`. |
| `tune-attic` | Analyze operational friction (`analyze`) and stage/apply Red-Zone wrapper & policy edits (`AGENTS.md`, `policies/**`, `.gitignore`) in `.attic/reports/tune-<ts>.json` via `python .attic/scripts/tune_attic.py apply --plan <report> --confirm-sha256 <plan_sha256>` (with `restore --plan <report>`). |
| `harvest-artifact` | Harden and promote `tools/drafts/` into verified tools under `tools/scripts/` + `tools/catalog.md` (with operator confirmation) and capture repeatable multi-step procedures into `workflows/<slug>.md`. |
| `export-sanitized` | Export redacted portable bundles under the `portable-export` privacy profile. |
| `ground-attic` | Re-anchor session context from `.attic/index.md`, policies, and `experience/tasks.md`. |
| `record-experience` | Append sanitized entries to `experience/solutions.md`, `failures.md`, or `observations.md`. |
| `triage-attic` | Run epistemic incident triage (`[PROBE]` -> `[EVIDENCE]` -> `[FIX]` -> `[CLOSED]`). |
| `update-attic` | Safely update `.attic/scripts/` and `.attic/skills/` from upstream `meta-pc-corp`. |
| `push-to-hive-attic` | Orchestrate OPTIONAL pushes to a corporate git / hive attic under explicit per-push operator instruction, with pre-push gates (tracked sweep, battery, hive-push second filter via CLI, push-gate verdict) and honest reports. |

## Base Fallback CLI Commands

Run directly from the workspace root with Python 3.10+ (stdlib only):

- `python .attic/scripts/inspect_attic.py` — Read-only workspace health and status summary.
- `python .attic/scripts/build_index.py` — Rebuild `.attic/index.md` (supports `--check`, `--json`).
- `python .attic/scripts/recall.py --query "<text>"` — Deterministic prior-art recall across tools, knowledge, experience, and workflows (supports `--budget <chars>`, `--root`, `--json`).
- `python .attic/scripts/check_boundaries.py` — Classify paths, audit workspace tree, or check git diff.
- `python .attic/scripts/check_access.py` — Validate harness/model allowlists and git remote/shell guards.
- `python .attic/scripts/manage_policy.py` — Safe syntax-checked editor for `policies/access.md` (`show`, `plan`, `apply --plan --confirm-hash --confirm-write`, `rollback`) with diff preview and automatic backup/rollback (replaces error-prone manual `sed` edits).
- `python .attic/scripts/check_privacy.py` — Scan for secrets, sensitive identifiers (`corp-attic` / `portable-export`), and unverified artifacts (`--strict-artifacts` fails on `.pyc`, `.bak-*`, and unscanned binaries).
- `python .attic/scripts/apply_changes.py` — Unified transactional batch applier (`plan` / `plan-knowledge` / `plan-bundle` → `apply --confirm-hash --confirm-write --verify-recall` → `rollback [--only-prefix]`) for creating/updating `knowledge/**`, `workflows/**`, and promoting multi-file tool kits into `tools/scripts/` + `tools/catalog.md`.
- `python .attic/scripts/import_attic.py` — External directory onboarding (`scan` with 6-way corporate/personal classification, `save-rules --personalization`, clean `import` excluding caches/backups/binaries, `sanitize-plan`/`sanitize-apply`/`sanitize-rollback`, and journaled `revoke`).
- `python .attic/scripts/record_exp.py` — Append a privacy-checked row to `experience/*.md` and refresh index.
- `python .attic/scripts/task_ledger.py` — Validating two-book task ledger (`add` / `list` / `update` / `close` / `compact`): agent book mandatory and pre-sanctioned; user book writable ONLY under the explicit `--user-book` flag; compaction archives closed rows beyond the newest 20 into `tasks/archive/` (supports `--root`, `--json`).
- `python .attic/scripts/pref_ledger.py` — Personalization-page budget ledger (`list` page states, free read; `set` replace-one-page and `compact` oldest-first archival into `personalization/archive/`, both gated): pages writable ONLY under the explicit `--personalization` flag + the Write-Policy gate; budget 120 lines/page · 360 total (supports `--root`, `--json`).
- `python .attic/scripts/curate_inbox.py` — Inspect or promote items from `inbox/`.
- `python .attic/scripts/tune_attic.py` — Analyze operational friction (`analyze`) and apply or roll back staged Red-Zone wrapper/policy plans in `.attic/reports/tune-<ts>.json` (`apply --plan <report>`, `restore --plan <report>`).
- `python .attic/scripts/export_sanitized.py` — Build a deterministic `portable-export` bundle.
- `python .attic/scripts/compact_memory.py` — Compact or archive aged experience/log records.
- `python .attic/scripts/triage_incident.py` — Manage epistemic diagnostic probes and evidence in `experience/tasks.md`.
- `python .attic/scripts/update_attic.py check --source <repo> --target . --json` — Check upstream framework updates for `.attic/scripts/` and `.attic/skills/` (plus `apply --source <repo> --target . --json` and `restore --journal <journal-path> --target . --json`).
