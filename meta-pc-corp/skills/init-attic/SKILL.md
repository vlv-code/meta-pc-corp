---
name: init-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Initialize or non-destructively repair a standalone corporate workstation attic workspace (AGENTS.md, pages, policies, .attic/ state, fallback scripts and skills, and optional read-only host profile).
---

# init-attic

## When to invoke skill

- The user wants to create a new standalone corporate operations attic ("Чердак") in a target directory.
- A directory is `PARTIAL_CORRUPTED` or `HEALTHY_NEW_HARNESS` and needs non-destructive scaffolding or additional harness registration.
- The user wants to generate or refresh `knowledge/environment/host-profile.md` via `--probe-host`.

## Responsibility Boundaries

- **Owns:**
  - Read-only workspace survey via `scripts/inspect_attic.py --read-only`.
  - Non-destructive scaffolding of templates, `.attic/scripts/`, `.attic/skills/`, and `.attic/attic.json` via `scripts/init_attic.py` — including the v1.2 workspace sections: `tasks/` (two task books + archive), `personalization/` (seeds + archive), the policy pages `work.md` + `privacy.md`, and the gitignore exclusions.
  - Read-only local OS/tool probing into `knowledge/environment/host-profile.md` (`--probe-host`).
  - Installing harness hook configurations via `hooks/install.py` when requested.
- **Must NOT do:**
  - Overwrite existing user knowledge, tools, experience, workflows, inbox, or policy files.
  - Force-initialize over a `FOREIGN_WORKSPACE` (e.g., a `meta-project` repo with `.agents/`, `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`) without explicit user confirmation (`--force-foreign`).
  - Probe or store credentials, private keys, or sensitive tokens during host discovery.

## Execution steps

1. Run a read-only survey of the target directory:
   ```bash
   python scripts/inspect_attic.py --target <target-dir> --harness <harness> --read-only --json
   ```
2. Inspect the returned `state`:
   - `FOREIGN_WORKSPACE`: STOP and ask the user for explicit confirmation before passing `--force-foreign` (explain which foreign markers were found).
   - `INCOMPATIBLE_SCHEMA`: STOP and report the schema mismatch; do not mutate the directory.
   - `NONE`, `HEALTHY_NEW_HARNESS`, `HEALTHY_ACTIVE`, or `PARTIAL_CORRUPTED`: preview with `--dry-run` if unsure, then initialize non-destructively:
     ```bash
     python scripts/init_attic.py --target <target-dir> --harness <harness> --probe-host --access-profile corp-strict --json
     ```
     `--access-profile` selects the fail-closed access policy rendered into `policies/access.md`: `corp-strict` (default) or `corp-managed`; unknown names are refused fail-closed and nothing is deployed.
3. Optionally install harness hooks in the target attic workspace if the user uses a supported hook harness (`claude-code`, `zcode`, `antigravity`, `codex`, `gemini`, `cursor`, `copilot`):
   ```bash
   python hooks/install.py install --harness <harness> --red-policy ask --target <target-dir>
   python hooks/install.py verify --harness <harness> --target <target-dir> --json
   ```
   `verify` is read-only and parse-only: it checks every owned stored entry (dispatch-path existence + `--harness`/`--event`/`--red-policy` shape against the installer grammar) and runs live dry-run probes; stored command text is never executed. A moved or stale installation (dangling stored path after a cache-dir move, version replacement, or re-install elsewhere) FAILs honestly naming the path — the remediation is to re-run `install` (idempotent; it rewrites entries at the current location). The additive `identity` disclosure reports which stored harness identity the config carries; on the shared Claude Code/ZCode surface the canonical identity is `claude-code` under `--harness all` (zcode is deduped — no double execution). Note: the stored `--harness` string drives the runtime allowed-client evaluation, so a customized `allowed_harnesses` list must cover the installed identity family (the shipped template default allows both `claude-code` and `zcode`).
4. Read the generated `.attic/index.md` and `policies/access.md`, verify the scaffolded v1.2 sections (`tasks/agent.md` + `tasks/user.md` + `tasks/archive/`; `personalization/` seeds + `archive/`; `policies/work.md` + `policies/privacy.md`; gitignore excludes `tasks/` + `personalization/`), and confirm the deployed `AGENTS.md` working loop carries the joint Orient preload (agent task book + Write-Policy state + personalization pages — one deterministic read at every agent entry). Then report created/skipped counts and any `unknown_model_policy` / allowlist notes to the user.
