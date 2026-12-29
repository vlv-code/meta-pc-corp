---
name: curate-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Maintain attic book pages by triaging inbox/ and tools/drafts/, safely refreshing [STALE] source recipes (fail-closed read_only check), deduplicating knowledge, compacting aged experience rows, and rebuilding .attic/index.md.
---

# curate-attic

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- `inbox/` or `tools/drafts/` has accumulated raw notes or experimental scripts needing triage.
- `.attic/index.md` shows `[STALE]` `source-recipe` pages under `knowledge/` that need verification/refresh.
- `experience/*.md` tables exceed compaction thresholds or contain duplicate entries.

## Responsibility Boundaries

- **Owns:**
  - Scanning `inbox/` and `tools/drafts/` (`curate_inbox.py scan`) and archiving disposable notes (`curate_inbox.py archive`) into `archive/inbox/` (nested `inbox/<topic>/README.md` notes are archivable; only root `inbox/README.md` is structural).
  - Refreshing `[STALE]` `source-recipe` pages (**fail-closed**: execute `refresh_tool` autonomously ONLY when `read_only: true` is explicitly declared in frontmatter; otherwise ask operator confirmation).
  - Non-destructive promotion and updates of durable facts into `knowledge/` through the authorized batch engine `.attic/scripts/apply_changes.py` (`plan-knowledge` → preview + operator approval → `apply --confirm-hash --confirm-write --verify-recall`), or recording experience rows via `record_exp.py`.
  - Running `compact_memory.py --apply` when experience tables exceed row limits, rebuilding `.attic/index.md`, and confirming new pages are reachable through `recall.py`.
- **Must NOT do:**
  - Edit Red-Zone wrapper policies (`AGENTS.md`, `policies/**`, `.gitignore`, `.attic/scripts/**`, `.attic/skills/**`). Route wrapper/policy changes to `tune-attic`.
  - Silently promote executable scripts from `tools/drafts/` to `tools/scripts/` without operator review and confirmation (hand off promotion candidates to `harvest-artifact`).
  - Silently delete `inbox/` or `tools/drafts/` items instead of archiving.
  - Leave durable knowledge trapped in `inbox/` (which `recall.py` does not index) or attempt unapproved direct edits to `knowledge/` when `Write Policy: deny` is active — always stage and apply via `apply_changes.py`. For mass onboarding of external directories, hand off to `import-attic`.

## Execution steps

1. Scan `inbox/`, `tools/drafts/`, and `[STALE]` recipes:
   ```bash
   python .attic/scripts/curate_inbox.py scan --root . --json
   ```
2. For each `inbox/` item:
   - Verify no `BLOCK` privacy findings (`corp-attic` profile) and no unverified artifacts (`check_privacy.py --strict-artifacts`).
   - To create or update `knowledge/` pages under `Write Policy: deny`, stage a hash-pinned batch plan with `apply_changes.py` (optionally archiving processed `inbox/` sources atomically with `--archive-source`):
     ```bash
     python .attic/scripts/apply_changes.py plan-knowledge --root . --map "<inbox-relpath>=knowledge/<category>/<page>.md" --archive-source --out ".attic/reports/<plan>.json" --json
     ```
     Present the preview (files to create/update, `plan_hash`, existing pages never overwritten unless `--update`) to the operator, wait for explicit approval, and apply:
     ```bash
     python .attic/scripts/apply_changes.py apply --root . --plan ".attic/reports/<plan>.json" --confirm-hash "<plan_hash>" --confirm-write --verify-recall --json
     ```
     **Maintenance Mode: automatic** (work.md directive): the routes and owners do NOT change — the same plan engine, the same commands. Only the consent count does: eligible operations (knowledge/workflow plans through the plan engine, experience additions, reversible archival with confirmed provenance and content integrity) apply WITHOUT the per-call `--confirm-write`, under the integrity check `--expect-hash "<plan_hash>"` — a name without a human-approval claim; it grants no rights, and under manual mode the automatic branch refuses (`REFUSED_MODE`, the refusal names the manual approval path). A mixed plan is NEVER auto-applied whole and NEVER trimmed (`REFUSED_MIXED_PLAN` — separate plan per group); tool-kit promotion, access rules, trust, deletions and publishing remain separate operator decisions in BOTH modes; refusals still name ONE applicable next step.
   - For experience-only notes, record via `record_exp.py` and archive the processed raw note (nested `inbox/<topic>/README.md` is allowed):
     ```bash
     python .attic/scripts/curate_inbox.py archive --root . --path <inbox-relpath> --json
     ```
   - Confirm newly promoted knowledge pages are surfaced by `recall.py`:
     ```bash
     python .attic/scripts/recall.py --root . --query "<key terms>" --json
     ```
3. For each `[STALE]` `source-recipe`:
   - Read its YAML frontmatter carefully.
   - **Fail-closed gate:** Only run `refresh_tool` automatically if `read_only: true` is explicitly present. If `read_only` is `false` or omitted, ask the operator for explicit confirmation before running any refresh command.
   - Update `last_verified` and documented snapshot facts after verification.
4. For draft scripts in `tools/drafts/`:
   - Report syntax/metadata/privacy readiness from `curate_inbox.py scan`; if ready and requested, hand off to `harvest-artifact` for operator-confirmed promotion.
5. Check and apply experience table compaction if needed, then rebuild `.attic/index.md`:
   ```bash
   python .attic/scripts/compact_memory.py --root . --check --json
   python .attic/scripts/compact_memory.py --root . --apply --json
   python .attic/scripts/build_index.py --root . --json
   ```
