# Workspace Write Policy

Write Policy: deny

<!-- Directive block: machine-readable, boundaries.md-style discipline. The
     ONLY valid value today is `deny`; fenced blocks and HTML comments never
     activate; duplicate, conflicting, malformed, or directive-less files
     FAIL CLOSED to deny (spec §2.1). The gate engages while this file
     exists; its removal (an operator Red-Zone action via tune-attic) is the
     deliberate deactivation path. -->

## The rule

Read-only by default: the attic changes only through explicit, per-call
authorization. Mutators check this policy BEFORE any mutation; a refusal
names the authorization path and performs zero mutations.

## Authorization vocabulary (explicit-only, never implicit)

1. **Per-call CLI confirm flag** — `--confirm-write` on the mutating
   commands: `record_exp`, `curate_inbox promote`, `tune_attic apply`,
   `update_attic apply`, `compact_memory --apply`, `triage_incident
   promote`, and `init_attic` re-init of an initialized workspace. Every
   exercise is logged in the result AND the report (honest visibility, the
   Step 17 Red-Zone-override posture).
2. **Environment override** — `ATTIC_ALLOW_WRITE` exported with the exact
   value `1`. `TRUE`, `yes`, padded variants, and any other value are NOT
   authorizations (exact-value check).

Task books (s3): the agent book (`tasks/agent.md`) is pre-sanctioned —
mandatory tracking is its own authorization; the user book
(`tasks/user.md`) is explicit-flag-ONLY — the env override deliberately
does not apply to it.

## Green Zone carve-out (zero-ceremony raw intake survives)

`inbox/`, `workspace/`, `tools/drafts/`, and `.attic/runtime/` stay
free-write — raw capture and scratch work are unaffected by the Write
Policy (v1 North Star #3).

## Layers and owners (the operations matrix)

Choosing the right procedure BEFORE the first Edit is the point of this
policy. A refusal names ONE applicable next step — never global-env
authorization, never tool-cycling after a denial.

| Operation | Canonical procedure |
|---|---|
| Read / plan / diagnostics | Free within allowed access (read-only surfaces are never gated) |
| Green Zone intake (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) | Raw free-write (the carve-out above) |
| Knowledge pages (`knowledge/**`) + process texts (`workflows/**`) | `apply_changes.py plan-knowledge` → operator-approved hashed plan → apply |
| Experience rows | `record_exp.py` (per-call authorized mutator) |
| Tool-kit promotion (`tools/drafts/` → `tools/scripts/` + catalog) | `apply_changes.py plan-bundle` → operator-approved plan |
| Access rules (`policies/access.md`) | `manage_policy.py` (show/plan/apply/rollback) — a separate decision in BOTH modes |
| Policy books (`policies/work.md`, `privacy.md`, `boundaries.md`) | Separate operator decision — never auto-rewritten by update |
| Framework code (`.attic/**` delivery, package `hooks/`/`scripts/`) | Source-project patch + `update-attic` — installed runtime is never hand-edited |
| Trust / credentials | Dedicated tooling (`credentials.py`, hooks installer) — separate operator decision |
| Deletions / rotation / publishing | Separate operator decision in BOTH modes |
| Unknown / Black-Zone targets | STOP — diagnostics to the operator; no automatic allowance is promised |

The matrix is guidance prose — only the directive block above carries
policy semantics (fenced blocks and comments never activate; a malformed
or directive-less file still FAILS CLOSED to deny).

## Activation

The gate engages when this file exists in the workspace. `init-attic` on an
UNinitialized target is exempt (it scaffolds this policy itself — otherwise
initialization deadlocks); re-init/upgrade of an initialized workspace is
subject to the policy. Read-only surfaces (scans, dry-runs, checks,
`SessionStart` advisories) are never gated — there is nothing to refuse.

## Enforcement layers + honest boundary

The CLI layer is the enforceable core: every listed mutator checks this
policy before touching the filesystem. The hooks layer is best-effort on
top: it governs cooperative agents that deliver mutation payloads through
supported harness tools; a payload-blind or determined path mutates
regardless. This is a policy gate, not a sandbox — hard isolation requires
OS/filesystem-level controls (see `hooks/README.md`). A pattern miss or a
classifier gap is a detection gap, never a license to mutate.