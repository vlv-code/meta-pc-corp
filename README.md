# meta-pc-corp

[English](README.md) | [Русский](README.ru.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)

**Zero-dependency corporate workstation agent attic («Чердак»)** for AI coding and CLI agents — a persistent, privacy-gated operational knowledge book, shared across **Claude Code, ZCode, Antigravity, Codex, Gemini CLI, Cursor, and GitHub Copilot** on the pure **Python 3.10+ standard library**.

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

The product ships native manifests (`name: "meta-pc-corp"`) with zero skill or hook collisions against `meta-project`. Install the plugin for your harness, then wire hooks into your attic workspace (optional, recommended):

| Harness | Packaging / Config | Hook Integration |
|---|---|---|
| **Antigravity** | `plugin.json` + `hooks.json` (`meta-pc-corp-guard`) | `python hooks/install.py install --harness antigravity --target ~/corp-attic` (`.attic/hooks.json`) |
| **Claude Code** | `.claude-plugin/plugin.json` + `marketplace.json` + `hooks/hooks.json` | `python hooks/install.py install --harness claude-code --target ~/corp-attic` (`.claude/settings.json`) |
| **ZCode** | `.claude-plugin/plugin.json` + `hooks/hooks.json` | `python hooks/install.py install --harness zcode --target ~/corp-attic` (`.claude/settings.json`) |
| **Codex** | `skills/` + `hooks/dispatch.py` | `python hooks/install.py install --harness codex --target ~/corp-attic` (`.codex/hooks.json`) |
| **Gemini CLI** | `gemini-extension.json` | `python hooks/install.py install --harness gemini --target ~/corp-attic` (`.gemini/settings.json`) |
| **Cursor** | `.cursor-plugin/plugin.json` + `marketplace.json` | `python hooks/install.py install --harness cursor --target ~/corp-attic` (`.cursor/hooks.json`) |
| **GitHub Copilot** | `hooks/dispatch.py` | `python hooks/install.py install --harness copilot --target ~/corp-attic` (`.github/hooks/meta-pc-corp.json`) |
| **Any CLI / Local LLM (Base Fallback Mode)** | `AGENTS.md` + `.attic/scripts/` + `.attic/skills/` | No hooks required; invoke `.attic/scripts/*.py` directly |

> When the hook commands run: **after** the attic is initialized, for your chosen harness, and optionally. Installing hooks into the target folder **before** init makes `init_attic` refuse by design (`REFUSED_NONEMPTY_TARGET`) — initialize first.

See [hooks/README.md](hooks/README.md) for per-harness schemas, `Red-Zone Policy` precedence, and honest security boundaries.

---

## How the Attic Is Organized

```text
<attic-root>/
├── AGENTS.md                 # Book manual — North Stars and the working protocol
├── knowledge/  tools/  experience/  workflows/  inbox/   # Pages: facts, recipes, prior solutions, raw intake
├── policies/                 # access.md · privacy.md · work.md — zones, privacy tiers, Write Policy
├── tasks/  personalization/  # Agent ledger · local identity (gitignored, never pushed)
└── .attic/                   # Hidden state: index.md TOC, deployed scripts/ + skills/, reports/
```

Three layers, one book: **Instructions** (the manual and the policies), **Pages** (the accumulated corporate knowledge), **State & TOC** (the `.attic/` index and the deployed runtime). Path zones — Green (autonomous writes), Yellow (deliberate content), Red (explicit confirmation), Black (default deny) — and the three privacy profiles (`corp-attic`, `portable-export`, and the OPTIONAL, disabled-by-default `hive-push`) are defined by the deployed policy templates; a summary lives in the [Safety Model](#safety-model).

---

## Quickstart

1. **Initialize a standalone corporate attic workspace:**
   ```bash
   python scripts/init_attic.py --target ~/corp-attic --harness antigravity --probe-host
   ```
   Supported `--harness` values include `antigravity`, `claude-code`, `zcode`, `codex`, `gemini`, `cursor`, `copilot`, or `generic`.

2. **Install harness hooks inside the attic workspace (optional, recommended):**
   ```bash
   python hooks/install.py install --harness all --red-policy ask --target ~/corp-attic
   python hooks/install.py verify --harness all --target ~/corp-attic --json
   ```

3. **Open the workspace in your AI harness:**
   The agent reads `AGENTS.md` and `.attic/index.md` first, recalls prior art with `.attic/scripts/recall.py` (the `Orient → Recall → Reuse → Work → Capture` loop), uses `inbox/` and `tools/drafts/` during work, and records outcomes with `.attic/scripts/record_exp.py`.

4. **The short path an agent walks (plugin install → saved solution → recall in the next chat):**
   ```bash
   # a) step 1 (or the init-attic skill) provisions the workspace and deploys .attic/scripts/
   cd ~/corp-attic
   # b) capture the solved problem IN THIS SESSION (explicit Write-Policy authorization)
   python .attic/scripts/record_exp.py --root . --kind solution --category "<cat>" --target "<target>" --summary "<problem>" --outcome "<verified fix>" --confirm-write --json
   # c) in the NEXT chat, same workspace — recall by keywords or by the issued permanent ID
   python .attic/scripts/recall.py --root . --query "<problem keywords or SOL-0001>"
   ```

---

## Canonical Skills

| Skill | Responsibility |
|---|---|
| `init-attic` | Survey target (`inspect_attic.py`), non-destructive scaffolding (`init_attic.py`), read-only host probe |
| `scan-attic` | Read-only integrity audit, boundary coverage (`--audit-tree`), privacy check, `[STALE]` check, index rebuild |
| `curate-attic` | Triage `inbox/` & `tools/drafts/`, fail-closed `read_only: true` recipe refresh, compaction, archive |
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
- **Fail-closed gates.** The deployed Write Policy is checked before any mutation (`--confirm-write` or the exact-value `ATTIC_ALLOW_WRITE=1` — never implicit); policy conflicts deny; sanitized exports carry a mandatory post-redaction verification pass.
- **Two-tier privacy.** Secrets never live in the attic; corporate BUSINESS context is legitimate knowledge, PRIVATE-tier personal forms are inadmissible; the OPTIONAL `hive-push` second filter is disabled by default. The canonical model lives in the deployed `policies/` set and [hooks/README.md](hooks/README.md).
- **Honest boundaries.** What shell hooks can and cannot enforce across harnesses is documented explicitly, not assumed: [hooks/README.md](hooks/README.md).

---

## Testing and Verification

```bash
# Product privacy gate — from the PRODUCT root: strict portable-export
# cleanliness across the repository
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Hook verification — from the PACKAGE root, --target points at the attic
# (hooks/install.py does not exist inside a deployed attic)
python hooks/install.py verify --harness all --target <attic-dir> --json
```

> The unittest suite (12 modules, parallel runner `tests/run_parallel.py`) ships in the development repository and is intentionally excluded from the published package.

---

## Documentation

- [Русская версия](README.ru.md) — this guide in Russian
- [Product manual (AGENTS.md)](AGENTS.md) — the framework passport: North Stars, repository map, verification commands
- [Hooks: schemas, precedence, honest boundaries](hooks/README.md)
- Live site: [vlv-code.github.io/meta-pc-corp](https://vlv-code.github.io/meta-pc-corp/)

---

## License

[MIT](LICENSE)