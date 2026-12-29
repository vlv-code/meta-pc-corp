---
name: import-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Onboard external directories, notes, incident reports, and script kits into an attic with 6-way corporate/personal classification, saved import rules in personalization/import-rules.md, cache/backup/binary exclusion, batch sanitization, unified plan-preview-approval-apply promotion, revocation, and recall verification.
---

# import-attic

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- Onboarding an existing folder of work notes, incident reports, architectures, or diagnostic script kits into an attic.
- Separating corporate/operational material from personal workstation settings or personal pet projects before importing.
- Running batch sanitization across imported drafts (with Python syntax checks and artifact hygiene verification) instead of dozens of manual file edits.
- Promoting a prepared batch of `knowledge/` pages and/or multi-file tool kits into the working book under a single hash-pinned operator approval.
- Revoking a mistakenly imported draft set or rolling back a promoted batch without touching external originals.

## Responsibility Boundaries

- **Owns:**
  - Read-only inventory and 6-way classification (`CORPORATE`, `OPERATIONAL`, `PERSONAL_WORKSPACE`, `PERSONAL_PROJECT`, `MIXED`, `UNKNOWN`) via `.attic/scripts/import_attic.py scan`, using the corporate value criterion: *does this material have value for the organization independently of a specific employee?*
  - Persisting operator-confirmed classification rules in `personalization/import-rules.md` via `import_attic.py save-rules --personalization` (protected from automatic compaction).
  - Clean, non-destructive copying into Green Zone (`tools/drafts/` or `inbox/`) via `import_attic.py import`, automatically excluding caches (`__pycache__/`, `*.pyc`, `venv/`, `node_modules/`), backups (`*.bak*`, `*.orig`, `*.swp`, `*~`), and unscanned binaries/certificates, while leaving external originals byte-identical.
  - Batch text sanitization (`import_attic.py sanitize-plan` → preview → `sanitize-apply` / `sanitize-rollback`) with Python `ast.parse` syntax checks and strict `check_privacy.py --strict-artifacts` verification.
  - Unified batch promotion (`apply_changes.py plan` / `plan-knowledge` / `plan-bundle` → preview → operator approval → `apply --confirm-hash --confirm-write --verify-recall`) and selective/full revocation (`import_attic.py revoke`, `apply_changes.py rollback`).
- **Must NOT do:**
  - Modify, move, or delete files in external source directories (originals stay strictly read-only).
  - Echo, quote, or reproduce discovered secrets (passwords, tokens, private keys) in chat messages or CLI logs (**Zero Secrets in dialogue**). Report only file path, category, line number, and `digest8`; if a live secret was exposed in chat, advise the operator to rotate it immediately and check usage logs per OWASP Secrets Management guidance.
  - Claim sanitization is complete when `check_privacy.py --strict-artifacts` reports `sanitization_complete: false` or non-empty `unverified_artifacts` (such as `.pyc`, `.bak-*`, or unscanned binary files).
  - Overwrite existing `knowledge/` pages during creation or bypass `Write Policy` refusals via alternative tools/models/subagents.
  - Push imported or draft materials to a corporate hive before cleanup and explicit per-push `push-to-hive-attic` gates pass.

## Execution steps

1. **Inventory & classify read-only** (never writes to external sources or the attic):
   ```bash
   python .attic/scripts/import_attic.py scan --root . --source "<external-dir>" --json
   ```
   Review the 6-category breakdown (`CORPORATE`, `OPERATIONAL`, `PERSONAL_WORKSPACE`, `PERSONAL_PROJECT`, `MIXED`, `UNKNOWN`), `excluded_artifacts`, and `secret_bearing_files` (never quote raw secret values in chat).

2. **Clarify ambiguous items and offer to remember rules:**
   - Present `UNKNOWN` and `MIXED` entries to the operator for decision; keep `PERSONAL_WORKSPACE` (desktop/window-manager/mouse tweaks) and `PERSONAL_PROJECT` (personal pet projects) excluded by default.
   - Offer to persist the operator's classification choices in `personalization/import-rules.md` so future imports do not re-ask the same questions:
     ```bash
     python .attic/scripts/import_attic.py save-rules --root . --rule "<pattern>=<CATEGORY>" --personalization --json
     ```

3. **Import approved sources into Green Zone** (caches, backups, and binaries are excluded automatically; external originals stay untouched; raw secret-bearing files are refused unless redacted in-memory via `--sanitize-rules <rules.json>` before writing):
   ```bash
   python .attic/scripts/import_attic.py import --root . --source "<approved-path>" --dest-zone tools/drafts --dest-name "<slug>" [--sanitize-rules "<rules.json>"] --json
   ```
   Note the returned journal path (`.attic/reports/import-<stamp>.json`) for auditability and optional revocation.

4. **Batch-sanitize imported drafts & verify hygiene:**
   - Stage a hash-pinned sanitization plan, inspect file counts and replacement previews, then apply (validates Python syntax with `ast.parse` and runs post-sanitization privacy + artifact checks):
     ```bash
     python .attic/scripts/import_attic.py sanitize-plan --root . --path tools/drafts/<slug> --rules "<rules.json>" --json
     python .attic/scripts/import_attic.py sanitize-apply --root . --plan ".attic/reports/<sanitize-plan>.json" --confirm-hash "<plan_hash>" --json
     ```
   - Confirm full sanitization hygiene (must return `sanitization_complete: true` and `rc=0`):
     ```bash
     python .attic/scripts/check_privacy.py --profile corp-attic --path tools/drafts/<slug> --strict-artifacts --json
     ```

5. **Promote prepared knowledge pages & tool kits in ONE approved batch:**
   - Draft clean knowledge pages in `inbox/` (with frontmatter, dates, and source pointers) and stage a single hash-pinned change plan (`plan-knowledge`, `plan-bundle`, or combined `plan` spec):
     ```bash
     python .attic/scripts/apply_changes.py plan-knowledge --root . --map "inbox/<draft>.md=knowledge/<category>/<page>.md" --archive-source --out ".attic/reports/<plan>.json" --json
     python .attic/scripts/apply_changes.py plan-bundle --root . --draft-dir "tools/drafts/<slug>" --dest-dir "tools/scripts/<slug>" --purpose "<purpose>" --safety <read-only|state-changing> --entrypoint "<entry.py>" --out ".attic/reports/<plan>.json" --json
     ```
   - Present a concise summary to the operator (page count, bundle files, excluded personal items, originals preserved, existing pages untouched, `plan_hash`) and wait for explicit approval.
   - Apply with the exact `plan_hash` and per-call `--confirm-write` (also rebuilds `.attic/index.md` and runs recall verification):
     ```bash
     python .attic/scripts/apply_changes.py apply --root . --plan ".attic/reports/<plan>.json" --confirm-hash "<plan_hash>" --confirm-write --verify-recall --json
     ```
   - **Maintenance Mode: automatic** (work.md directive): routes and owners do NOT change. Only pure knowledge-page plans (`plan-knowledge` without tool-kit promotion) are auto-eligible — they apply under the integrity check `--expect-hash "<plan_hash>"` (a name without approval; grants no rights; refuses `REFUSED_MODE` under manual). Bundle plans with tool-kit promotion stay consent-required in BOTH modes (promotion is a separate decision); a mixed import set is split into separate plans, never auto-applied whole (`REFUSED_MIXED_PLAN`). Revoke/rollback keep `--confirm-write` unchanged.

6. **Revoke or roll back if needed:**
   - Withdraw an imported draft kit (full or `--only-prefix`):
     ```bash
     python .attic/scripts/import_attic.py revoke --root . --journal ".attic/reports/import-<stamp>.json" [--only-prefix "tools/drafts/<slug>"] --confirm-write --json
     ```
   - Roll back a promoted batch (full or `--only-prefix`):
     ```bash
     python .attic/scripts/apply_changes.py rollback --root . --journal ".attic/reports/changes-<stamp>.json" [--only-prefix "tools/scripts/<slug>"] --confirm-write --json
     ```

7. **Confirm new knowledge is discoverable via `recall.py`:**
   ```bash
   python .attic/scripts/recall.py --root . --query "<key terms from newly promoted pages>" --json
   ```
   Verify that promoted `knowledge/` pages (not just `inbox/` drafts) appear in the recall hits before declaring onboarding complete.
