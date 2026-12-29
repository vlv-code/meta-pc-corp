# Thin Cross-Harness Hooks Layer (`hooks/`)

`hooks/` provides a zero-dependency Python 3.10+ adapter connecting 7 AI coding harnesses to the policy and inspection scripts in `scripts/`.

## Architecture

- **`hooks/dispatch.py`**: Single CLI entrypoint invoked by harness hook events. Reads one JSON payload from `stdin` and emits strictly one valid JSON object to `stdout` (diagnostics go to `stderr`).
- **Zero Duplicated Policy Engines**: Delegates directly to `scripts/inspect_attic.py`, `scripts/check_boundaries.py`, `scripts/check_access.py`, `scripts/compact_memory.py`, and `scripts/triage_incident.py`.
- **Silent No-Op Outside Attic**: If `.attic/attic.json` or `policies/boundaries.md` is missing from the workspace (including inside a `meta-project` repo with `.agents/`), `dispatch.py` immediately returns `{}` with exit code `0` and performs zero writes.
- **Zero Workspace Writes**: `session-start`, `pre-tool-use`, `pre-invocation`, and `pre-compact` perform zero filesystem writes. Circuit Breaker state for `post-tool-use` / `post-tool-use-failure` lives strictly in `Path(tempfile.gettempdir()) / "meta-pc-corp-cb"`.

### Global adapter first (OpenCode)

The canonical OpenCode adapter scheme is **one global JS plugin per user** (`hooks/install.py install-global --harness opencode` → `~/.config/opencode/plugins/meta-pc-corp.js`). Attics carry the **local runtime only** (`.attic/scripts`, `.attic/skills`, `.attic/hooks`, `.attic/adapters`) plus their trust registration — re-installing the JS client plugin at every `init-attic` is not required. Co-installed global + per-attic client copies are evaluated exactly once in-process (the plugin's dedup guarantee), but the copies can drift: `install.py detect` (and `detect_installed_adapters`) report an owner-marked `adapter_copies` list with a `duplicate_verdict` of `NONE` / `SINGLE` / `DUPLICATE` plus an honest reason. Migration is **consent-gated and never deletes**: `update_attic.py apply --migrate-adapters` (or `init_attic.py --migrate-adapters`) quarantines the per-attic client copy under `.attic/runtime/deprecated-adapters/` with a provenance sidecar when exactly one managed v2 global adapter is canonical; foreign (unowned) copies or multiple managed globals fail closed with `REFUSED_AMBIGUOUS`.

## Supported Events & Behavior

- **`session-start`**: Evaluates `policies/access.md`, inspects workspace state, open `PROBE` count, stale `source-recipe` paths, and memory compaction status, injecting a compact digest (`<= 4000` chars) with `Read .attic/index.md before exploring the workspace.`
- **`pre-tool-use`**:
  0. Always permits built-in operator dialog tools (`question`, `ask_question`, `ask_user`, `askuserquestion`, `request_user_input`, `prompt_user`, `notify_user`) so a policy or model refusal never locks the agent out of asking the operator for diagnosis or confirmation.
  1. Evaluates `policies/access.md` (`allowed_harnesses`, `allowed_models`, `unknown_model_policy`) across all harnesses.
  2. Applies ADR #15 read-only exemption (`read`, `read_file`, `view_file`, `grep`, `grep_search`, `glob`, `list_dir`, `find_by_name`, `ls`) so Red-Zone reads are never blocked.
  3. Guards shell tools (`bash`, `run_command`, `shell`, `terminal`, `execute_command`, `powershell`, etc.) against `git push` / external `git remote` under `git_remote_policy: forbid`, `git commit --no-verify`, token leaks, and inline `apply_patch` heredocs. `ATTIC_ALLOW_RED_ZONE=1` never bypasses shell `git push` or secret guards.
  4. Classifies file write/edit targets and all paths touched by Codex `apply_patch` (`*** Update/Add/Delete File:` and `*** Move to:`) against `policies/boundaries.md`.
- **`post-tool-use` / `post-tool-use-failure` / `pre-invocation`**: Tracks repeated tool errors in a 5-minute sliding window in OS temp and emits a Circuit Breaker reminder recommending `triage-attic` (`PROBE -> record-evidence -> promote`) at `>= 2` failures.
- **`pre-compact`**: Reminds the agent of open `PROBE` items and pending `experience/*.md` compaction.

## `Red-Zone Policy` Precedence

1. `policies/boundaries.md` (`Red-Zone Policy: ask | force_ask | deny`) always overrides the CLI `--red-policy` flag.
2. Parse errors or conflicting directives in `policies/boundaries.md` fail closed to `deny`.
3. `ATTIC_ALLOW_RED_ZONE=1` permits Red/Black file edits only; shell `git push`, `--no-verify`, and secret guards remain enforced.
4. On harnesses without interactive `ask` (`codex`, `cursor`), `ask` and `force_ask` degrade fail-closed to `block` / `deny` (`rc=2`).
5. The Write-Policy layer (v1.2 §B) stacks on top: in a `Write Policy: deny` workspace, non-Green-Zone edits are denied even with `ATTIC_ALLOW_RED_ZONE=1` unless `ATTIC_ALLOW_WRITE=1` (exact value) is exported — the Write Policy demands its own authorization.

## Honest Boundaries

- **Gemini CLI `SessionStart`**: `SessionStart` is advisory-only in Gemini CLI and cannot block session startup; access policy enforcement (`allowed_harnesses`, `allowed_models`) is enforced on `BeforeTool` (`pre-tool-use`).
- **GitHub Copilot Timeout**: Copilot hooks run with a platform timeout and fail open if a hook process hangs or times out; keeping `dispatch.py` stdlib-only and fast avoids timeout drift.
- **Model Identifier Visibility**: Some harnesses omit the active model ID from hook payloads (`ATTIC_MODEL` may also be used); when unknown, `check_access.py` applies `unknown_model_policy` (`warn` or `deny`).
- **Endpoint Allowlist Visibility**: `allowed_endpoints` is an engine-side check (`check_access.py --endpoint <url>`); hook payloads do not yet expose the provider endpoint, so in-hook enforcement applies only to endpoint strings a harness actually reports. An empty allowlist denies any presented endpoint (fail closed).
- **Cooperative-Agent Boundary**: These hooks and `policies/access.md` are configuration-level policy for **cooperative** agents, not a security perimeter — a non-cooperative process can bypass them. Hard isolation requires OS-level controls (dedicated user accounts, sandboxing, file permissions) and network-level egress controls; see the "Honest Security Boundary" section in `policies/access.md`.
- **Write-Policy Boundary (v1.2 §B / s2; library enforcement Assignment 4)**: the Write-Policy mutation class in `dispatch.py` governs **cooperative** agents that deliver mutation payloads through supported harness tools — Edit/Write-shaped calls targeting non-Green-Zone paths, and mutation-shaped Bash commands, deny under `Write Policy: deny` unless `ATTIC_ALLOW_WRITE=1` (exact value) is exported (scoped book mutators are FLAG-ONLY: explicit `--confirm-write` / `--user-book` / `--personalization` consent). Since Assignment 4 the same gate is enforced **inside the library**: bare calls into the gated mutators of `scripts/*.py` fail closed with `REFUSED_WRITE_POLICY` (a tune plan additionally requires the operator `confirm_sha256` raw-bytes binding), and the CLI passes per-call confirmations through. The determined-path caveat REMAINS: direct file writes that bypass the library mutate regardless — the enforcement value is gating the **cooperative-but-sloppy** path (agents and code mutating through supported mutators), and the Write Policy remains a configuration-level policy gate, not an OS sandbox; hard isolation requires filesystem-level controls. The Green Zone (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) stays free-write; the gate engages only when `policies/work.md` exists and stays a silent no-op outside attics.
- **Test Fixture Posture (Assignment 4 transparency note)**: the two acceptance classes in `tests/test_acceptance_e2e.py` (`TestAcceptanceScenarioE2E`, `TestAcceptanceNegatives`) and the two Red-Zone e2e pins in `tests/test_integrity.py` are sanctioned to authorize lifecycle mutations through scoped `ATTIC_ALLOW_WRITE=1` fixtures/pins — those tests assert recall/lifecycle contracts, not write-gate behavior. The gate contract itself is pinned by the `TestWritePolicyLibraryEnforcementA4` families with per-call confirmation discipline (bare → refusal; confirmed → allowed). The fixture posture does not weaken those pins.

## CLI Usage

```bash
# Detect already-installed local and global adapters (read-only)
python hooks/install.py detect --target /path/to/attic --json

# Install hooks for ONE chosen active harness (recommended default — avoid --harness all unless explicitly needed)
python hooks/install.py install --harness <harness> --red-policy ask --target /path/to/attic

# Verify config markers, dispatch syntax, and live dry-run probes
python hooks/install.py verify --harness <harness> --target /path/to/attic --json

# Cleanly remove only meta-pc-corp entries (preserves user & meta-project hooks)
python hooks/install.py uninstall --harness <harness> --target /path/to/attic

# Migrate managed hook records after a move/upgrade of an old installation
# (report-only default; --apply is the SEPARATE explicit approval — originals
# saved under .attic/runtime/ (Git- and Hive-excluded), foreign hooks/order/
# settings/interpreter/red_policy preserved, affected configs restored on
# error, zero records on re-migration; missing runtimes propose canonical
# restore first and are never rebound; adapter duplication stays the
# separate update_attic.py apply --migrate-adapters consent mechanism)
python hooks/install.py migrate-hooks --target /path/to/attic --dry-run --json
```

Target config paths relative to `--target`:
- `claude-code` / `zcode`: `.claude/settings.json`
- `antigravity`: `.attic/hooks.json`
- `codex`: `.codex/hooks.json`
- `gemini`: `.gemini/settings.json`
- `cursor`: `.cursor/hooks.json`
- `copilot`: `.github/hooks/meta-pc-corp.json`
- `opencode`: `.opencode/plugins/meta-pc-corp.js` (plus optional trust-gated global `~/.config/opencode/plugins/meta-pc-corp.js` via `install-global` / `uninstall-global`)

### Verify Probes and Access Profiles

`verify` is a **configuration sanity check for cooperative agents — not a security perimeter**: it confirms the installed hooks are wired correctly and return honest verdicts. It cannot constrain a non-cooperative process (see "Honest Boundaries" above).

Since the fail-closed access profiles (Step 12), probes run under an explicit, deterministic **probe identity** `local/attic-verify`, declared via `ATTIC_MODEL` for each probe subprocess. The identity is legitimate under every shipped profile (`corp-strict` / `corp-managed` allow `local/*`; legacy wildcard policies accept anything), so access-policy evaluation passes and the probes surface the *boundary* verdicts they exist to check (green → allow, red → effective red policy, ADR-15 read exemption → allow, `git push` → block/deny).

Before the live probes, `verify` runs an **honest preflight** against the deployed `policies/access.md`:

- malformed or missing policy → `FAIL` naming the parse error (fail closed; live probes are not run);
- probe identity or harness not allowed by the deployed allowlists → `FAIL` naming the identity and reason — never a silent pass;
- otherwise an `access_policy: true` check is added and all five probes run.

Legacy warn-era workspaces (wildcard or local-model allowlists) verify exactly as before. An attic whose policy deliberately excludes the probe identity gets an honest fail-closed verdict: widen `allowed_models` (e.g., add `local/*`) or re-initialize with a standard profile.

## Compatibility Truth Matrix

| Harness | Schema | Integration | Live |
|---|---|---|---|
| Antigravity | PASS | PASS | PENDING |
| Claude Code | PASS | PASS | PENDING |
| ZCode | PASS | PASS | PENDING |
| Codex | PASS | PASS | PENDING |
| Gemini CLI | PASS | PASS | PENDING |
| GitHub Copilot | PASS | PASS | PENDING |
| Cursor | PASS | PASS | PENDING |
| OpenCode | PASS | PASS | PENDING |

**Live-column status (audit 2026-12-18, Step 14 reduced route):** the `Schema` and `Integration` cells were re-verified against the implemented code — `install.py` carries a per-harness schema builder for all 7 rows (config paths exactly as listed above), `dispatch.py` accepts all 7 as `--harness` choices with per-harness decision/exit-code mapping, and the `verify` surface (5 probes under the declared `local/attic-verify` identity with honest fail-closed preflight) matches the "Verify Probes and Access Profiles" section. `Live` stays `PENDING` for every harness: the target harness CLIs (`codex`, `gemini`, `copilot`, `claude`, `agentapi`) are absent from the operator's current host PATH (probe 2026-12-18), so live client verification is environmentally impossible here. Live runs are deferred to a host that carries the target CLIs; a `Live` cell is flipped only by an actual live run (backlog §4 rule), never by static audit. **C6 re-verification (audit-residual wave A14, 2026-12-22):** the `Schema` cells for Claude Code and ZCode had claimed PASS while the PreToolUse deny emitted `rc=2` alongside the structured JSON — the documented contract violation (exit 2 reads the block reason from stderr and ignores stdout JSON; a structured `permissionDecision` requires exit 0). `dispatch.py` now returns rc=0 for every structured decision (the reason rides `permissionDecisionReason`); the Codex/Cursor rows remain as statically audited (their schema discrepancies are the separate H24 finding). **A23 re-probe (2026-12-24, pin `ccebb0f` == `origin/dev`):** the host CLI probe re-confirmed all 7 harness CLIs absent — the Live column stays PENDING (Step 14 rule). The verification surface was live-re-run on a clean-root TEMP attic: `install --harness all` OK (7/7 harnesses via 6 unique config files) · `verify --harness all` PASS rc=0 7/7 ok=True · the full update lifecycle with a byte-level rollback proof · fetch-by-address plugin.json HTTP 200 three-way byte-match · dist-README parity 6/6. Full record: `docs/compatibility-matrix.md` (A23 wave).

## Compatibility Verification Matrix

Backlog §E2 (review-backlog-v1.3.md) — the seven separate verification rows per harness client, with the checked-versions and install-provenance columns. The client-side `Live` column of the matrix above stays PENDING under the rule recorded in its status note; this section records the aspect-level verification state (E2, packet h-05ca5c7706c6).

Cell vocabulary (H4 stamp format): `LIVE <YYYY-MM-DD> @ <short SHA> · plugin <version> · client <version|unverified>` | `PENDING (<blocker>)` | `UNVERIFIED` — never a silent cell. LIVE legs are product-side runs on this host (2026-12-21, OS-temp fixtures): ZERO harness invocations — all 8 harness CLIs are absent from the host PATH (re-probed 2026-12-21), so every client leg stays honestly PENDING (the standing Step-14 reduced-route precedent: cells flip only by actual live runs, never by static audit).

| Aspect | Antigravity | Claude Code | ZCode | Codex | Gemini CLI | GitHub Copilot | Cursor | Проверенные версии | Происхождение установки |
|---|---|---|---|---|---|---|---|---|---|
| обнаружение пакета | PENDING (no marketplace CLI on host) | PENDING (no marketplace CLI on host) | PENDING (no marketplace CLI on host) | PENDING (no marketplace CLI on host) | PENDING (no marketplace CLI on host) | PENDING (no marketplace CLI on host) | PENDING (no marketplace CLI on host) | UNVERIFIED | UNVERIFIED |
| установка | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | plugin 1.0.0 @ 223b520 · wave v1.3 drift disclosed | checkout@223b520 · local · 2026-12-21 |
| регистрация | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | plugin 1.0.0 @ 223b520 · wave v1.3 drift disclosed | checkout@223b520 · local · 2026-12-21 |
| фактическая работа хуков | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | plugin 1.0.0 @ 223b520 · wave v1.3 drift disclosed | checkout@223b520 · local · 2026-12-21 |
| запуск навыка | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | plugin 1.0.0 @ 223b520 · wave v1.3 drift disclosed | checkout@223b520 · local · 2026-12-21 |
| полная задача в клиенте | PENDING (no harness CLI on host) | PENDING (no harness CLI on host) | PENDING (no harness CLI on host — unblock: operator-run live session) | PENDING (no harness CLI on host) | PENDING (no harness CLI on host) | PENDING (no harness CLI on host) | PENDING (no harness CLI on host) | UNVERIFIED | UNVERIFIED |
| локальный режим без плагина | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified | plugin 1.0.0 @ 223b520 · wave v1.3 drift disclosed | checkout@223b520 · local · 2026-12-21 |

Row notes (method + honesty qualifiers):

- «установка»: the product-side installer leg — `hooks/install.py install` per harness into fresh OS-temp workspaces (7/7 rc=0 OK). The client-native marketplace install path belongs to row 1 / the v1.1 tails Step 10 (PENDING — no CLI, no network).
- «регистрация»: `hooks/install.py verify` per harness — the C30 config-shape + identity + liveness verdicts (7/7 ok=True, config=True, identity=True).
- «фактическая работа хуков»: synthetic verification — `hooks/dispatch.py --harness <X> --event session-start` driven by synthetic stdin payloads (7/7 rc=0, valid JSON verdict). Real-client hook firing requires a harness runtime → row 6 + the `client unverified` stamp qualifier.
- «запуск навыка»: file-level pins — the canonical skill-section test (frontmatter + When-to-invoke / Execution-steps / Responsibility-Boundaries) passed rc=0; live census 11/11 SKILL.md. In-client invocation → row 6.
- «полная задача в клиенте»: PENDING for every client — no harness CLI on this host. ZCode: no live verification performed — the live installation's hook configs are never touched for verification and no live attic workspace exists on the development host; unblock = operator-run live session.
- «локальный режим без плагина»: harness-agnostic by construction — verified once via the clean-root chain below, cited for all clients.

Clean-root chain evidence (R7, 2026-12-21, OS-temp, archive @ 223b520, dist set = 76 files): init → HEALTHY_ACTIVE · inspect → HEALTHY_ACTIVE · privacy walk → CLEAN scanned=76 · hooks install → OK · hooks verify → ok=True config=True identity=True.

Stamp SHA = the verification rev: this cycle makes ZERO product runtime edits (docs + tests only), so the runtime under verification is byte-identical to `223b520`. Manifest `1.0.0` ↔ internal wave `v1.3` drift (independent audit L160): DISCLOSED in the versions column, NOT corrected — a separate doc-sync item.

**A23 clean-root chain evidence (2026-12-24, OS-temp sandbox — removed at wave close; evidence logs retained dev-side, colon-form archive @ `ccebb0f` == `origin/dev`, dist set = 75 of 96):** extract 96 files / CR-0 / skills 11/11 / no service roles · init `REFUSED_FOREIGN_WORKSPACE` → `--force-foreign` OK · install 7/7 (6 unique configs; Claude Code + ZCode share the `.claude/settings.json` surface) · verify PASS 7/7 · `update_attic`: check UP_TO_DATE → drift UPDATE_AVAILABLE → apply UPDATED (journal) → restore RESTORED with byte-level rollback proof (the relative-journal-path CWD-resolution friction disclosed) · fetch-by-address HTTP 200 + three-way byte-match · dist-README parity holds — Code-to-README truth maintained. X1 probe note: the pathspec-form archive smudges CRLF even under the load-bearing flag; the colon form is clean (all A23 extractions used the product colon mechanism). Full record: `docs/compatibility-matrix.md`.

### v1.1 tails resolution

- **Step 10** (`.agents/project_knowledge/tasks.md` L42 — genuinely open): live harness distribution verification (root marketplace forward `claude plugin marketplace add .` + Antigravity/Gemini subdirectory installs) maps to matrix row «обнаружение пакета» + the client-native install path of «установка» → **PENDING (no claude/antigravity/gemini CLIs; no network)**. Static evidence recorded: the forwarding shape is structurally valid (E1 fact-3 derivation — the root `.claude-plugin/marketplace.json` carries `source: "./meta-pc-corp"`, a marketplace forwarding root; the product-only archive root is the valid single-plugin shape); `weak_spots.md` L35.
- **Step 6** (tasks.md L38 — upstream, meta-project repo): **closed-by-reference** — the import-shadowing fix is RESOLVED UPSTREAM in framework v1.0.1 (`weak_spots.md` L9: bare-import-first + the `_load_shared` robust loader; the repo copy is pristine v1.0.1, lock-adopted; the plugin-cache hotfix is retired/moot). The tasks.md entry stays historical (untouched).
- **Step 14** ruling (tasks.md L68–70, 2026-12-18 — operator chose the reduced route after the host probe): the standing precedent — honest PENDING cells, never flipped by static audit. E2 inherits the ruling; it does not re-litigate it.
- Unblock condition for the live legs: host carries claude/antigravity/gemini CLIs + operator word.

**v1.4.2 OpenCode adapter (`adapters/opencode/`):** Native `opencode` identity is wired into `hooks/dispatch.py`, `hooks/install.py` (`.opencode/plugins/meta-pc-corp.js` + optional trust-gated global plugin via `install-global --harness opencode`), and `adapters/opencode/{bridge.py,plugin.js}`. Configuration schema, synthetic probes (`verify --harness opencode`), and Node/Python event simulation pass on `v1.4.2`; full in-client interactive task execution remains `PENDING` until an operator runs a live interactive OpenCode session (honest Step-14 evidence rule).

### Strict validation (Antigravity)

Antigravity's marketplace validator resolves plugin identity at the archive root. The whole-tree archive (218 files at the E1 derivation) carries no plugin identity at root — `plugin.json`, `gemini-extension.json` and `.claude-plugin/plugin.json` are all absent there, and the root `.claude-plugin/marketplace.json` (`source: "./meta-pc-corp"`) is a marketplace forwarding root, not a plugin root — so the whole tree is rejected as ONE plugin (E1 fact-3 structural derivation; independent audit C7). The valid single-plugin shape is the product-only archive root (`plugin.json` 1.0.0 + `gemini-extension.json` + both marketplace manifests at `source: "./"`).

Resolution = the forwarding shape: the root marketplace manifests forward to `./meta-pc-corp`, and Antigravity/Gemini/Codex use subdirectory installs (`hooks/install.py install --harness <X> --target <attic>`).

No resources are deleted for any other environment — the wrapper tree stays fully intact. The constraint is explained here; nothing is removed to satisfy it.

Related audit C7 wording: the root `hooks.json` uses the cwd-relative `./hooks/dispatch.py` — a plugin-root variable applies only where the target Antigravity version supports it; otherwise the documented obligation is `hooks/install.py install` (which stores resolved dispatch paths) instead of the static `hooks.json`.
