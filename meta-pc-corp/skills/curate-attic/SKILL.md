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
  - Scanning `inbox/` and `tools/drafts/` (`curate_inbox.py scan`) and archiving disposable notes (`curate_inbox.py archive`) into `archive/inbox/`.
  - Refreshing `[STALE]` `source-recipe` pages (**fail-closed**: execute `refresh_tool` autonomously ONLY when `read_only: true` is explicitly declared in frontmatter; otherwise ask operator confirmation).
  - Non-destructive opportunistic merging of durable facts into `knowledge/` and `experience/` with deduplication.
  - Running `compact_memory.py --apply` when experience tables exceed row limits, and rebuilding `.attic/index.md`.
- **Must NOT do:**
  - Edit Red-Zone wrapper policies (`AGENTS.md`, `policies/**`, `.gitignore`, `.attic/scripts/**`, `.attic/skills/**`). Route wrapper/policy changes to `tune-attic`.
  - Silently promote executable scripts from `tools/drafts/` to `tools/scripts/` without operator review and confirmation (hand off promotion candidates to `harvest-artifact`).
  - Silently delete `inbox/` or `tools/drafts/` items instead of archiving.

## Execution steps

1. Scan `inbox/`, `tools/drafts/`, and `[STALE]` recipes:
   ```bash
   python .attic/scripts/curate_inbox.py scan --root . --json
   ```
2. For each `inbox/` item:
   - Verify no `BLOCK` privacy findings (`corp-attic` profile).
   - Merge durable facts into the appropriate `knowledge/` page or record via `record_exp.py`, then archive the processed raw note:
     ```bash
     python .attic/scripts/curate_inbox.py archive --root . --path <inbox-relpath> --json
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
