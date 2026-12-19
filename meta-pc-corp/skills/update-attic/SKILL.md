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

1. Check for available managed updates. `--source` must be a **product package root** — the directory carrying `plugin.json` with `"name": "meta-pc-corp"`:
   - installed distribution / product checkout: point `--source` at the product root (the `meta-pc-corp/` directory inside a two-layer dev repo);
   - two-layer dev-repo ROOT is accepted too: the updater resolves the SINGLE nested product package inside and surfaces it as `source_resolved` (multiple nested candidates → ambiguity refusal, never a guess).

   ```bash
   python .attic/scripts/update_attic.py check --source <product-root-or-checkout-root> --target . --json
   ```
   `check` is read-only on EVERY path (zero workspace mutations). Unverified sources are refused WITH an explanation and zero mutations (no journal, no snapshots, no lock): `REFUSED_SOURCE` (no product identity at root or in a single nested package; ambiguous candidates) or `REFUSED_SOURCE_COMPOSITION` (the package misses part of the pinned managed inventory — older than or foreign to this updater). A same-name manifest alone is never sufficient identity.
2. Review `changed_files` and `added_files`; note `source_resolved`, `source_fingerprint` and `expected_before`. If `status == "UP_TO_DATE"`, stop.
3. Apply the journaled update (automatically creates snapshots under `.attic/reports/update-snapshots/` and refreshes `.attic/index.md`). To pin the check→apply window, save the step-1 JSON and pass it back with `--check-report <path>`: apply re-verifies the source fingerprint and the target `expected_before` hashes and refuses with `REFUSED_STALE_CHECK` (zero writes, before any journal) on any version/content swap or target drift. Without it, apply executes its own plan and reports `re_planned: true` (an honest notice — same source resolution and composition floor still enforced). The apply is subject to the deployed Write Policy (`policies/work.md`, §2.2 activation rules): under `deny`, an unauthorized apply refuses BEFORE any mutation — authorize per call with `--confirm-write` or `ATTIC_ALLOW_WRITE=1` (exact value, never implicit); the authorization is logged in the result and report:
   ```bash
   python .attic/scripts/update_attic.py apply --source <product-root-or-checkout-root> --target . --json [--check-report <saved-check.json>]
   ```
4. Verify workspace health after updating:
   ```bash
   python .attic/scripts/inspect_attic.py --target . --read-only --json
   ```
5. If any regression occurs, restore the previous `.attic/scripts/` and `.attic/skills/` state from the recorded `journal_path`:
   ```bash
   python .attic/scripts/update_attic.py restore --journal <journal-path> --target . --json
   ```
6. Record the update work in the agent task book (mandatory tracking; agent-book writes are pre-sanctioned):
   ```bash
   python .attic/scripts/task_ledger.py add --root . --title "framework update: <source-repo> @ <journal stamp>" --json
   ```
   then `close` it with the applied/rolled-back resolution (§3 — the framework update records its own work as tasks).
