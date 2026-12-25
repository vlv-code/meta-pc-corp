# Compatibility Matrix — meta-pc-corp («Чердак»)

> Canonical record for backlog §E2 (review-backlog-v1.3.md) — wave A23, packet `h-dd9d9e8e4b0e`.
> Provenance pin: `ccebb0f18f7ca7fff45c4fefecea8e603b55183f` (== `origin/dev`) @ 2026-12-24 · plugin manifest **1.3.1** · dist set 75 files (of 96).
> **Honesty rule** (Step 14 ruling, inherited — backlog §E2): a cell flips ONLY by an actual live run, never by static audit; environment-blocked rows stay honestly PENDING with the reason. This document is the dev-side record (`docs/` is dist-excluded); the shipped surface carries the Live table + the aspect section in `hooks/README.md`.

## 1. The seven verification rows (backlog §E2)

| # | Row (backlog §E2 label) | State @ A23 (pin `ccebb0f`, 2026-12-24) | Provenance / evidence |
|---|---|---|---|
| 1 | обнаружение пакета (package discovery) | **PENDING** — no marketplace CLI on host | Host probe 2026-12-24: `claude`/`antigravity`/`gemini`/`codex`/`copilot`/`cursor`/`zcode` CLIs ALL ABSENT from PATH (re-confirms the 2026-12-18 probe). Static evidence only: the root marketplace forwarding shape is structurally valid (`source: "./meta-pc-corp"`; the product-only archive root is the valid single-plugin shape). v1.1 tails Step 10 residual consumed here (§6). |
| 2 | установка (installation) | **VERIFIED — live** (product-side installer leg) | A23 live run on a TEMP clean root: `install.py install --harness all` → status OK; 7/7 harnesses covered via **6 unique config files** — Claude Code + ZCode share the `.claude/settings.json` surface (`shared_surface: True` in the verify identity output; the installed-dict enumerates unique configs, dedup semantics). All 6 live config paths == the README table claims EXACT (files exist on disk). Prior provenance: auditor clean-root installs Antigravity 1.6.0 / Codex 0.179.0 (backlog D1-СТАТУС, §5). The client-native marketplace install path → row 1 (PENDING). |
| 3 | регистрация (registration) | **VERIFIED — live** | A23: `install.py verify --harness all --target <TEMP-attic> --json` → **status PASS, rc=0, 7/7 `ok=True`** (config + identity per harness). Evidence: `zz-a23-evidence-01/e22-verify-harness-all.json` (dev-side, retained). |
| 4 | фактическая работа хуков (actual hook operation) | **VERIFIED — live, synthetic-dispatch level** | The same verify run executes the live dry-run probes (5 probes under the declared `local/attic-verify` identity, honest fail-closed preflight against the deployed `policies/access.md`) — 7/7 PASS. Real-client hook firing requires a harness runtime → row 6 (PENDING); the «client unverified» qualifier stays. |
| 5 | запуск навыка (skill invocation) | **VERIFIED — live, file-level** | Clean-root extraction census: **11/11 SKILL.md** (curate-attic · export-sanitized · ground-attic · harvest-artifact · init-attic · push-to-hive-attic · record-experience · scan-attic · triage-attic · tune-attic · update-attic). Canonical skill-section tests ride the 12-module battery. In-client invocation → row 6. |
| 6 | полная задача в клиенте (full task in client) | **PENDING** — no harness CLI on host | Probe 2026-12-24 (all 7 absent). ZCode unblock = operator-run live session (the live installation's hook configs are never touched for verification). |
| 7 | локальный режим без плагина (local mode without plugin) | **VERIFIED — live** (harness-agnostic) | A23 clean-root lifecycle chain — full evidence in §2. |

## 2. Clean-root lifecycle chain (E1.1 — full evidence)

Source: the pin extracted via the product X1 mechanism — `git -c core.autocrlf=false archive origin/dev:meta-pc-corp` (COLON form; see the X1 note in §6). Sandbox: OS-temp (removed at wave close per the packet discipline; evidence logs + drivers retained dev-side in `zz-a23-evidence-01/`).

| Step | Verdict | Detail |
|---|---|---|
| extract + filelist | PASS | **96** files total · **CR-bearing 0** (X1 LF binding holds) · docs 7 + tests 13 + `scripts/sync_dist_branch.py` 1 → **dist scope 75** · skills census **11/11** · NO `.agents/` service roles · top-level == the product layout |
| `init_attic` | PASS (2 runs) | First run: `REFUSED_FOREIGN_WORKSPACE` (rc=1 — fail-closed on the foreign product-tree markers; honest). Sanctioned re-run `--force-foreign` → **OK rc=0** (`state_before: PARTIAL_CORRUPTED` = the foreign markers; init deploys alongside without overwriting) |
| hooks install | PASS | `install --harness all` → OK; 6 unique config files (row 2); re-run post-init idempotent |
| hooks verify | PASS | `verify --harness all` → **PASS rc=0, 7/7 ok=True** (row 3) — the E2.2 live run |
| update check (clean) | PASS | `update_attic check` → **UP_TO_DATE rc=0** (`source_fingerprint` + `expected_before` revision-binding keys present) |
| drift → check | PASS | sandbox marker appended to `.attic/scripts/build_index.py` → check **UPDATE_AVAILABLE rc=1**, `changed_files` = the drifted file (drift detection honest) |
| apply | PASS | `apply --confirm-write` → **UPDATED rc=0**; target == source byte-exact; journal `.attic/reports/update-20261224T043903Z.json`; the JC-5/A16 gate machinery recorded in the verdict (`write_policy: deny`, `write_override: true`, `write_authorization: flag`) |
| restore (rollback) | PASS | First attempt with the apply-reported RELATIVE journal path → ERROR rc=2 (`journal file not found` — restore resolves `--journal` against CWD, not `--target`; driver-side bug, disclosed; minor product UX friction = observation candidate). Absolute path → **RESTORED rc=0**; target byte-identical to the pre-apply drifted state → **ROLLBACK-PROOF PASS** |
| check post-restore | PASS (honest) | **UPDATE_AVAILABLE rc=1** again — rollback semantics correctly re-expose the drift |

## 3. Fetch-by-address publication leg (E1.2)

- `GET https://raw.githubusercontent.com/vlv-code/meta-pc-corp/main/plugin.json` → **HTTP 200** (sanctioned read-only egress-leg probe)
- **Byte-match THREE-WAY**: fetched == dist-tree plugin.json == dev-blob — `b6a8f1bfc9e9dc77…`, 572 B, version **1.3.1**
- Publication channel state: public `main` carries the CI-synced mirror (`0be1896 sync-dist: mirror origin/dev dist content into main` — single commit atop the A19 release `ad3f680`); D1 ЗАКРЫТО де-факто (A17) + CI activation (A21, run #4). plugin.json continuity holds across the sync.

## 4. dist-README parity (E1.3 — Code-to-README truth)

- Install-first structure: the Quickstart carries the hook install+verify commands; the Installation table covers all 7 harnesses with manifest paths + config targets (A25 2026-12-25: section heading renamed meta-project-style under the landing-restructure directive; the e1 pin re-pinned with explicit per-harness row needles — strength preserved and raised).
- **Config-path claims vs live-install ground truth: 6/6 EXACT** (files exist); the zcode row's shared `.claude/settings.json` claim == live dedup semantics (row 2).
- `README.ru.md` mirrors the same commands (install/verify lines).
- Verdict: **parity holds** — no Code-to-README drift found in the install surface.

## 5. Auditor facts (provenance: backlog D1-СТАТУС — earlier dating, consumed as historical verified rows)

- Antigravity **1.6.0** / Codex **0.179.0**: clean-root installation works (product, 11 skills, 91 files byte-exact at that revision).
- `git archive <rev>:meta-pc-corp` gives exactly the product; a whole-tree archive with a shared folder is rejected by the validator as ONE plugin.
- **Antigravity strict validation** (explained without removing resources for other environments — backlog §E2 rule): the marketplace validator resolves plugin identity at the archive root; the whole tree carries no plugin identity at root → rejected as one plugin. The valid single-plugin shape = the product-only archive root; the resolution = the forwarding shape (root marketplace manifests forward to `./meta-pc-corp`; Antigravity/Gemini/Codex use subdirectory installs).

## 6. v1.1 tails residual consumption + environment notes

- **Step 6** (upstream, meta-project repo): **closed-by-reference** — the import-shadowing fix is RESOLVED UPSTREAM in framework v1.0.1 (repo copy pristine, lock-adopted); the tasks.md entry stays historical (untouched).
- **Step 10** (live harness distribution verification): **PENDING** → consumed in row 1 (no marketplace CLIs — probe 2026-12-24).
- **Host probe 2026-12-24**: ALL 7 harness CLIs absent (`codex` · `gemini` · `claude` · `copilot` · `agentapi` · `cursor` · `zcode`) — the environment-blocked class is unchanged since 2026-12-18; client-side rows stay honestly PENDING.
- **X1 note (probe 2026-12-24, A23)**: the PATHSPEC form `git archive <rev> <path>` smudges LF→CRLF **even with** `-c core.autocrlf=false` on this host (byte-level od evidence in the wave RESULT); the COLON (subtree) form `git archive <rev>:meta-pc-corp` stays clean under the flag. The product's own mechanism (`build_archive`) uses the colon form; every A23 extraction used it. Observation candidate for the knowledge base (dispatcher/closeout domain).

## 7. Provenance summary

| Item | Value |
|---|---|
| Verification pin | `ccebb0f18f7ca7fff45c4fefecea8e603b55183f` (== `origin/dev`) |
| Date | 2026-12-24 |
| Plugin manifest | 1.3.1 (root + .claude-plugin + .cursor-plugin + gemini-extension) |
| Dist set | 75 files (`docs/` + `tests/` + `scripts/sync_dist_branch.py` excluded) |
| Skills census | 11/11 |
| Prior matrix provenance | 2026-12-21 @ `223b520` · plugin 1.0.0 (historical — hooks/README.md aspect section) |
| Harness versions checked | Antigravity 1.6.0 · Codex 0.179.0 (auditor, historical); OpenCode 2.5.1 (CLI binary version verified; JS+Python adapter probes PASS; live interactive session PENDING) |
| Battery | 13/13 modules (incl. `test_install_init_lifecycle` T01–T18) |

## 8. v1.4.2 Addendum (Install/Init Separation, Autonomous Runtime & OpenCode)

- **Plugin vs Attic separation (W1–W2):** `INSTALL.md` + `scripts/check_package.py` + outside-attic guards on 10 skills + transactional `init_attic.py` (external bare-dir lock, nested-attic guard, single write plan, no silent re-init update, honest `INCOMPLETE_INIT` / `INIT_ROLLED_BACK`).
- **Autonomous runtime & manifest (W3/W5/W6):** `.attic/manifest.json` (format v1 + deterministic `build_id`), `.attic/hooks/`, `.attic/adapters/`; unified delivery inventory (`scripts/_delivery.py`) across `init`, `inspect`, `repair`, `update`, `restore`, `sync_dist_branch`; atomic `update_attic` rollback covering `build_index` and post-update manifest check; `migrate_restore` relative manifest path fixed.
- **OpenCode v2.5.1 native adapter (W4):** `adapters/opencode/{bridge.py,plugin.js}` — native `opencode` identity, pure-JS zero-spawn fast exit outside attics, trust-gated execution (`trusted-attics.json`), per-session/per-root isolation, stricter-decision merge, redacted diagnostics. Full interactive client session stays honestly `PENDING`.