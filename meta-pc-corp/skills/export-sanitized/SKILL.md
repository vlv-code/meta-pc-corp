---
name: export-sanitized
license: MIT
compatibility: "Requires Python 3.10+"
description: Safely export a single artifact or bounded multi-source context-pack under the strict portable-export privacy profile with deterministic redaction and mandatory post-redaction verification.
---

# export-sanitized

## When to invoke skill

- Exporting a script, workflow, or knowledge note outside the corporate attic (`artifact` mode).
- Preparing a bounded, sanitized `context-pack` brief for an external cloud LLM or colleague (`context-pack` mode).

## Responsibility Boundaries

- **Owns:**
  - Running `scripts/export_sanitized.py artifact` or `scripts/export_sanitized.py context-pack` under the `portable-export` profile.
  - Enforcing fail-closed refusal on secrets (`PRIVATE_KEY`, `CREDENTIAL`) and mandatory post-redaction verification before emitting or writing output.
  - Reminding the operator to manually review prose for non-regex corporate context (e.g., internal project names, people, organizational prose) before sending externally.
- **Must NOT do:**
  - Export unredacted corporate infrastructure identifiers (`INTERNAL_IP`, `INTERNAL_DNS`, `UNC_PATH`, `DOMAIN_ACCOUNT`, `LOCAL_USER_PATH`) or raw secrets.
  - Bypass post-redaction verification or manually strip privacy refusal errors.

## Execution steps

1. Choose the export mode:
   - **Single artifact:**
     ```bash
     python .attic/scripts/export_sanitized.py artifact --root . --path <relpath> [--out <output-file>] --json
     ```
   - **Multi-source context pack (by query or explicit file list):**
     ```bash
     python .attic/scripts/export_sanitized.py context-pack --root . --query "<keywords>" --max-chars 8000 [--out <output-file>] --json
     ```
     or:
     ```bash
     python .attic/scripts/export_sanitized.py context-pack --root . --files "<rel1>,<rel2>" --max-chars 8000 [--out <output-file>] --json
     ```
2. Check the exit code and JSON `status`:
   - `EXPORTED` (`rc=0`): review `redactions` count and `content` / `out_path`.
   - `REFUSED_SECRET` / `REFUSED_RESIDUAL_LEAK` (`rc=1`): STOP and report which file/category/line/digest8 triggered refusal (never echo secret values).
3. If writing an output file, double-check it with `check_privacy.py`:
   ```bash
   python .attic/scripts/check_privacy.py --profile portable-export --path <output-file> --json
   ```
4. Remind the operator to review the redacted prose for non-regex corporate context (team names, internal codenames, business details) before sending externally.
