# meta-pc-corp

**Zero-dependency corporate workstation agent attic ("Чердак")** for AI coding and CLI agents.

`meta-pc-corp` turns a dedicated directory on your workstation into a persistent, privacy-gated operational knowledge book shared across **Claude Code, ZCode, Antigravity, Codex, Gemini CLI, Cursor, and GitHub Copilot** — using only the **Python 3.10+ standard library**.

> For Russian documentation, see [README.ru.md](README.ru.md).

---

## Core Metaphor: The Book

| Layer | Role | Location in Attic Workspace |
|---|---|---|
| **Instructions** | Manual & working protocol | Root `AGENTS.md` |
| **Pages** | Accumulated corporate facts, tools, experience, workflows, raw intake, policies | `knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, `workspace/`, `archive/`, `policies/` |
| **State & TOC** | Live table of contents, registry, fallback scripts/skills, reports | Hidden `.attic/` (`index.md`, `attic.json`, `scripts/`, `skills/`, `reports/`, `runtime/`) |

### Zone Boundaries (`policies/boundaries.md`)
- **Green Zone** (autonomous writes): `inbox/**`, `workspace/**`, `tools/drafts/**`, `.attic/index.md`, `.attic/runtime/**`
- **Yellow Zone** (deliberate content / CLI-managed): `knowledge/**`, `experience/**`, `tools/scripts/**`, `tools/utilities/**`, `tools/catalog.md`, `workflows/**`, `archive/**`, `.attic/attic.json`, `.attic/reports/**`
- **Red Zone** (explicit confirmation): `AGENTS.md`, `policies/**`, `.gitignore`, `.attic/scripts/**`, `.attic/skills/**`
- **Black Zone** (default deny): any path not explicitly mapped

### Triple-Profile Privacy Model
- **`corp-attic` (inside workspace):** Refuses secrets (`PRIVATE_KEY`, `CREDENTIAL`) everywhere; permits legitimate internal infrastructure facts (`INTERNAL_IP`, `INTERNAL_DNS`, `UNC_PATH`, `HOSTNAME`); flags `DOMAIN_ACCOUNT`, `EMAIL`, and `SESSION_ID` for review.
- **`portable-export` (external export & repo CI):** Refuses secrets and redacts/blocks internal IPs, internal DNS, UNC paths, domain accounts, local user paths, emails, and session IDs with a mandatory post-redaction verification pass (`scripts/export_sanitized.py`).
- **`hive-push` (department-knowledge send — OPTIONAL):** the pre-push second filter for pushes to a corporate git / hive attic; **disabled by default** (`push_policy: disabled` in `policies/access.md`). Excluded push scopes (`tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/`) never leave the attic — a visible `REFUSED_PUSH_SCOPE` refusal (paths listed, never content).
- **Detection boundary:** the `DOMAIN_ACCOUNT` detector uses the meta-project 1.0.1 exclusion form (escape sequences after the domain separator are not treated as account parts); the remaining documented miss class — escape-shaped user parts — is adjudicated and recorded in the detector's boundary notes.

### Deterministic Recall & Concurrency Safety (v1.1)
- **`scripts/recall.py`** — deterministic prior-art recall across `tools/`, `knowledge/`, `experience/` (stable IDs `SOL-NNNN` / `FAIL-NNNN` / `OBS-NNNN` — permanent per-book serials issued under lock at creation, carried in a dedicated leading ID column, preserved verbatim through rotation and git exchange; identity comes from the ID column only; unmigrated legacy books are flagged and backfilled via `record_exp.py migrate-ids`), and `workflows/`; four fixed sections (`RELEVANT TOOLS`, `RELEVANT KNOWLEDGE`, `KNOWN PITFALLS`, `PREVIOUS SOLUTIONS`); `--budget <chars>` and `--json`; deployed as `.attic/scripts/recall.py`.
- **`attic_lock()`** — all mutating CLI entry points of the attic suite are serialized under a cross-process lockfile (atomic `O_CREAT | O_EXCL`, PID + stale-TTL) for initialized attics; concurrent agents cannot lose read-modify-write updates. As of v1.1: 13 entry points across 7 mutator scripts; current (v1.3): **19 entry points across 9 lock-engaged scripts** — `task_ledger.py` and `pref_ledger.py` joined in the v1.2 wave (s3/s5); `compact_memory.py` / `build_index.py` hold the two low-level `attic_lock` critical sections.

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

## Multi-Harness Installation

`meta-pc-corp` ships native manifests (`name: "meta-pc-corp"`) with zero skill or hook collisions against `meta-project`:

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

See [hooks/README.md](hooks/README.md) for per-harness schemas, `Red-Zone Policy` precedence, and honest security boundaries.

---

## 11 Canonical Skills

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

## Testing & Verification

```bash
# Verify strict portable-export privacy cleanliness across the repository
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Verify installed hook configs in a deployed attic workspace
python hooks/install.py verify --harness all --target <attic-dir> --json
```

> The unittest suite (12 modules, parallel runner `tests/run_parallel.py`) ships in the development repository and is intentionally excluded from the published package.

## License

[MIT](LICENSE)
