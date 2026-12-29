# Workspace Write Policy

Write Policy: deny
Maintenance Mode: manual

<!-- Directive block: machine-readable, boundaries.md-style discipline.
     `Write Policy:` — the ONLY valid value today is `deny`. `Maintenance
     Mode:` — valid values `manual` | `automatic`; absent means `manual`.
     Fenced blocks and prose comments never activate; duplicate, conflicting,
     malformed, or directive-less files FAIL CLOSED (a Write-Policy error
     denies; a Maintenance Mode error blocks automatic authority — a policy
     error is never consent). The gate engages while this file exists; its
     removal (an operator Red-Zone action via tune-attic) is the deliberate
     deactivation path. Mode switches ride tune-attic plans ONLY (preview +
     rollback); existing books are never rewritten at update or re-init. -->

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

## Maintenance Mode

`Maintenance Mode: manual` (the default) or `Maintenance Mode: automatic`
controls WHEN consent is asked for — never WHAT may be touched:

- **manual** — the agent shows one consolidated plan, waits for operator
  consent, then applies it, verifies the result, and reports.
- **automatic** — the agent processes allowed materials within the delegated
  task on its own (the plan engine remains mandatory), saves the knowledge,
  verifies the result, and reports what was done, what was deferred, and
  why; it asks when a decision falls outside the mode.

Operations eligible under **automatic** mode (the narrow set — everything
else stays a separate operator decision): knowledge pages and workflow
texts through the plan engine (`apply_changes.py plan-knowledge`),
experience additions (`record_exp.py`), and reversible archival inside a
verified operation (paired source→archive legs with confirmed provenance
and content integrity). A mixed plan is never auto-applied whole and never
trimmed — each group gets its own plan; a bare deletion is a separate
decision in BOTH modes.

Discipline:

- An absent directive means `manual` — including installs where no mode was
  explicitly chosen. A missing `policies/work.md` keeps the legacy inactive
  Write-Policy semantics: NO automatic authority.
- An empty, repeated, contradictory, or unknown directive BLOCKS automatic
  authority with diagnostics (fail-closed — a policy error is never consent).
  Examples in code blocks and comments never activate.
- Switching modes rides the tune-attic plan machinery ONLY (preview +
  rollback; the directive is validated before the plan applies).
- A chat remark never changes persistent settings: a request to agree on
  everything today narrows the mode for the CURRENT task only; «разбери
  этот пакет автоматически» under manual is ONE limited-plan consent;
  actions beyond the approved package need a new decision.
- Hard constraints (both modes): the direct-edit ban on protected targets via
  Edit/Write/Patch/shell STAYS; the mode never extends Git/access/privacy/
  Red-Zone policy and never changes model or client access profiles;
  automatic processing starts no background sweeps, opens no new resources,
  changes no servers, publishes nothing, and alters no protection.
- Protected and unsupported actions stay closed under automatic mode;
  refusals still name ONE applicable next step (the layer table below).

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