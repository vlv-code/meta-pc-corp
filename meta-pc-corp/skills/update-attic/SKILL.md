---
name: update-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Safely check, apply, and roll back upstream meta-pc-corp framework updates (managed runtime under .attic/ plus already-installed owned OpenCode client copy) via scripts/update_attic.py while preserving all workspace pages and custom policies.
---

# update-attic

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- Checking whether a newer upstream `meta-pc-corp` checkout has updates for `.attic/scripts/` or `.attic/skills/`.
- Applying a snapshot-journaled framework update to an existing attic workspace.
- Rolling back a framework update from `.attic/reports/update-<stamp>.json`.

## Responsibility Boundaries

- **Owns:**
  - Checking managed framework diffs (`update_attic.py check --source <new-package-root>`).
  - Applying journaled updates (`update_attic.py apply --source <new-package-root> --check-report <saved-check.json>`) strictly confined to `.attic/{scripts,skills,hooks,adapters,manifest.json}` and an already-installed `_owner: meta-pc-corp` `.opencode/plugins/meta-pc-corp.js` copy (never creates it if absent, never touches foreign user plugins).
  - Rolling back updates cleanly via `update_attic.py restore --journal <journal-path>`.
  - Planning/applying/rolling back the OPERATOR-INVOKED structural migration (`update_attic.py migrate-plan` / `migrate-apply` / `migrate-restore`, v1.3 U2): recreates WHOLE missing structural files (policies/books) from the source templates and appends ONLY missing `.gitignore` exclusion lines — never edits existing files; never auto-creates undeclared components (authorization rides `--accept-old-install` or `policies/migration-intent.json`; without either the plan refuses naming both interpretations).
- **Must NOT do:**
  - Overwrite or modify user pages (`knowledge/**`, `tools/**`, `experience/**`, `workflows/**`, `inbox/**`, `archive/**`), foreign client plugins without the `_owner: meta-pc-corp` marker, or Red-Zone custom policies (`policies/**`, `AGENTS.md`, `.gitignore`).
  - Run an older local `.attic/scripts/update_attic.py` when upgrading across releases (for example `v1.3.1 -> v1.4.2+`) — always execute `scripts/update_attic.py` from the **verified new package** so new managed components (`manifest.json`, `hooks/`, `adapters/`, managed OpenCode client copy) are delivered in one atomic pass.

## Execution steps

1. Check for available managed updates using **`scripts/update_attic.py` from the verified NEW package** (`<new-package-root>`) and save the JSON output for `--check-report`. `--source` must be a **product package root** — the directory carrying `plugin.json` with `"name": "meta-pc-corp"`:
   - installed distribution / product checkout: point `--source` at the product root (the `meta-pc-corp/` directory inside a two-layer dev repo);
   - two-layer dev-repo ROOT is accepted too: the updater resolves the SINGLE nested product package inside and surfaces it as `source_resolved` (multiple nested candidates → ambiguity refusal, never a guess).

   ```bash
   python "<new-package-root>/scripts/update_attic.py" check --source "<new-package-root>" --target "<attic-root>" --json > check-report.json
   ```
   `check` is read-only on EVERY path (zero workspace mutations). Unverified sources are refused WITH an explanation and zero mutations (no journal, no snapshots, no lock): `REFUSED_SOURCE` (no product identity at root or in a single nested package; ambiguous candidates) or `REFUSED_SOURCE_COMPOSITION` (the package misses part of the pinned managed inventory — older than or foreign to this updater). A same-name manifest alone is never sufficient identity.
2. Review `changed_files`, `added_files`, `client_adapter_updates`, `client_adapter_notices`, and `policy_notices`; note `source_resolved`, `source_fingerprint` and `expected_before`. If `status == "UP_TO_DATE"` AND `status_split.overall == "OK"`, stop. When `status == "UP_TO_DATE"` but `status_split.overall == "ACTION_REQUIRED"` (A32: the unconditional stop hid exactly this state), continue into the integration steps below instead of reporting the update complete:
   - **Trust (A32 P0-1/P0-2):** `trust.registered == false` means the OpenCode client plugin NOOPS for this attic (guard INACTIVE — not deny) until the operator consents to registration; pre-1.4.2 attics land in exactly this state after an update. With explicit operator consent, register via `apply --register-trust` (the flag IS the consent; registration is a user-profile operation, never silent). Re-check until `trust.registered == true` and `status_split.guard == "ACTIVE"`.
   - **Client identity compatibility (A32 P0-3):** declare what the live client presents — `check --probe-model "<active-model>" --probe-endpoint "<provider endpoint>"` — and read `status_split.model_access`: `OK` / `PARTIAL` (endpoint denied by the deployed allowlist, e.g. loopback-only corp-strict) / `DENY`. `PARTIAL`/`DENY` BEFORE guard activation is a migration warning, not a failure; resolve with the governed `manage_policy` path (the `--allow-model` / `--allow-endpoint` anchors are init-time only) — never by silently weakening the policy.
   - **Hooks mode (A32 P0-4):** `hooks_mode_preserved` reports the deployed mode; migration never flips it. Changing requiredness is an explicit operator agreement first.
3. Apply the journaled update using the **same new package engine** and the saved `--check-report` (automatically creates snapshots under `.attic/reports/update-snapshots/` and refreshes `.attic/index.md`): apply re-verifies the source fingerprint and the target `expected_before` hashes and refuses with `REFUSED_STALE_CHECK` (zero writes, before any journal) on any version/content swap or target drift. Without `--check-report`, apply executes its own plan and reports `re_planned: true` (an honest notice — same source resolution and composition floor still enforced). The apply is subject to the deployed Write Policy (`policies/work.md`, §2.2 activation rules): under `deny`, an unauthorized apply refuses BEFORE any mutation — authorize per call with `--confirm-write` (never export `ATTIC_ALLOW_WRITE=1` globally); the authorization is logged in the result and report:
   ```bash
   python "<new-package-root>/scripts/update_attic.py" apply --source "<new-package-root>" --target "<attic-root>" --check-report check-report.json --confirm-write --json
   ```
4. Verify workspace health, client adapter currency, and preserved policy compatibility after updating:
   ```bash
   python .attic/scripts/inspect_attic.py --target . --read-only --json
   python .attic/hooks/install.py verify --harness <harness> --target . --json
   ```
   - **Upgrading from `v1.3.1`:** preserved `policies/access.md` from `v1.3.1` does NOT include `opencode` in `allowed_harnesses` (surfaced in `policy_notices`). Policies are never auto-modified during update; if you use OpenCode, review and apply the change explicitly with operator approval via:
     ```bash
     python .attic/scripts/manage_policy.py plan --root . --add-harness opencode --verify-harness opencode --verify-model "<active-model>" --out policy-plan.json --json
     python .attic/scripts/manage_policy.py apply --root . --plan policy-plan.json --confirm-hash <plan_hash> --confirm-write --json
     ```
   - **OpenCode client copy updated (`client_reload_note`):** restart OpenCode and verify the loaded V2 adapter (`opencode debug agents --standalone --log-level debug --print-logs` or `hooks/install.py verify --harness opencode --probe-opencode-loader`).
   - **Verify output (A32 P0-1):** both diagnostics now carry a `trust` block; `install.py verify` additionally reports `overall` — `ACTION_REQUIRED` means trust is still missing (register with consent per step 2), `PASS` means registration is confirmed. Verify remains a configuration-sanity check: a missing trust entry never fails its config gate, it only discloses.
5. If any regression occurs, restore the previous managed runtime (and updated owned `.opencode/plugins/meta-pc-corp.js` copy) from the recorded `journal_path`:
   ```bash
   python "<new-package-root>/scripts/update_attic.py" restore --journal <journal-path> --target "<attic-root>" --confirm-write --json
   ```
6. Record the update work in the agent task book (mandatory tracking; agent-book writes are pre-sanctioned):
   ```bash
   python .attic/scripts/task_ledger.py add --root . --title "framework update: <source-repo> @ <journal stamp>" --json
   ```
   then `close` it with the applied/rolled-back resolution (§3 — the framework update records its own work as tasks).
7. When `check` surfaces `migration_drift` (structural drift the code-only diff never sees), the operator-invoked repair rides the migration family — the skill NEVER runs it autonomously:
   ```bash
   python .attic/scripts/update_attic.py migrate-plan --source <product-root> --target . --json [--accept-old-install] [--out plan.json]
   python .attic/scripts/update_attic.py migrate-apply --source <product-root> --target . --plan plan.json --json [--confirm-write]
   python .attic/scripts/update_attic.py migrate-restore --manifest <migration-manifest.json> --target . --json
   ```
   Without `--accept-old-install` or a `policies/migration-intent.json` declaration, the plan REFUSES (`REFUSED_UNDECLARED`, both interpretations named per component). Apply is plan-hash bound (tampered plan → `REFUSED_PLAN_HASH`), subject to the deployed Write Policy, manifest-audited (`IN_PROGRESS → APPLIED / ROLLED_BACK` under `.attic/reports/update-snapshots/migration-<stamp>/`), and idempotent (`UP_TO_DATE` when already migrated).
