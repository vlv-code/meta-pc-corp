# AGENTS.md — `meta-pc-corp` Framework Passport

This repository is the source of **`meta-pc-corp`**, a zero-dependency cross-harness plugin and workspace initializer for deploying an isolated corporate workstation agent attic ("Чердак").

> Note: This file governs development of the `meta-pc-corp` framework repository itself. Deployed attic workspaces receive their own book manual from `templates/AGENTS.md`.

> **Repository position (restructure 2026-12-17):** This product tree is a self-contained subproject nested inside the meta-project wrapper repository. The repository root hosts the meta-project runtime (`scripts/`, `hooks/`, `skills/`, `templates/`) and the single `.agents/` workspace governing the whole tree (workspace passport: root `AGENTS.md`; knowledge slices: root `.agents/project_knowledge/`). This file remains the product manual. Product commands (test battery, privacy audit, attic CLI) run from **this directory** (`meta-pc-corp/`); wrapper tooling runs from the **repository root** (`python scripts/inspect_meta_project.py` and friends). The distribution manifests (`plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/`) live here — harness installs target this subdirectory; the root marketplace manifests forward to `./meta-pc-corp`.

## North Stars

1. **Zero Runtime Dependencies:** All code in `scripts/`, `hooks/`, and `tests/` runs exclusively on the **Python 3.10+ standard library** across Linux, Windows, and macOS.
2. **Namespace & Workspace Isolation:** Plugin name is `meta-pc-corp`; all 11 skills use attic-scoped names (`*-attic` / `harvest-artifact` / `export-sanitized` / `record-experience`) with zero overlap against `meta-project`. Hooks silently no-op (`{}` / `rc=0`) outside initialized attic workspaces.
3. **Strict Repository Privacy Hygiene:** Every tracked file in this repository MUST pass `python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json` with `status == "CLEAN"` (`rc == 0`). Never commit credentials, private keys, internal IPs, internal DNS names, or local user paths.
4. **Fail-Closed Gates:** Policy conflicts fail closed to `deny`; `source-recipe` refreshes default to `read_only: false`; `export_sanitized.py` runs a mandatory post-redaction verification pass; `triage_incident.py promote` refuses promotion without recorded `[EVIDENCE]`.
5. **Honest Security Boundaries:** Document explicitly what shell hooks can and cannot enforce across harnesses (see `hooks/README.md`).
6. **Zero secrets and two-tier personal data (v1.2 §A):** No secrets, keys, or credentials ever live in the attic (`PRIVATE_KEY` / `CREDENTIAL` refuse-write in every profile, extended `.env`-style secret-name coverage). Personal data only within corporate ethics: BUSINESS context (roles, departments, office addresses — the «внутрянка» base) is legitimate attic knowledge and push-eligible; PRIVATE-tier forms (home address with apartment, private mobile numbers — category `PRIVATE_PII`) are absolutely inadmissible, BLOCK / REFUSE-WRITE in both profiles. Regex detects curated FORMS, not biography — the human filter remains mandatory (see `templates/policies/privacy.md`).
7. **Read-only by default (v1.2 §B):** «Никаких действий на изменение без явного указания пользователя; по умолчанию — только read-only». Every mutator (`record_exp`, `curate_inbox promote`, `tune_attic apply`, `update_attic apply`, `compact_memory --apply`, `triage_incident promote`, `init_attic` re-init) checks the deployed `policies/work.md` Write Policy BEFORE any mutation: `deny` refuses with zero mutations performed, naming the authorization path (`--confirm-write` flag or exact-value `ATTIC_ALLOW_WRITE=1` env — never implicit), and every authorization is logged in the result AND the report. Green Zone (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) stays free-write; the hooks layer is a best-effort addition on top (see `hooks/README.md`) — the CLI layer is the enforceable core.

## Repository Map

| Path | Purpose |
|---|---|
| `skills/` | 11 canonical skills (`SKILL.md` with frontmatter, boundaries, execution steps) |
| `scripts/` | Python 3.10+ stdlib CLI suite (`_common.py` — incl. cross-process `attic_lock()` / `@workspace_lock`, `_privacy.py`, `_toolcards.py`, `_workpolicy.py`, `init_attic.py`, `inspect_attic.py`, `build_index.py`, `check_boundaries.py`, `check_access.py`, `check_privacy.py`, `record_exp.py`, `curate_inbox.py`, `compact_memory.py`, `triage_incident.py`, `tune_attic.py`, `export_sanitized.py`, `update_attic.py`, `task_ledger.py`, `pref_ledger.py`, `recall.py` — deterministic prior-art recall) |
| `templates/` | Canonical workspace templates (`AGENTS.md`, `policies/`, `knowledge/`, `experience/`, `tools/`, `workflows/`, `inbox/`, `reports/*.json`, `gitignore.tmpl`) |
| `hooks/` | Thin cross-harness hook adapter (`dispatch.py`, `install.py`, `hooks.json`, `README.md`) |
| `tests/` | Stdlib `unittest` suite (`test_*.py`) and parallel runner (`tests/run_parallel.py`) |
| `plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/` | Multi-harness plugin and marketplace manifests (`name: "meta-pc-corp"`) |
| `docs/superpowers/specs/` | Design specification (`2026-12-17-meta-pc-corp-design.md`) |
| `docs/superpowers/plans/` | Implementation plan (`2026-12-17-meta-pc-corp-v1.md`) |
| `docs/review-backlog.md` | Post-v1 hardening wave backlog (`v1.1` roadmap) |

## Canonical Skills (11)

| Skill | Owns | Must NOT Do |
|---|---|---|
| `init-attic` | Workspace survey (`inspect_attic.py`), non-destructive scaffolding, host probe | Overwrite existing pages or force-init `FOREIGN_WORKSPACE` without confirmation |
| `scan-attic` | Read-only integrity, boundary coverage, privacy, `[STALE]` audit, index rebuild | Mutate policies or re-initialize |
| `curate-attic` | `inbox/` & `tools/drafts/` triage, `read_only: true` recipe refresh, compaction, archival | Edit Red-Zone policies (`AGENTS.md`, `policies/**`) or silently promote drafts |
| `tune-attic` | Friction analysis (`analyze`), staged Red-Zone plan + single-command `apply` / `restore` | Run `apply` in unprompted/background passes or delete corporate knowledge |
| `harvest-artifact` | Harden drafts, privacy scan, operator-confirmed `promote`, capture `workflows/` | Skip privacy checks or promote executable scripts without confirmation |
| `export-sanitized` | Single-artifact and `context-pack` export under `portable-export` with verification | Export raw secrets or bypass post-redaction verification |
| `ground-attic` | Context recovery from `AGENTS.md`, `.attic/index.md`, `inspect_attic.py`, `check-tasks` | Alter policies to silence discrepancies |
| `record-experience` | Atomic recording to `experience/{solutions,failures,observations}.md` via `record_exp.py` | Bypass `corp-attic` privacy refusal |
| `triage-attic` | Evidence-first `DIAG-NNN` probes, evidence recording, gated `promote`, `close-probe` | Promote `[FIX]` without recorded evidence |
| `update-attic` | Safe journaled updates of `.attic/scripts/` & `.attic/skills/` (`check`/`apply`/`restore`) | Overwrite user pages or custom policies |
| `push-to-hive-attic` | Push orchestration + pre-push gates (tracked sweep, battery, hive-push second filter via CLI surface only, push-gate verdict); remote config ONLY on explicit operator instruction; honest JSON/operator reports | Configure remotes or push without per-push explicit instruction; bypass/weaken gates or gate via raw `classify()`; hardcode remote URLs; push excluded paths (`tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/`); flip the `push_policy` switch in `policies/access.md` |

## Local Verification Commands

Run from this directory (`meta-pc-corp/`):

```bash
# Run all 12 unittest modules in parallel
python tests/run_parallel.py

# Run integrity & packaging contract tests
python -m unittest tests/test_integrity.py -v

# Audit entire repository under strict portable-export privacy profile
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Run multi-harness hook dispatcher & installer verification tests
python -m unittest tests/test_hooks.py -v
```

> For a deployed attic workspace (after running `hooks/install.py install --harness all --target <attic-dir>`), verify installed hook configs via `python hooks/install.py verify --harness all --target <attic-dir> --json`.

## Roadmap & Review Backlog

Post-v1 hardening status (2026-12-20): `recall.py` (deterministic recall) and cross-process `attic_lock()` shipped (v1.1 P0 wave); fail-closed `corp-strict`/`corp-managed` access profiles, SHA-256 tool cards, `--confirm-sha256` on `tune_attic.py apply`, and cross-agent E2E acceptance (`tests/test_acceptance_e2e.py`) have since shipped. Current planning: [docs/review-backlog-v1.3.md](docs/review-backlog-v1.3.md); [docs/review-backlog.md](docs/review-backlog.md) (v1.1) is a historical record.
