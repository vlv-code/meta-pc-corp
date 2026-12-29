---
name: record-experience
license: MIT
compatibility: "Requires Python 3.10+"
description: Atomically record verified solutions, failed dead-ends, or operational observations into experience/{solutions,failures,observations}.md via scripts/record_exp.py with corp-attic privacy gating and index refresh.
---

# record-experience

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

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
  - Echo or reproduce raw secret values in chat messages (**Zero Secrets in dialogue**); if a live secret appeared in chat, advise the operator to rotate it.
  - Hand-edit generated markdown tables when `record_exp.py` is available (risk of malformed columns or stale `.attic/index.md`).
  - Drop actionable technical specifics (exact CLI flags, failing command shapes, root causes, workarounds) when summarizing friction or fixes — preserve concrete details so future sessions can actually act on the record.

## Execution steps

1. Classify the entry kind:
   - `solution`: confirmed, repeatable fix (`experience/solutions.md`)
   - `failure`: attempted approach that failed (`experience/failures.md`)
   - `observation`: undocumented quirk or workaround (`experience/observations.md`)
2. Verify that no secret values (`PRIVATE_KEY`, `CREDENTIAL`) are included in `--target`, `--summary`, or `--outcome`, while preserving concrete technical specifics (affected script/command, exact flags like `--confirm-write`, observed failure mode, and verified workaround) so the entry stays actionable across future sessions.
3. Record atomically (add `--pin` if the entry must survive compaction rotation):
   ```bash
   python .attic/scripts/record_exp.py --root . --kind <solution|failure|observation> --category "<category>" --target "<target>" --summary "<problem-or-quirk>" --outcome "<solution-or-lesson>" [--pin] --json
   ```
4. Branch on the result JSON `status` field — never on the exit code alone (`OK` → rc 0, but `PRIVACY_REFUSAL` AND `REFUSED_WRITE_POLICY` BOTH share rc 1):
   - `OK` — confirm `.attic/index.md` updated. The result JSON carries the issued permanent ID (`id`) — the leading `| ID |` column value, e.g. `SOL-0001` (a composite `CODE-SOL-0001` when a local identity is configured; `identity_unresolved: true` marks a bare issuance without an authorship stamp).
   - `PRIVACY_REFUSAL` — inspect the returned category/line/digest8, strip the secret, and retry.
   - `REFUSED_WRITE_POLICY` — the workspace Write-Policy denies the mutation. Re-run ONLY with explicit operator authorization for THIS record via `--confirm-write` (per-call authorization — never a standing bypass); the authorization is logged in the result.
   - **Maintenance Mode: automatic** (work.md directive): experience ADDITIONS are auto-eligible — `record_exp.py` records the row without the per-call flag, logging the authorization honestly as `maintenance-auto` (the result JSON carries `write_authorization` + `maintenance_mode`). The automatic branch is unavailable under manual mode or on a mode directive error (fail-closed — the same `REFUSED_WRITE_POLICY` path above answers); an explicit `--confirm-write` always takes precedence over the mode and is logged as `flag`. Migration (`migrate-ids --apply`) stays flag-only in BOTH modes.
   - any other `REFUSED_*` / `ERROR` — read `reason` and repair the reported condition before retrying: an uninitialized or damaged workspace is re-created non-destructively (`python .attic/scripts/init_attic.py --target . --json`; `--confirm-nonempty` only when the operator confirms the directory is the intended workspace), and a bad framework update rolls back from its journal (`python .attic/scripts/update_attic.py restore --target . --journal .attic/reports/update-<stamp>.json --confirm-write --json` — the journal path is target-relative, so restore works from any working folder).
5. **Stable ID semantics (B1/M1):** IDs are permanent 4-digit per-book serials issued at creation under the workspace lock (derived max over book + ALL archive files + 1 — never persisted separately, so they are self-healing and re-import-convergent). They survive compaction rotation, archive moves, and git exchange verbatim, and identity comes ONLY from the ID column — `SOL-/FAIL-/OBS-` tokens in any other cell are searchable text, never identity. Legacy 5-column books append without an ID and report `migrate_recommended: true`; recall flags their derived IDs as legacy until migrated.
6. **Migrate legacy books:** `python .attic/scripts/record_exp.py migrate-ids --root . [--apply] [--json]` — default dry-run report; `--apply` writes under the Write-Policy gate and the attic lock. Backfill is archive-first chronological (deterministic), ID-bearing rows pass through verbatim (idempotent — a re-run after a failure IS the recovery path), cross-document references are accounted REPORT-ONLY with ambiguity variants (never a silent remap), and post-merge duplicate IDs are detection + warning only (instance-code resolution is the separate H2 boundary).
