---
name: tune-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Analyze operational friction across reports, experience logs, and boundaries, and stage/apply approved Red-Zone edits to AGENTS.md, policies/**, or .gitignore as a single snapshot-backed batch via tune_attic.py.
---

# tune-attic

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- The operator explicitly asks to tune, tighten, or adjust attic rules (`AGENTS.md`, `policies/boundaries.md`, `policies/access.md`, `.gitignore`) based on accumulated friction.
- Analyzing friction metrics (`inbox` backlog, stale recipes, `failures.md` / `observations.md` patterns, boundary audit gaps).
- Rolling back a previous tuning batch using `tune_attic.py restore`.

## Responsibility Boundaries

- **Owns:**
  - Read-only friction analysis (`tune_attic.py analyze`) across `.attic/reports/`, `experience/*.md`, and workspace state.
  - Staging approved Red-Zone edits (`AGENTS.md`, `policies/**`, `.gitignore`) into a structured JSON plan in `.attic/reports/tune-<ts>.json` (Yellow Zone).
  - Applying an operator-approved batch plan via a **single** command (`python .attic/scripts/tune_attic.py apply --plan <report> --confirm-sha256 <plan_sha256>`), with snapshot-backed rollback (`restore --plan <report>`).
- **Must NOT do:**
  - Run `tune_attic.py apply` during background, scheduled, or unprompted passes (unprompted passes MUST remain read-only proposals only).
  - Perform routine `inbox/` curation or delete corporate `knowledge/` / `experience/` content.
  - Bypass `corp-attic` privacy or policy syntax validation.

## Execution steps

1. Run read-only friction analysis and boundary audit:
   ```bash
   python .attic/scripts/tune_attic.py analyze --root . --json
   python .attic/scripts/check_boundaries.py --root . --audit-tree --json
   ```
2. Determine execution mode:
   - **Unprompted / background / read-only check:** Present proposed policy/manual adjustments as text recommendations only. STOP before staging or applying edits.
   - **Manual operator invocation of `tune-attic`:** Draft the scoped Red-Zone changes (`AGENTS.md`, `policies/**`, `.gitignore`) into a plan JSON file `.attic/reports/tune-<YYYYMMDDTHHMMSSZ>.json` (Yellow Zone — zero per-file prompts) with `"plan_id"` and `"edits": [{"path": "...", "content": "..."}]`.
3. Apply the entire batch in **one** CLI command (triggers at most one confirmation across hook harnesses):
   ```bash
   python .attic/scripts/tune_attic.py apply --root . --plan .attic/reports/tune-<YYYYMMDDTHHMMSSZ>.json --confirm-sha256 <plan_sha256> --json
   ```
4. Verify post-apply policy and boundary checks; if anything regresses, roll back immediately:
   ```bash
   python .attic/scripts/tune_attic.py restore --root . --plan .attic/reports/tune-<YYYYMMDDTHHMMSSZ>.json --json
   ```
