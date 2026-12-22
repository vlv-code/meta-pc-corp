# Architectural Review Backlog (`meta-pc-corp` v1.1 Hardening Wave)

- **Recorded:** 2026-12-17
- **Source:** External architectural review of `docs/superpowers/plans/2026-12-17-meta-pc-corp-v1.md` + official hook documentation verification (Codex, Gemini CLI, GitHub Copilot).
- **Status:** Historical (re-label 2026-12-22; original «In flight») — §1 and §3 shipped 2026-12-18 (v1.1 P0 wave); §2 still gated (access profiles; gating state NOT re-verified this wave); remainder tracked for the post-v1 hardening wave (note: Task 7 hooks incorporate verified Codex/Gemini/Copilot schemas directly in v1).

---

## 1. Deterministic Attic Recall (`scripts/recall.py`) — Priority: P0 — SHIPPED 2026-12-18
- **Shipped** (v1.1 P0 wave, Step 11): `scripts/recall.py` + `tests/test_recall.py` (25 tests) + `templates/AGENTS.md` 5-step working loop (`Orient → Recall → Reuse → Work → Capture`).
- Add zero-dependency `scripts/recall.py --query "<text>" --budget 4000 --json` searching across `tools/scripts` + metadata cards + `tools/catalog.md`, `knowledge/**`, `experience/{solutions,failures,observations}.md` (with stable IDs `SOL-NNN`, `FAIL-NNN`, `OBS-NNN`), `workflows/**`, and `tools/drafts/`.
- Structured output sections: `RELEVANT TOOLS`, `RELEVANT KNOWLEDGE`, `KNOWN PITFALLS`, `PREVIOUS SOLUTIONS`.
- Update `templates/AGENTS.md` working loop to `Orient → Recall → Reuse → Work → Capture`.

## 2. Fail-Closed Corporate Access Profiles (`corp-strict` / `corp-managed`) — Priority: P0
- Replace wildcard default (`allowed_harnesses: ["*"]`, `allowed_models: ["*"]`, `unknown_model_policy: warn`) with explicit profiles selectable during `init-attic --access-profile corp-strict | corp-managed` (default: `corp-strict`).
- `corp-strict`: `unknown_model_policy: deny`, explicit local model allowlist, and `allowed_endpoints` check (provider base URLs such as `http://127.0.0.1:*` / `http://localhost:*` / approved corporate inference servers).
- Document honest security boundary in `policies/access.md` and `hooks/README.md`: hooks govern cooperative agents; hard data isolation requires OS/network-level controls.

## 3. Cross-Process File Locking (`attic_lock()`) + Concurrency Stress Test — Priority: P0 — SHIPPED 2026-12-18
- **Shipped** (v1.1 P0 wave, Step 13): `attic_lock()` / `@workspace_lock` in `scripts/_common.py` wrapping all 13 mutating entry points across the 7 mutator scripts + `tests/test_attic_lock.py` (17 tests incl. 6-process stress).
- `os.replace()` alone prevents torn writes but does NOT prevent read-modify-write lost updates under concurrent agents.
- Add cross-platform `attic_lock()` in `scripts/_common.py` (atomic `O_CREAT | O_EXCL` lockfile with PID/stale-TTL and retry/timeout) and wrap all mutating operations: `record_exp`, `compact_memory`, `triage_incident`, `curate_inbox`, `build_index`, `tune_attic`, `update_attic`.
- Add mandatory stress test: 6 independent OS processes concurrently writing experience entries and running compaction with zero lost updates.

## 4. Verified Harness Hook Schemas & Compatibility Matrix — Priority: P0 (Incorporated into Task 7)
Verified via official docs (Codex hooks, Gemini CLI hooks reference, GitHub Copilot hooks reference):
- **Codex:** `SessionStart` uses `hookSpecificOutput.additionalContext`; `PreToolUse` must parse `apply_patch` payloads (`tool_input.command` / patch text) and evaluate **all** files touched by a single patch.
- **Gemini CLI:** Agent context uses `hookSpecificOutput.additionalContext` (`systemMessage` is user UI only); `SessionStart` is advisory-only and cannot block startup, so access policy enforcement must execute on `BeforeTool`.
- **GitHub Copilot:** Interactive CLI supports `permissionDecision: "ask"` on `preToolUse`; hook timeouts fail open (document explicitly).
- Maintain a truth matrix in `hooks/README.md`: `Harness | Schema | Integration | Live` (keep `Live` honestly marked `PENDING` until live client verification runs).

## 5. Privacy Engine & `export-sanitized` Hardening — Priority: P0
- Disable `PRIVACY-WAIVE` during final export verification (`ignore_waivers=True`).
- Fail closed on **all** redactable categories during final export verification, including `REVIEW` categories (`EMAIL`, `SESSION_ID`, `DOMAIN_ACCOUNT`).
- Add `--include-untracked` mode to `check_privacy.py --audit-tree` for scanning non-gitignored untracked files prior to export/publish.
- Explicitly refuse binary files in `export_sanitized.py` (fail-closed, never silently skip or pass through).
- Sanitize filenames/paths in export reports and mark export status as `SANITIZED_PENDING_REVIEW` (mandatory human review before external transmission, because regexes cannot reliably detect internal department names, employee surnames, or business prose).

## 6. Script Maturity Lifecycle & SHA-256 Integrity Cards — Priority: P1
- Expand tool lifecycle beyond `draft → verified` to: `draft → syntax_checked → tested → verified → deprecated`.
- Store tool metadata card (`tools/scripts/<name>.meta.json`: `name`, `version`, `platform`, `status`, `safety`, `requires`, `tags`, `last_verified`, `successful_runs`, `failed_runs`, `sha256`).
- Automatically invalidate `verified` status whenever on-disk script `sha256` diverges from its card (`unverified_modified`), surfaced in `build_index.py`, `inspect_attic.py`, `curate_inbox.py`, and `recall.py`.

## 7. Tighter Controls on `tune_attic.py apply` — Priority: P1
- Require explicit `--confirm-sha256 <plan_sha256>` binding operator approval to an exact plan file.
- Verify per-target `base_sha256` in plan entries before modifying files (TOCTOU guard).
- Refuse `apply` when `policies/boundaries.md` sets `Red-Zone Policy: deny` (unless sanctioned operator override `ATTIC_ALLOW_RED_ZONE=1` is explicitly exported).
- Record `IN_PROGRESS` → `APPLIED` / `ROLLED_BACK` state transitions in the snapshot manifest to support recovery after crash/abrupt termination.

## 8. Cross-Agent End-to-End Acceptance Test (Agent A → Agent B) — Priority: P1
> Status 2026-12-18: delivered ADDITIVELY per operator ruling (escalation `h-06ff1f97054a` → adjudication `h-777dd8c090fb`): the 10-step scenario lives in `tests/test_acceptance_e2e.py`; the `test_integrity.py` lifecycle e2e is retained untouched as the plumbing-mechanics pin; "replace" satisfied in substance.
- Replace minimal lifecycle smoke test with a full 10-step acceptance scenario:
  1. Agent A (`claude-code`) initializes attic, solves inventory task, leaves script + `source-recipe` + `observations.md`/`failures.md` entry, promotes/tests tool, exits.
  2. Agent B (`codex`) starts with empty context, receives a differently worded task, discovers the tool + recipe + pitfall via `recall.py`, reuses them, and records the new outcome.
