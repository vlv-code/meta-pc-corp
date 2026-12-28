---
name: harvest-artifact
license: MIT
compatibility: "Requires Python 3.10+"
description: Package validated draft scripts from tools/drafts/ into verified CLI tools under tools/scripts/ + tools/catalog.md (after parameterization, --help/--dry-run, privacy scan, and operator confirmation) and capture repeatable multi-step procedures into workflows/<slug>.md.
---

# harvest-artifact

> **Outside an attic workspace (W1 guard):** If the current directory (or its parents) does not contain `.attic/attic.json`, STOP immediately with a short explanation and tell the user they can run `init-attic` in a chosen folder when they want an attic. Never auto-initialize an attic or scrape corporate context from ordinary project folders.

## When to invoke skill

- A draft script in `tools/drafts/` proved useful and should be promoted to a verified reusable tool in `tools/scripts/` + `tools/catalog.md`.
- A multi-step operational procedure succeeded and should be captured as a repeatable runbook under `workflows/<slug>.md`.

## Responsibility Boundaries

- **Owns:**
  - Hardening draft scripts (`tools/drafts/`) by parameterizing hardcoded values into CLI flags/env vars, adding `--help` (and `--dry-run` for state-changing scripts), and adding clear draft metadata.
  - Verifying syntax (`curate_inbox.py scan`) and `corp-attic` privacy compliance plus artifact hygiene (`check_privacy.py --strict-artifacts` — zero `.pyc`, `.bak-*`, or unscanned binaries).
  - Obtaining explicit operator confirmation before promoting a single executable script via `curate_inbox.py promote` OR a multi-file tool kit via `apply_changes.py plan-bundle` → `apply --confirm-hash --confirm-write` into `tools/scripts/` and `tools/catalog.md`.
  - Writing repeatable operational runbooks into `workflows/<slug>.md` (via `apply_changes.py` under `Write Policy: deny`) referencing verified tools and known pitfalls in `experience/failures.md`.
- **Must NOT do:**
  - Skip syntax or `corp-attic` privacy checks.
  - Promote an executable script from `tools/drafts/` to `tools/scripts/` without explicit operator confirmation.
  - Store secrets, passwords, or private keys in scripts or workflow runbooks.

## Execution steps

1. Inspect candidate drafts and verify syntax + privacy + artifact hygiene:
   ```bash
   python .attic/scripts/curate_inbox.py scan --root . --json
   python .attic/scripts/check_privacy.py --profile corp-attic --path tools/drafts/<script-or-kit> --strict-artifacts --json
   ```
2. Harden the draft in `tools/drafts/<script>`:
   - Parameterize hostnames, paths, and options via CLI arguments or environment variables.
   - Ensure `--help` works cleanly (and `--dry-run` if the script mutates state).
   - Ensure draft header includes `status: draft` and `purpose: <concise description>`.
3. Present the diff, purpose, and safety classification (`read-only` or `state-changing`) to the operator and wait for explicit confirmation.
4. Once confirmed, promote the single script OR multi-file tool kit (and rebuild `.attic/index.md`):
   - Single script:
     ```bash
     python .attic/scripts/curate_inbox.py promote --root . --draft tools/drafts/<script> --name <target-name> --purpose "<purpose>" --safety <read-only|state-changing> --confirm-write --json
     ```
   - Multi-file tool kit (validates all `.py` syntax, privacy, zero cache/backup/binary artifacts, writes canonical `.meta.json` tool card + `tools/catalog.md` row, with rollback journal):
     ```bash
     python .attic/scripts/apply_changes.py plan-bundle --root . --draft-dir tools/drafts/<kit> --dest-dir tools/scripts/<kit> --purpose "<purpose>" --safety <read-only|state-changing> --entrypoint "<entry.py>" --out ".attic/reports/<plan>.json" --json
     python .attic/scripts/apply_changes.py apply --root . --plan ".attic/reports/<plan>.json" --confirm-hash "<plan_hash>" --confirm-write --json
     ```
5. If capturing a repeatable procedure under `workflows/<slug>.md`, stage and apply it via `apply_changes.py` (referencing promoted `tools/scripts/<target-name>` and relevant entries in `experience/failures.md`), then confirm `.attic/index.md` and `recall.py` surface it:
   ```bash
   python .attic/scripts/build_index.py --root . --json
   ```
