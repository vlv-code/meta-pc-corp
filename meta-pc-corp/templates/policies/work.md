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