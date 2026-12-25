---
name: scan-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Run a read-only health, boundary-coverage, privacy, compaction, and [STALE] source-recipe audit of an attic workspace and rebuild .attic/index.md.
---

# scan-attic

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- Assessing overall workspace integrity, readiness, or drift before or after a session.
- Checking boundary coverage (`black`-zone unmapped files) or `corp-attic` privacy compliance across the workspace.
- Detecting `[STALE]` `source-recipe` pages, pending `inbox/`/`tools/drafts/` backlog, or rebuilding `.attic/index.md`.

## Responsibility Boundaries

- **Owns:**
  - Read-only workspace inspection (`inspect_attic.py --read-only`).
  - Boundary tree audit (`check_boundaries.py --audit-tree`).
  - Privacy check under the `corp-attic` profile (`check_privacy.py --profile corp-attic --audit-tree`).
  - Detecting `[STALE]` recipes, compaction pressure (`compact_memory.py --check`), and rebuilding `.attic/index.md` (`build_index.py`).
- **Must NOT do:**
  - Mutate Red-Zone policies (`AGENTS.md`, `policies/**`) or re-initialize workspace templates.
  - Refresh state-mutating source recipes or promote draft scripts without routing through `curate-attic` / `harvest-artifact`.

## Execution steps

1. Run the read-only workspace state inspector:
   ```bash
   python .attic/scripts/inspect_attic.py --target . --read-only --json
   ```
2. Audit boundary coverage and workspace privacy:
   ```bash
   python .attic/scripts/check_boundaries.py --root . --audit-tree --json
   python .attic/scripts/check_privacy.py --profile corp-attic --audit-tree --root . --json
   python .attic/scripts/compact_memory.py --root . --check --json
   ```
3. Rebuild `.attic/index.md` (or verify with `--check` first if read-only):
   ```bash
   python .attic/scripts/build_index.py --root . --json
   ```
4. Summarize findings concisely: state, unmapped `black`-zone paths, privacy findings (category/line/digest8 only), `[STALE]` recipes, `inbox/` + `tools/drafts/` counts, and open `PROBE` items.
