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
  - Reading the personalization pages (`personalization/` — always-consulted preload: active `avatar.md` if present, `preferences.md`, standing instructions, tools/recipes) and their budget state (`pref_ledger.py list`), ONLY after checking access policy (`check_access.py`) and strictly within the current attic (never injecting personal pages into global rules or outside the attic).
  - Running read-only state and task checks (`inspect_attic.py --read-only`, `triage_incident.py check-tasks`, `check_access.py`, `task_ledger.py list`, `pref_ledger.py list`).
  - Producing a clear grounded summary separating verified book facts from open hypotheses, `[STALE]` recipes, and prior-session records vs current-session checks (never attributing a prior session's check as performed by this session).
- **Must NOT do:**
  - Mutate policies or workspace files to silence discrepancies.
  - Treat unverified `[PROBE]` items or `[STALE]` `source-recipe` snapshots as confirmed ground truth.

## Execution steps

1. Read `AGENTS.md` and `.attic/index.md` first (do not scan all directories blindly). Check access policy (`check_access.py`) before loading personal context, then complete the MANDATORY joint preload in one deterministic pass — active agent tasks (`tasks/agent.md`), Write-Policy state (`policies/work.md`), and the active personalization pages (`personalization/avatar.md` when present, `personalization/preferences.md`): not opt-in recall, mandatory reading at every grounding and after context compaction (spec §5.3/§3.7). Never treat examples inside `avatar.md` as live operational facts, and never confuse `avatar.md` with `identity.md` (instance ID).
2. Run read-only workspace and task-ledger diagnostics:
   ```bash
   python .attic/scripts/inspect_attic.py --target . --read-only --json
   python .attic/scripts/triage_incident.py --root . check-tasks --json
   python .attic/scripts/check_access.py --root . --json
   python .attic/scripts/task_ledger.py list --root . --json
   python .attic/scripts/pref_ledger.py list --root . --json
   ```
3. Open only the `knowledge/`, `tools/catalog.md`, `workflows/`, and `experience/` pages relevant to the active task.
   - Only for a task requiring authorized sign-in, prefer existing approved SSO. If unavailable, use `python -I -B .attic/scripts/credentials.py doctor` and `status --profile <alias>`. `BOUND` verifies the binding only. Use `run --profile <alias>` for the approved task. For first use review the verified read-only tool and destination with the operator and use `request --profile <alias> --tool <file.py>` once. Use the default dialog or one listed by `doctor` via `--dialog`. Linux supports Pinentry, Zenity or KDialog. Windows uses the Password field of CredUI. Saving requires separate explicit consent and `--remember --confirm-write`. Without a GUI, offer the same command with `--terminal` for the operator's own terminal. Never collect the value in chat, preload a vault, change client permissions or retry a refusal through another channel.
4. Report the grounded recovery brief:
   - Attic state and registered harnesses / active access posture.
   - Active agent tasks (open / in-flight rows + checkpoint blocks from `tasks/agent.md`) and the Write-Policy state (`policies/work.md`) — including the `Maintenance Mode` state (`manual` | `automatic` | directive error, surfaced by `inspect_attic.py`). Grounding is READ-ONLY in every mode; no automatic authority is exercised, assumed, or inherited from grounding.
   - Personalization state (active `avatar.md` presence, page line counts vs the 120/360 budget from `pref_ledger.py list`, protected pages `avatar`/`identity`/`synonyms`, and `pref_ledger.py compact --dry-run` preview if over budget).
   - Open `PROBE` / `FIX` items (`DIAG-NNN`) and unverified items from `experience/tasks.md`.
   - `[STALE]` `source-recipe` pages and `inbox/` / `tools/drafts/` backlog requiring attention.
   - Explicit separation between verified facts and open hypotheses.
