---
name: update-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Safely check, apply, and roll back upstream meta-pc-corp framework updates (.attic/scripts/ and .attic/skills/ only) via scripts/update_attic.py while preserving all workspace pages and custom policies.
---

# update-attic

## When to invoke skill

- Checking whether a newer upstream `meta-pc-corp` checkout has updates for `.attic/scripts/` or `.attic/skills/`.
- Applying a snapshot-journaled framework update to an existing attic workspace.
- Rolling back a framework update from `.attic/reports/update-<stamp>.json`.

## Responsibility Boundaries

- **Owns:**
  - Checking managed framework diffs (`update_attic.py check --source <repo>`).
  - Applying journaled updates (`update_attic.py apply --source <repo>`) strictly confined to `.attic/scripts/` and `.attic/skills/`.
  - Rolling back updates cleanly via `update_attic.py restore --journal <journal-path>`.
- **Must NOT do:**
  - Overwrite or modify user pages (`knowledge/**`, `tools/**`, `experience/**`, `workflows/**`, `inbox/**`, `archive/**`) or Red-Zone custom policies (`policies/**`, `AGENTS.md`, `.gitignore`).

## Execution steps

1. Check for available managed updates against the local `meta-pc-corp` source checkout:
   ```bash
   python .attic/scripts/update_attic.py check --source <source-repo-dir> --target . --json
   ```
2. Review `changed_files` and `added_files`. If `status == "UP_TO_DATE"`, stop.
3. Apply the journaled update (automatically creates snapshots under `.attic/reports/update-snapshots/` and refreshes `.attic/index.md`):
   ```bash
   python .attic/scripts/update_attic.py apply --source <source-repo-dir> --target . --json
   ```
4. Verify workspace health after updating:
   ```bash
   python .attic/scripts/inspect_attic.py --target . --read-only --json
   ```
5. If any regression occurs, restore the previous `.attic/scripts/` and `.attic/skills/` state from the recorded `journal_path`:
   ```bash
   python .attic/scripts/update_attic.py restore --journal <journal-path> --target . --json
   ```
