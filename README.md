# meta-pc-corp

[English](README.md) | [Русский](README.ru.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)

**Zero-dependency corporate workstation agent attic («Чердак»)** for AI coding and CLI agents — a persistent, privacy-gated operational knowledge book, shared across **Claude Code, ZCode, Antigravity, Codex, Gemini CLI, Cursor, GitHub Copilot, and OpenCode** on the pure **Python 3.10+ standard library**.

> **Choose your action first (two separate steps):**
> - **Install the plugin** (zero changes to your working folder, does NOT create an attic) → follow [INSTALL.md](INSTALL.md).
> - **Create an attic later** in a chosen folder → invoke `init-attic` inside that folder. One installed plugin serves 0, 1, or many independent attics.
> - **Update the plugin** vs **update one attic** (`update-attic`) → two separate operations; updating the plugin never alters existing attics.

**Memory that survives the chat.** The attic turns one dedicated directory on your workstation into the team's persistent book: rules, facts, verified tools, and experience. Any agent — in a new chat, on a new machine, or across a team — picks up where the previous one left off, following the `Orient → Recall → Reuse → Work → Capture` loop.

---

## Table of Contents

- [Installation](#installation)
- [How the Attic Is Organized](#how-the-attic-is-organized)
- [Quickstart](#quickstart)
- [Canonical Skills](#canonical-skills)
- [Safety Model](#Safety-model)
- [Testing and Verification](#testing-and-verification)
- [Documentation](#documentation)
- [License](#license)

---

## Installation

**Step 1 — Install the plugin only** (see [INSTALL.md](INSTALL.md) for per-harness storage rules, verification, and OpenCode):

> Установи плагин https://github.com/vlv-code/meta-pc-corp. Проверь зависимости и доступность init-attic.

The agent stops after installing the package and 12 skills; your current working directory remains untouched.

**Step 2 — Initialize an attic later** (open the desired empty folder in the same or a new chat):

> Запусти init-attic в текущей папке. Согласуй настройки, разверни Чердак и проверь интеграцию с этой средой.

The product ships native manifests (`name: "meta-pc-corp"`) with zero skill or hook collisions against `meta-project`. Hook commands below run **only after** `init-attic` creates the attic, for **one** chosen harness (optional):

| Harness | Packaging / Config | Hook Integration (after `init-attic`) |
|---|---|---|
| **Antigravity** | `plugin.json` + `hooks.json` (`meta-pc-corp-guard`) | `python <attic-dir>/.attic/hooks/install.py install --harness antigravity --target <attic-dir>` (`.attic/hooks.json`) |
| **Claude Code** | `.claude-plugin/plugin.json` + `marketplace.json` + `hooks/hooks.json` | `python <attic-dir>/.attic/hooks/install.py install --harness claude-code --target <attic-dir>` (`.claude/settings.json`) |
| **ZCode** | `.claude-plugin/plugin.json` + `hooks/hooks.json` | `python <attic-dir>/.attic/hooks/install.py install --harness zcode --target <attic-dir>` (`.claude/settings.json`) |
| **Codex** | `skills/` + `hooks/dispatch.py` | `python <attic-dir>/.attic/hooks/install.py install --harness codex --target <attic-dir>` (`.codex/hooks.json`) |
| **Gemini CLI** | `gemini-extension.json` | `python <attic-dir>/.attic/hooks/install.py install --harness gemini --target <attic-dir>` (`.gemini/settings.json`) |
| **Cursor** | `.cursor-plugin/plugin.json` + `marketplace.json` | `python <attic-dir>/.attic/hooks/install.py install --harness cursor --target <attic-dir>` (`.cursor/hooks.json`) |
| **GitHub Copilot** | `hooks/dispatch.py` | `python <attic-dir>/.attic/hooks/install.py install --harness copilot --target <attic-dir>` (`.github/hooks/meta-pc-corp.json`) |
| **OpenCode** | `adapters/opencode/` (`plugin.js` + `bridge.py`) | `python <attic-dir>/.attic/hooks/install.py install --harness opencode --target <attic-dir>` (`.opencode/plugins/meta-pc-corp.js`) |
| **Any CLI / Local LLM (Base Fallback Mode)** | `AGENTS.md` + `.attic/scripts/` + `.attic/skills/` | No hooks required; invoke `.attic/scripts/*.py` directly |

> When the hook commands run: **after** the attic is initialized, for your chosen harness, and optionally (never `--harness all` by default). Installing hooks into the target folder **before** init makes `init_attic` refuse by design (`REFUSED_NONEMPTY_TARGET`) — initialize first. Before init, the package installer lives at `<package-dir>/hooks/install.py`; after init, every attic carries its own autonomous `<attic-dir>/.attic/hooks/install.py`.

See [INSTALL.md](INSTALL.md) and [hooks/README.md](hooks/README.md) for per-harness schemas, `Red-Zone Policy` precedence, and honest security boundaries.

---

## How the Attic Is Organized

```text
<attic-root>/
├── AGENTS.md                 # Book manual — North Stars and the working protocol
├── knowledge/  tools/  experience/  workflows/  inbox/   # Pages: facts, recipes, prior solutions, raw intake
├── policies/                 # access.md · privacy.md · work.md — zones, privacy tiers, Write Policy
├── tasks/  personalization/  # Agent ledger · local identity (gitignored, never pushed)
└── .attic/                   # Hidden state: attic.json, manifest.json, index.md, scripts/, skills/, hooks/, adapters/, reports/, runtime/
```

Three layers, one book: **Instructions** (the manual and the policies), **Pages** (the accumulated corporate knowledge), **State & TOC** (the `.attic/` index and the deployed runtime). Path zones — Green (autonomous writes), Yellow (deliberate content), Red (explicit confirmation), Black (default deny) — and the three privacy profiles (`corp-attic`, `portable-export`, and the OPTIONAL, disabled-by-default `hive-push`) are defined by the deployed policy templates; a summary lives in the [Safety Model](#safety-model).

---

## Quickstart

1. **Verify the installed package (`<package-dir>`) — does not touch any workspace:**
   ```bash
   python "<package-dir>/scripts/check_package.py" --package "<package-dir>" --json
   ```

2. **Initialize a standalone corporate attic in your chosen empty folder (`<attic-dir>`):**
   ```bash
   python "<package-dir>/scripts/init_attic.py" --target "<attic-dir>" --harness <harness> --current-model "<active-model>" --access-profile corp-strict --install-hooks --hooks-mode required --json
   ```
   Supported `--harness` values: `antigravity`, `claude-code`, `zcode`, `codex`, `gemini`, `cursor`, `copilot`, `opencode`, or `generic`. Always pass `--current-model "<active-model>"` (and `--allow-model "<active-model>"` when authorizing a corporate model outside `local/*`) so preflight checks model compatibility before writing files. For required hook enforcement pass **both** `--install-hooks` and `--hooks-mode required` (omit `--install-hooks` and keep `--hooks-mode optional` for hook-free CLI fallback). For OpenCode, verify live client loading after init with `opencode debug agents --standalone --log-level debug --print-logs` (or `hooks/install.py verify --harness opencode --probe-opencode-loader`). Maintenance Mode is chosen at init: `--maintenance-mode manual` (the default — every write waits for per-call consent) or `--maintenance-mode automatic` (the agent processes allowed materials on its own within the delegated task; narrow auto-authorization — see [Safety Model](#safety-model)). Switching later rides tune-attic plans only; existing books are never rewritten at update or re-init.

3. **Open `<attic-dir>` in your AI harness — record and recall across chats:**
   ```bash
   cd "<attic-dir>"
   # capture a verified solution (explicit Write-Policy authorization)
   python .attic/scripts/record_exp.py --root . --kind solution --category "<cat>" --target "<target>" --summary "<problem>" --outcome "<verified fix>" --confirm-write --json
   # in the NEXT chat, same attic — recall by keywords or permanent ID
   python .attic/scripts/recall.py --root . --query "<problem keywords or SOL-0001>"
   ```

4. **Lifecycle operations (re-init, second harness, autonomy, two-tier updates, uninstall):**
   - **Add a second harness:** re-run `init_attic.py --target "<attic-dir>" --harness <second-harness> --confirm-write`; existing pages, policies, and installed runtime version are preserved (no silent update).
   - **Autonomous operation:** once initialized, `<attic-dir>` runs from its own `.attic/scripts/`, `.attic/hooks/`, and `.attic/adapters/` even if the temporary checkout is removed.
   - **Update plugin vs update attic:** update `<package-dir>` via your client (zero changes to existing attics), then run `python "<package-dir>/scripts/update_attic.py"` from the **verified new package** (`check` → save report → `apply --check-report`, reversible via `restore`; also updates an installed managed `.opencode/plugins/meta-pc-corp.js` copy). When upgrading from `v1.3.1`, inspect `policy_notices` afterwards (`opencode` is added to `policies/access.md` separately via `.attic/scripts/manage_policy.py`).
   - **Old hook bindings after a move/upgrade:** `python "<attic-dir>/.attic/hooks/install.py" migrate-hooks --target "<attic-dir>" --dry-run --json` reports the managed records needing a rebind (report-only default — nothing changes). `--apply` (a separate explicit approval) rebinds them to the verified book-local runtime: originals are saved under `.attic/runtime/` (excluded from Git and Hive), foreign hooks, order, settings, interpreter and red_policy are preserved, affected configs are restored on error, and re-migrating an unchanged installation gives zero records. A missing runtime is never rebound — canonical restore is proposed first. The local+global adapter duplication stays the separate `update_attic.py apply --migrate-adapters` consent mechanism.
   - **Disable integration without losing data:** run `python "<attic-dir>/.attic/hooks/install.py" uninstall --harness <harness> --target "<attic-dir>"` (and `uninstall-global --harness opencode` if global OpenCode plugin was installed). Discussing or asking "why" never triggers moves, deletions, or migrations.

---

## Canonical Skills

| Skill | Responsibility |
|---|---|
| `init-attic` | Survey target (`inspect_attic.py`), non-destructive scaffolding (`init_attic.py`), read-only host probe |
| `scan-attic` | Read-only integrity audit, boundary coverage (`--audit-tree`), privacy check, `[STALE]` check, index rebuild |
| `import-attic` | Onboard external notes/kits with 6-way corporate/personal classification, saved import rules, cache/backup/binary exclusion, batch sanitization, unified `apply_changes.py` promotion, revocation, and recall verification |
| `curate-attic` | Triage `inbox/` & `tools/drafts/`, authorized `knowledge/` batch promotion (`apply_changes.py`), fail-closed `read_only: true` recipe refresh, compaction, archive |
| `tune-attic` | Analyze friction (`tune_attic.py analyze`) and apply/restore approved Red-Zone batch plans (`apply --plan --confirm-sha256 <plan_sha256>`) |
| `harvest-artifact` | Harden drafts, verify syntax & privacy, confirm promotion to `tools/scripts/`, capture `workflows/` |
| `export-sanitized` | Export redacted single artifacts or bounded `context-pack` briefs under `portable-export` |
| `ground-attic` | Recover context after compaction or model/harness switch (`AGENTS.md`, `.attic/index.md`, `check-tasks`) |
| `record-experience` | Atomically append solutions, failures, or observations via `record_exp.py` (privacy-gated) |
| `triage-attic` | Epistemic incident triage (`probe` → `record-evidence` → `promote` → `close-probe`) in `experience/tasks.md` |
| `update-attic` | Safely update `.attic/scripts/` & `.attic/skills/` from upstream `meta-pc-corp` with journal rollback |
| `push-to-hive-attic` | Orchestrate OPTIONAL pushes to a corporate git / hive attic under explicit per-push operator instruction, with pre-push gates (tracked sweep, battery, hive-push second filter via CLI, push-gate verdict) and honest reports |

---

## Safety Model

- **Deterministic recall, serialized writes.** Prior-art recall across tools, knowledge, experience, and workflows with permanent per-book IDs (`SOL-NNNN` / `FAIL-NNNN` / `OBS-NNNN`), exact-ID lookup, and conflict surfacing; legacy books are flagged for the `migrate-ids` backfill. Every mutating CLI entry point runs under a cross-process lock.
- **Fail-closed gates & no-bypass discipline.** The deployed Write Policy is checked before any mutation (prefer per-call `--confirm-write`; never export `ATTIC_ALLOW_WRITE=1` globally in client/server environment); policy conflicts deny; sanitized exports carry a mandatory post-redaction verification pass. A policy refusal requires diagnosis and asking the operator (dialog tools remain allowed) — never bypassing via alternative tools, models, MCP, subagents, or manual `sed` edits. Manage `policies/access.md` with `.attic/scripts/manage_policy.py` (`show` / `plan` / `apply` / `rollback`), and inspect installed adapters via `hooks/install.py detect`.
- **Maintenance Mode (manual | automatic).** The deployed `policies/work.md` carries the `Maintenance Mode:` directive — `manual` (the default: one consolidated plan, per-call consent) or `automatic` (the agent processes ALLOWED materials on its own within the delegated task: knowledge/workflow pages through the plan engine, experience additions, reversible archival with confirmed provenance and content integrity — the plan engine stays mandatory, and `--expect-hash` is an integrity check, never an approval). A mixed plan is never auto-applied whole and never trimmed; promotion, access rules, trust, deletions and publishing remain separate operator decisions in BOTH modes. An absent directive means manual; an empty/repeated/contradictory/unknown directive BLOCKS automatic authority (fail-closed — a policy error is never consent); switching rides tune-attic plans only, and existing books are never rewritten at update or re-init.
- **Two-tier privacy.** Secrets never live in the attic; corporate BUSINESS context is legitimate knowledge, PRIVATE-tier personal forms are inadmissible; the OPTIONAL `hive-push` second filter is disabled by default. The canonical model lives in the deployed `policies/` set and [hooks/README.md](hooks/README.md).
- **Honest boundaries.** What shell hooks can and cannot enforce across harnesses is documented explicitly, not assumed: [hooks/README.md](hooks/README.md).

---

## Credentials without chat input

Use a trusted attic and a reviewed read-only consumer. `audit.py` below is an example, not a bundled remote client. The default request opens an OS dialog and runs the tool once. No client-specific secret API is required.

```bash
python -I -B .attic/scripts/credentials.py doctor
python -I -B .attic/scripts/credentials.py request --profile windows-admin --tool audit.py
```

To test the dialog independently, run `python -I -B .attic/scripts/credentials.py test-input`. Type only `attic-test` in the dialog. `INPUT_VERIFIED` confirms the round trip. No value is stored.

- `doctor` reports `dialog_candidates` without prompting. On Linux the choices include Pinentry, Zenity and KDialog. Select an installed helper explicitly with `test-input --dialog pinentry-qt` or `request … --dialog zenity`. Selection happens once. Cancellation or failure stops the request.
- Windows uses [CredUI](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-creduipromptforcredentialsw) on the interactive desktop. Use the Password field and leave the application alias unchanged. Optional [Credential Manager](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credwritew) bindings are generic records for the current user on this computer under `meta-pc-corp:v1:`. The maximum stored value is 2560 UTF-8 bytes.
- `--terminal` and `--dialog` are mutually exclusive. An operator can add `--terminal` to a request in a private interactive terminal with echo disabled, including on macOS and Windows. Stop on cancellation or denial. Never paste the value into chat, files, shell arguments or shared environment variables.
- Linux persistence uses `secret-tool` with Secret Service. On either Linux or Windows, obtain separate operator approval to add `--remember --confirm-write` to the first request. Use `status --profile windows-admin` for local binding metadata only, `run --profile windows-admin` for reuse, and `rotate` or `forget` with the same profile and `--confirm-write` for local replacement or removal. Neither changes the remote account. Forget before moving the attic. Interrupted saves block reuse until explicitly repaired.
- The standalone `tools/scripts/audit.py` needs a matching `audit.meta.json` with `verified` status, `read-only` safety and current `sha256`. Review code and destination before approval. A code change requires a fresh review and re-enrolment. Non-sensitive bindings live beside the user trust registry, scoped to the attic root, creation time, trust registration and profile.
- The tool reads UTF-8 bytes from `sys.stdin.buffer.read()` to EOF. It runs from a temporary directory under `-I -S -B` with the standard library, no arguments, a minimal environment, discarded output and a 90-second limit. Exit codes 0, 10, 11 and 12 mean success, no data, unavailable and denied. Other nonzero exits map to `TOOL_FAILED`. A saved binding survives tool failure if `stored=true`. The consumer sees the clear value and has user privileges. Digest pinning provides no sandbox against malicious consumers, other same-user software or memory dumps.

## Testing and Verification

```bash
# Product privacy gate — from the PRODUCT root: strict portable-export
# cleanliness across the repository
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Package verification — from <package-dir> (read-only, zero workspace writes)
python scripts/check_package.py --package . --json

# Hook verification — from <attic-dir> (autonomous local runtime) or <package-dir>
python .attic/hooks/install.py verify --harness <harness> --target . --json
```

> The unittest suite ships in the development repository and is intentionally excluded from the published package.

---

## Documentation

- [Installation guide (INSTALL.md)](INSTALL.md) — separate plugin installation vs `init-attic`, per-harness setup, two-tier updates
- [Русская версия](README.ru.md) — this guide in Russian
- [Product manual (AGENTS.md)](AGENTS.md) — the framework passport: North Stars, repository map, verification commands
- [Hooks: schemas, precedence, honest boundaries](hooks/README.md) — per-harness Compatibility Truth Matrix with the honest Live column: support & verification status for every client (unverified clients stay PENDING with the reason; a cell flips ONLY by an actual live run, never by static audit)
- [OpenCode adapter](adapters/opencode/README.md)
- Live site: [vlv-code.github.io/meta-pc-corp](https://vlv-code.github.io/meta-pc-corp/)

---

## License

[MIT](LICENSE)