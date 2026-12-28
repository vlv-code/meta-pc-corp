# AGENTS.md — `meta-pc-corp` Framework Passport

This repository is the source of **`meta-pc-corp`**, a zero-dependency cross-harness plugin and workspace initializer for deploying an isolated corporate workstation agent attic ("Чердак").

> **Choose your action (W1 separation):**
> - **Installing the plugin** -> read [INSTALL.md](INSTALL.md); install package + 12 skills ONLY; NEVER run `init-attic` or touch the current working directory.
> - **Creating an attic later** -> invoke `init-attic` inside the chosen folder.
> - **Working inside this framework repository** -> follow the North Stars and verification commands below.

> Note: This file governs development of the `meta-pc-corp` framework repository itself. Deployed attic workspaces receive their own book manual from `templates/AGENTS.md`.

> **Repository position:** The published package is FLAT at the repository root — this manual, the distribution manifests (`plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/`), and the runtime trees (`scripts/`, `hooks/`, `skills/`, `templates/`) all live here. All product commands (attic CLI, privacy audit, hook verification) run from **this directory** — the directory containing this manual.

## North Stars

1. **Zero Runtime Dependencies:** All code in `scripts/`, `hooks/`, and `tests/` runs exclusively on the **Python 3.10+ standard library** across Linux, Windows, and macOS.
2. **Namespace & Workspace Isolation:** Plugin name is `meta-pc-corp`; all 12 skills use attic-scoped names (`*-attic` / `harvest-artifact` / `export-sanitized` / `record-experience`) with zero overlap against `meta-project`. Hooks silently no-op (`{}` / `rc=0`) outside initialized attic workspaces.
3. **Strict Repository Privacy Hygiene:** Every tracked file in this repository MUST pass `python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json` with `status == "CLEAN"` (`rc == 0`). Never commit credentials, private keys, internal IPs, internal DNS names, or local user paths.
4. **Fail-Closed Gates:** Policy conflicts fail closed to `deny`; `source-recipe` refreshes default to `read_only: false`; `export_sanitized.py` runs a mandatory post-redaction verification pass; `triage_incident.py promote` refuses promotion without recorded `[EVIDENCE]`.
5. **Honest Security Boundaries:** Document explicitly what shell hooks can and cannot enforce across harnesses (see `hooks/README.md`).
6. **Zero secrets (in storage AND dialogue) and two-tier personal data (v1.2 §A):** No secrets, keys, or credentials ever live in the attic (`PRIVATE_KEY` / `CREDENTIAL` refuse-write in every profile, extended `.env`-style secret-name coverage) and agents must never echo or quote discovered secrets in chat (report file/line/category/`digest8` only; advise rotation if exposed). `check_privacy.py --strict-artifacts` also flags unverified caches (`.pyc`), backups (`.bak-*`), and unscanned binaries so `sanitization_complete` is never reported falsely. Personal data only within corporate ethics: BUSINESS context (roles, departments, office addresses — the «внутрянка» base) is legitimate attic knowledge and push-eligible; PRIVATE-tier forms (home address with apartment, private mobile numbers — category `PRIVATE_PII`) are absolutely inadmissible, BLOCK / REFUSE-WRITE in both profiles. Regex detects curated FORMS, not biography — the human filter remains mandatory (see `templates/policies/privacy.md`).
7. **Read-only by default (v1.2 §B):** «Никаких действий на изменение без явного указания пользователя; по умолчанию — только read-only». Every mutator (`record_exp`, `curate_inbox promote`, `apply_changes apply/rollback`, `import_attic save-rules/revoke`, `tune_attic apply`, `update_attic apply`, `compact_memory --apply`, `triage_incident promote`, `init_attic` re-init, `manage_policy apply/rollback`) checks the deployed `policies/work.md` Write Policy BEFORE any mutation: `deny` refuses with zero mutations performed, naming the authorization path (prefer per-call `--confirm-write`; **never** set `ATTIC_ALLOW_WRITE=1` globally in a client/server environment, because it weakens confirmation across future sessions and other attics), and every authorization is logged in the result AND the report. Green Zone (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) stays free-write; the hooks layer is a best-effort addition on top (see `hooks/README.md`) — the CLI layer is the enforceable core.
8. **Policy Refusal Discipline & No-Bypass (available before and after init, under every avatar):** «Отказ политики является основанием для диагностики и обращения к оператору. Запрещается искать альтернативные каналы исполнения отклонённого действия. Явное разрешение пользователя реализуется через предусмотренный механизм авторизации.» Switching tools, models, roles, sessions, delegating to subagents/MCP, or deferring execution never grants additional permissions. Pause only the affected action, diagnose read-only if unclear, report one clear reason + authorized next step to the operator (dialog tools remain permitted), and never convert questions or one-off wishes into standing permissions. Manage `policies/access.md` via `scripts/manage_policy.py` (`show` / `plan` / `apply` / `rollback`).

## Repository Map

| Path | Purpose |
|---|---|
| `INSTALL.md` | Separate plugin-installation vs `init-attic` guide (per-harness storage, verification, two-tier updates) |
| `skills/` | 12 canonical skills (`SKILL.md` with frontmatter, boundaries, execution steps, outside-attic guards) |
| `scripts/` | Python 3.10+ stdlib CLI suite (`_common.py`, `_delivery.py` — single delivery composition + manifest + trust registry + adapter detector, `apply_changes.py`, `import_attic.py`, `check_package.py`, `check_git_metadata.py`, `init_attic.py`, `inspect_attic.py`, `repair_attic.py`, `update_attic.py`, `manage_policy.py`, `build_index.py`, `check_boundaries.py`, `check_access.py`, `check_privacy.py`, `record_exp.py`, `curate_inbox.py`, `compact_memory.py`, `triage_incident.py`, `tune_attic.py`, `export_sanitized.py`, `task_ledger.py`, `pref_ledger.py`, `recall.py`) |
| `templates/` | Canonical workspace templates (`AGENTS.md`, `policies/`, `knowledge/`, `experience/`, `tools/`, `workflows/`, `inbox/`, `reports/*.json`, `gitignore.tmpl`) |
| `hooks/` | Thin cross-harness hook adapter (`dispatch.py`, `install.py`, `hooks.json`, `README.md`) — deployed into each attic under `.attic/hooks/` |
| `adapters/` | Client-native adapters (`opencode/bridge.py`, `opencode/plugin.js`, `opencode/README.md`) — deployed into each attic under `.attic/adapters/` |
| `tests/` | Stdlib `unittest` suite (`test_*.py`) and parallel runner — development repository only; the published package excludes `tests/` |
| `plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/` | Multi-harness plugin and marketplace manifests (`name: "meta-pc-corp"`) |
| `docs/superpowers/specs/` | Design specification — development repository only (`docs/` is excluded from the published package) |
| `docs/superpowers/plans/` | Implementation plan — development repository only |
| `docs/review-backlog*.md`, `docs/site/`, `docs/personalization/` | Hardening wave backlogs (`v1.1`–`v1.4`), `compatibility-matrix.md`, public landing source (`site/index.html`), and optional avatar calibration & design notes (`personalization/` — kept outside mandatory runtime reads; `docs/` is excluded from the published package) |

## Canonical Skills (12)

| Skill | Owns | Must NOT Do |
|---|---|---|
| `init-attic` | Workspace survey (`inspect_attic.py`), non-destructive scaffolding, host probe | Overwrite existing pages or force-init `FOREIGN_WORKSPACE` without confirmation |
| `scan-attic` | Read-only integrity, boundary coverage, privacy, `[STALE]` audit, index rebuild | Mutate policies or re-initialize |
| `import-attic` | External inventory & 6-way corporate/personal classification (`import_attic.py`), saved `personalization/import-rules.md`, clean import, batch sanitization, unified `apply_changes.py` promotion, revocation, recall check | Touch external originals, echo raw secrets in chat, claim clean sanitization with `.pyc`/`.bak-*`/unscanned binaries present |
| `curate-attic` | `inbox/` & `tools/drafts/` triage, authorized `knowledge/` batch promotion (`apply_changes.py`), `read_only: true` recipe refresh, compaction, archival | Edit Red-Zone policies (`AGENTS.md`, `policies/**`) or silently promote drafts |
| `tune-attic` | Friction analysis (`analyze`), staged Red-Zone plan + single-command `apply` / `restore` | Run `apply` in unprompted/background passes or delete corporate knowledge |
| `harvest-artifact` | Harden drafts, privacy scan, operator-confirmed `promote`, capture `workflows/` | Skip privacy checks or promote executable scripts without confirmation |
| `export-sanitized` | Single-artifact and `context-pack` export under `portable-export` with verification | Export raw secrets or bypass post-redaction verification |
| `ground-attic` | Context recovery from `AGENTS.md`, `.attic/index.md`, `inspect_attic.py`, `check-tasks` | Alter policies to silence discrepancies |
| `record-experience` | Atomic recording to `experience/{solutions,failures,observations}.md` via `record_exp.py` | Bypass `corp-attic` privacy refusal |
| `triage-attic` | Evidence-first `DIAG-NNN` probes, evidence recording, gated `promote`, `close-probe` | Promote `[FIX]` without recorded evidence |
| `update-attic` | Safe journaled updates of `.attic/scripts/` & `.attic/skills/` (`check`/`apply`/`restore`) | Overwrite user pages or custom policies |
| `push-to-hive-attic` | Push orchestration + pre-push gates (tracked sweep, battery, hive-push second filter via CLI surface only, push-gate verdict); remote config ONLY on explicit operator instruction; honest JSON/operator reports | Configure remotes or push without per-push explicit instruction; bypass/weaken gates or gate via raw `classify()`; hardcode remote URLs; push excluded paths (`tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/`); flip the `push_policy` switch in `policies/access.md` |

## Local Verification Commands

Run from this directory (the directory containing this manual):

```bash
# Audit entire repository under strict portable-export privacy profile
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json
```

> The unittest suite (12 modules — parallel runner `tests/run_parallel.py`, integrity and hooks modules) ships in the development repository and is intentionally excluded from the published package.

> For a deployed attic workspace (after connecting your active harness via `hooks/install.py install --harness <harness> --target <attic-dir>`), inspect installed adapters with `python hooks/install.py detect --target <attic-dir> --json` and verify the connected harness via `python hooks/install.py verify --harness <harness> --target <attic-dir> --json` (connect only the active harness by default — do not recommend `--harness all`).

## Hardening Status

Post-v1 hardening status (2026-12-25): `recall.py` (deterministic recall) and cross-process `attic_lock()` shipped (v1.1 P0 wave); fail-closed access profiles, SHA-256 tool cards, `--confirm-sha256` on `tune_attic.py apply`, and cross-agent E2E acceptance followed (v1.2 s1–s6). The v1.3 audit wave shipped adjudicated identity (stable per-book serials, freshness vocabulary) and the sealed push-verdict lane (`check_access.py` push-gate); the v1.4 external-audit wave (report 2026-12-23) fixed all seven findings — push-destination recheck, identity page parsing, exact-ID recall, in-lock update revalidation, delivery composition, source-inventory floor, journal restore — and folded the auditor's seven probes into the canonical test modules (tally 722). Planning backlogs live in the development repository's `docs/` tree (`review-backlog*.md`, `compatibility-matrix.md`; excluded from the published package).
