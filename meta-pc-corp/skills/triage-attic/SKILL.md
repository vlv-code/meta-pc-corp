---
name: triage-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Run evidence-first operational incident triage in experience/tasks.md using DIAG-NNN probes, recorded stdout/stderr evidence, evidence-gated promotion to [FIX], probe closure, and Circuit Breaker discipline.
---

# triage-attic

## When to invoke skill

- Troubleshooting an operational failure, script error, or unexpected environment behavior.
- The hook Circuit Breaker warns after repeated tool failures in a 5-minute window.
- Auditing open `[PROBE]` / `[FIX]` rows in `experience/tasks.md` before compaction or handoff.

## Responsibility Boundaries

- **Owns:**
  - Managing the epistemic lifecycle in `experience/tasks.md` via `scripts/triage_incident.py`: `probe` → `record-evidence` → `promote` → `close-probe`, and `check-tasks`.
  - Requiring concrete observed command output or artifact confirmation before promoting any hypothesis to `[FIX]`.
- **Must NOT do:**
  - Promote a `[PROBE]` to `[FIX]` or claim root cause without recorded empirical evidence (`BLOCKED_NO_EVIDENCE` guard).
  - Store secrets or credentials in `hypothesis`, `discriminator`, `evidence`, or `resolution` fields.

## Execution steps

1. Check existing probes and unverified tasks:
   ```bash
   python .attic/scripts/triage_incident.py --root . check-tasks --json
   ```
2. Open a diagnostic probe with a falsifiable hypothesis and discriminator check:
   ```bash
   python .attic/scripts/triage_incident.py --root . probe --hypothesis "<hypothesis>" --discriminator "<command-or-check>" --json
   ```
3. Execute the discriminator check and record the exact observed evidence (never raw secrets):
   ```bash
   python .attic/scripts/triage_incident.py --root . record-evidence --id <DIAG-NNN> --evidence "<observed-stdout-stderr-or-artifact>" --json
   ```
4. Once evidence confirms the cause, promote to `[FIX]`, apply the fix, verify it, and close the probe:
   ```bash
   python .attic/scripts/triage_incident.py --root . promote --id <DIAG-NNN> --fix "<remediation-plan>" --json
   python .attic/scripts/triage_incident.py --root . close-probe --id <DIAG-NNN> --resolution "<verified-resolution>" --json
   ```
5. Optionally record durable lessons with `record-experience`.
