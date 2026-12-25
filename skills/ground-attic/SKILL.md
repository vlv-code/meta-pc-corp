---
name: ground-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Recover verified workspace context after session start, context compaction, or harness/model switching by inspecting AGENTS.md, .attic/index.md, attic state, access rules, active task-book rows, personalization pages, and open PROBE tasks.
---

# ground-attic

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- Starting work in an unfamiliar or newly resumed corporate attic session.
- Recovering orientation after context compaction or switching between AI harnesses/models.
- Verifying which facts are confirmed vs. still open `[PROBE]` hypotheses in `experience/tasks.md`.

## Responsibility Boundaries

- **Owns:**
  - Reading `AGENTS.md`, `.attic/index.md`, `policies/boundaries.md`, `policies/access.md`, and the Write-Policy state (`policies/work.md`).
  - Reading the task books: active agent tasks (`tasks/agent.md` — open / in-flight rows + checkpoint blocks) and the user book (`tasks/user.md`).
  - Reading the personalization pages (`personalization/` — always-consulted preload: communication style, standing instructions, tools/recipes) and their budget state (`pref_ledger.py list`).
  - Running read-only state and task checks (`inspect_attic.py --read-only`, `triage_incident.py check-tasks`, `check_access.py`, `task_ledger.py list`).
  - Producing a clear grounded summary separating verified book facts from open hypotheses and `[STALE]` recipes.
- **Must NOT do:**
  - Mutate policies or workspace files to silence discrepancies.
  - Treat unverified `[PROBE]` items or `[STALE]` `source-recipe` snapshots as confirmed ground truth.

## Execution steps

1. Read `AGENTS.md` and `.attic/index.md` first (do not scan all directories blindly). Then complete the MANDATORY joint preload in one deterministic pass — active agent tasks (`tasks/agent.md`), Write-Policy state (`policies/work.md`), and the personalization pages (`personalization/`): not opt-in recall, mandatory reading at every grounding (spec §5.3/§3.7).
2. Run read-only workspace and task-ledger diagnostics:
   ```bash
   python .attic/scripts/inspect_attic.py --target . --read-only --json
   python .attic/scripts/triage_incident.py --root . check-tasks --json
   python .attic/scripts/check_access.py --root . --json
   python .attic/scripts/task_ledger.py list --root . --json
   python .attic/scripts/pref_ledger.py list --root . --json
   ```
3. Open only the `knowledge/`, `tools/catalog.md`, `workflows/`, and `experience/` pages relevant to the active task.
4. Report the grounded recovery brief:
   - Attic state and registered harnesses / active access posture.
   - Active agent tasks (open / in-flight rows + checkpoint blocks from `tasks/agent.md`) and the Write-Policy state (`policies/work.md`).
   - Personalization state (page line counts vs the 120/360 budget from `pref_ledger.py list`; over-budget flags; compact-needing overflow).
   - Open `PROBE` / `FIX` items (`DIAG-NNN`) and unverified items from `experience/tasks.md`.
   - `[STALE]` `source-recipe` pages and `inbox/` / `tools/drafts/` backlog requiring attention.
   - Explicit separation between verified facts and open hypotheses.
