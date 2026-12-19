---
name: push-to-hive-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Orchestrate OPTIONAL pushes of an attic workspace (or the framework repo) to a corporate git / hive attic under explicit operator instruction — remote configuration only when instructed, per-push authorization every time, pre-push gates (tracked sweep, battery, hive-push second filter through the CLI, push_policy verdict) and honest JSON reports.
---

# push-to-hive-attic

The single source of truth for ALL push subtleties (spec §4.2). Push is **OPTIONAL** and **disabled by default**: the `push_policy` frontmatter field in `policies/access.md` is the switch, enabling it is a deliberate manual Red-Zone policy edit (the access.md governance page is the one egress place), and every push happens only under an explicit operator instruction given for THAT push. This skill never implies a standing permission.

## When to invoke skill

- The operator explicitly instructs a push of an attic workspace or the framework repo to a corporate git remote / hive attic, and `policies/access.md` carries `push_policy: enabled`.
- Pre-push gate orchestration is requested (tracked sweep + battery + second filter + push-gate verdict, with an honest report).
- Remote configuration is discussed — ONLY on explicit operator instruction, with an operator-supplied remote URL.

## Execution steps

1. **Verify the posture before anything else.** Read `policies/access.md` frontmatter and run the push-gate primitive:
   ```bash
   python .attic/scripts/check_access.py --push-gate --json
   ```
   `push_policy: disabled` ⇒ STOP: report the refusal (push is optional; enabling requires an explicit operator instruction — a manual Red-Zone edit per the access.md governance). With `push_policy: enabled`, the verdict additionally requires `git_remote_policy` not `forbid`; an empty `allowed_git_remotes` admits no remote until an operator adds approved URLs.
2. **Per-push explicit instruction.** Every push needs its own explicit operator instruction (never reuse a standing one). Confirm in the report which instruction authorizes this push.
3. **Remote configuration — ONLY on explicit operator instruction, using the operator-supplied remote URL.** The URL is NEVER hardcoded anywhere (skill, scripts, docs, fixtures — the product-tree URL pin `TestNoHardcodedRemoteURL` scans this tree including this file). Record the remote exactly as instructed; respect `git_remote_policy` (forbid ⇒ refuse; allowlist ⇒ the URL must be on the list).
4. **Pre-push gates, in order — all must pass; any failure stops the push with an honest report:**
   a. Tracked-mode privacy sweep CLEAN: `python scripts/check_privacy.py --profile portable-export --audit-tree --root <repo-root> --json` (framework repo posture; expect `rc=0`, `status=CLEAN`).
   b. Product battery full pass: `python tests/run_parallel.py` (from the product tree; expect 12/12).
   c. **Second filter — MUST run through the CLI surface:** `python .attic/scripts/check_privacy.py --profile hive-push --root <pushed-set> --audit-tree --json`. Raw `classify()` calls are FORBIDDEN for push gating — they bypass the push-scope exclusion layer (`tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/` never leave), the automatic waiver-ignore, and the `push_exclusions` report declaration. A `REFUSED_PUSH_SCOPE` verdict means the pushed set contains excluded content — fix the set (promote drafts via curate/harvest, or scan the proper tracked set); never bypass.
   d. Push-gate verdict from step 1 (`check_access.py --push-gate`) — re-run at push time (posture may have changed mid-orchestration).
5. **Push only when every gate is green**, then verify the remote verdict (the push command itself is operator-instruction-scoped; the git_remote_policy hook guards remain the last cooperative line).
6. **Honest report, always.** For attics: write the JSON verdicts (push-gate + second filter + sweep + battery summary) into `.attic/reports/`. For the framework repo: an operator-visible summary (gate results with exact counts, the authorizing instruction, the remote as instructed — never a stored URL constant). Record the push in the agent task book (`task_ledger.py add/close`) per the mandatory-tracking rule.

## Responsibility Boundaries

- **Owns:**
  - Push orchestration and the pre-push gate sequence (tracked sweep, battery, hive-push second filter, push-gate verdict) with CLI-surface-only enforcement.
  - Remote configuration ONLY under explicit operator instruction with the operator-supplied URL (never hardcoded).
  - Honest reporting of every verdict into `.attic/reports/` (attics) or an operator-visible summary (framework repo), including refusals.
- **Must NOT do:**
  - Configure or modify git remotes without an explicit operator instruction.
  - Push without a per-push explicit operator instruction — never imply or reuse standing permission.
  - Bypass, reorder around, or weaken any gate (including treating `REFUSED_PUSH_SCOPE` as skippable, or gating through raw `classify()` instead of the CLI).
  - Hardcode remote URLs anywhere (skill, scripts, docs, fixtures).
  - Push excluded paths (`tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/`) or work around the hive-push exclusion layer.
  - Edit `policies/access.md` to enable push on the operator's behalf — enabling is the operator's deliberate Red-Zone edit; this skill reads the verdict, it never flips the switch.
  - Widen its own authority: gates and ethics are the skill's subject matter, never its exceptions (spec §5.5/§4.5 honest boundary — the skill enforces gates, not ethics; operators own what the hive is).
