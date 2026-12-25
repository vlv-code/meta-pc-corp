---
name: init-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Initialize or non-destructively register a harness on a standalone autonomous corporate workstation attic workspace (AGENTS.md, pages, policies, .attic/ manifest, local scripts, skills, hooks, adapters, and optional read-only host profile).
---

# init-attic

## When to invoke skill

- The user explicitly asks to initialize a corporate operations attic ("Чердак") in the current folder or an explicitly named target directory (NEVER during plugin installation — plugin installation is separate and stops before init).
- An existing attic needs a second harness registered (`HEALTHY_NEW_HARNESS`) or non-destructive recovery (`PARTIAL_CORRUPTED`).
- The user wants to generate or refresh `knowledge/environment/host-profile.md` via `--probe-host`.

## Responsibility Boundaries

- **Owns:**
  - Pinning the absolute session working directory BEFORE changing directories into `<package-root>`.
  - Read-only workspace survey via `<package-root>/scripts/inspect_attic.py --target "<abs-target>" --read-only --json`.
  - Negotiating meaningful initial choices (access profile, explicitly allowed models/endpoints, host probe, hook posture for the current harness only).
  - Transactional non-destructive scaffolding of templates, `.attic/manifest.json`, `.attic/scripts/`, `.attic/skills/`, `.attic/hooks/`, `.attic/adapters/`, and `.attic/attic.json` via `<package-root>/scripts/init_attic.py`.
  - Installing and verifying hooks for the single active harness **after** the attic structure and local runtime exist (`--install-hooks`).
- **Must NOT do:**
  - Run automatically during plugin installation, even when the current directory is empty.
  - Pick an example path from documentation (e.g. `~/corp-attic`) or auto-create a child folder without explicit user instruction.
  - Install hooks before `init_attic.py` creates the attic or run `--harness all` by default.
  - Overwrite existing user pages, custom policies, or silently update an already-initialized runtime version on re-init (use `update-attic` for upgrades, `repair_attic.py` for missing files).
  - Force-initialize over a `FOREIGN_WORKSPACE`, non-empty unmarked folder, or nested subdirectory of an existing attic without explicit user confirmation (`--force-foreign`, `--confirm-nonempty`, `--allow-nested`).
  - Auto-add wildcard `*` model/provider allowlists or probe/store credentials during host discovery.

## Execution steps

1. **Pin the absolute target directory first** (before any `cd` into `<package-root>`). An explicit user-supplied path takes priority; otherwise capture the current session directory verbatim.
2. **Survey the target strictly read-only:**
   ```bash
   python "<package-root>/scripts/inspect_attic.py" --target "<abs-target>" --harness <harness> --read-only --json
   ```
3. **Inspect the returned `state` and preconditions:**
   - `FOREIGN_WORKSPACE`: STOP and ask the user for explicit confirmation before passing `--force-foreign` (name the detected markers).
   - `INCOMPATIBLE_SCHEMA`: STOP and report the schema mismatch; do not mutate the directory.
   - Non-empty unmarked `NONE`: STOP and ask for explicit confirmation before passing `--confirm-nonempty`.
   - Subdirectory of an existing attic: report the discovered parent attic root and do NOT create a nested attic accidentally.
4. **Agree only the meaningful initial choices before writing:**
   - Access profile: `corp-strict` (default, Hive off) or `corp-managed` (Hive still disabled by default).
   - Explicitly allowed model patterns (`--allow-model`) and observed endpoints (`--allow-endpoint`), never auto-widening to `*`.
   - Whether to probe local host metadata (`--probe-host`).
   - Hook posture for the **current harness only** (`--install-hooks --hooks-mode optional|required` or hook-free CLI fallback `--hooks-mode disabled`).
5. **Run the single transactional initialization plan with explicit `--target`:**
   ```bash
   python "<package-root>/scripts/init_attic.py" --target "<abs-target>" --harness <harness> --access-profile corp-strict [--allow-model "<pattern>"] [--allow-endpoint "<url>"] [--probe-host] [--install-hooks --red-policy ask] --json
   ```
   - On **fresh init**, this creates the workspace structure, deploys the autonomous local runtime (`.attic/scripts/`, `.attic/skills/`, `.attic/hooks/`, `.attic/adapters/`, `.attic/manifest.json`), builds `.attic/index.md`, connects and verifies hooks for `<harness>`, registers the attic in the user trust registry, and runs post-init verification.
   - On **re-init** (e.g. adding a second harness under `Write Policy: deny`, with explicit `--confirm-write`), existing pages, policies, and runtime files are preserved untouched; if the package build differs from `.attic/manifest.json`, report `update_available: true` and advise `update-attic` instead of silently overwriting.
6. **Check the JSON `status` honestly (never assume success):**
   - `OK` (`rc=0`): report created/skipped counts, registered harness, local `.attic/manifest.json` build ID, hook verification verdict, and any `update_hint` / policy notes.
   - `INCOMPLETE_INIT` or `INIT_ROLLED_BACK` (`rc=1`): surface `reason`, `warnings`, and `next_step` verbatim so the user can resolve the blocker cleanly.
