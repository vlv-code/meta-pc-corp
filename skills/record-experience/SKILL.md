---
name: record-experience
license: MIT
compatibility: "Requires Python 3.10+"
description: Atomically record verified solutions, failed dead-ends, or operational observations into experience/{solutions,failures,observations}.md via scripts/record_exp.py with corp-attic privacy gating and index refresh.
---

# record-experience

## When to invoke skill

- A non-trivial problem was solved (`solution`) and should be reusable in future sessions.
- An approach failed or hit a dead end (`failure`) that future agents must not repeat.
- An undocumented system quirk, path edge case, or workaround (`observation`) was discovered.

## Responsibility Boundaries

- **Owns:**
  - Selecting the appropriate experience ledger (`solution`, `failure`, or `observation`).
  - Writing atomic, pipe-escaped table rows exclusively via `scripts/record_exp.py` (which enforces `corp-attic` privacy refusal and refreshes `.attic/index.md`).
- **Must NOT do:**
  - Bypass `corp-attic` privacy refusal or store passwords, API tokens, or private keys.
  - Hand-edit generated markdown tables when `record_exp.py` is available (risk of malformed columns or stale `.attic/index.md`).

## Execution steps

1. Classify the entry kind:
   - `solution`: confirmed, repeatable fix (`experience/solutions.md`)
   - `failure`: attempted approach that failed (`experience/failures.md`)
   - `observation`: undocumented quirk or workaround (`experience/observations.md`)
2. Verify that no secret values (`PRIVATE_KEY`, `CREDENTIAL`) are included in `--target`, `--summary`, or `--outcome`.
3. Record atomically (add `--pin` if the entry must survive compaction rotation):
   ```bash
   python .attic/scripts/record_exp.py --root . --kind <solution|failure|observation> --category "<category>" --target "<target>" --summary "<problem-or-quirk>" --outcome "<solution-or-lesson>" [--pin] --json
   ```
4. If `rc == 1` (`PRIVACY_REFUSAL`), inspect the returned category/line/digest8, strip the secret, and retry. Confirm `status == "OK"` and verify `.attic/index.md` updated. The result JSON carries the issued permanent ID (`id`) — the leading `| ID |` column value, e.g. `SOL-0001`.
5. **Stable ID semantics (B1/M1):** IDs are permanent 4-digit per-book serials issued at creation under the workspace lock (derived max over book + ALL archive files + 1 — never persisted separately, so they are self-healing and re-import-convergent). They survive compaction rotation, archive moves, and git exchange verbatim, and identity comes ONLY from the ID column — `SOL-/FAIL-/OBS-` tokens in any other cell are searchable text, never identity. Legacy 5-column books append without an ID and report `migrate_recommended: true`; recall flags their derived IDs as legacy until migrated.
6. **Migrate legacy books:** `python .attic/scripts/record_exp.py migrate-ids --root . [--apply] [--json]` — default dry-run report; `--apply` writes under the Write-Policy gate and the attic lock. Backfill is archive-first chronological (deterministic), ID-bearing rows pass through verbatim (idempotent — a re-run after a failure IS the recovery path), cross-document references are accounted REPORT-ONLY with ambiguity variants (never a silent remap), and post-merge duplicate IDs are detection + warning only (instance-code resolution is the separate H2 boundary).
