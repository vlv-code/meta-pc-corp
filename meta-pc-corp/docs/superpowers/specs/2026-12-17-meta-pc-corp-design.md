# Design Specification: `meta-pc-corp` (Corporate Workstation Agent Attic)

- **Date:** 2026-12-17
- **Status:** Approved
- **Repository:** `meta-pc-corp`
- **Reference Upstream:** sibling `meta-project` framework (zero-dependency Python 3.10+ stdlib architecture)
- **Scope:** v1 — Portable, cross-platform (Linux / Windows / macOS), cross-harness framework-installer for deploying and maintaining a single isolated corporate workstation attic ("Чердак") as a standalone workspace.

---

## 1. Problem Statement and Core Metaphor

When an operator works with multiple AI coding/CLI harnesses and local LLMs on a corporate workstation (system administration, inventory queries, script writing, internal troubleshooting), each new session starts cold and repeatedly rediscovers organizational structure, infrastructure quirks, data sources, and one-off scripts.

`meta-pc-corp` adapts the proven engineering spine of `meta-project` from **repository-scoped software projects** to **workstation/activity-scoped corporate operations**, organized around a strict three-part mental model:

| Layer | Role in the Book Metaphor | Location in Target Workspace |
|---|---|---|
| **Instructions** | Instruction manual for working with the book | Root `AGENTS.md` |
| **Pages** | Accumulated corporate knowledge, tools, experience, workflows, raw inbox, policies | Visible root directories (`knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, `workspace/`, `archive/`, `policies/`) |
| **State & TOC** | Live table of contents, registry, health state, fallback tooling, local skills, reports | Hidden `.attic/` directory (`.attic/index.md`, `.attic/attic.json`, `.attic/scripts/`, `.attic/skills/`, `.attic/reports/`, `.attic/runtime/`) |

### Core Design Invariants (North Stars)
1. **Zero Runtime Dependencies:** Every script, hook, validator, and test runs exclusively on Python 3.10+ standard library across Linux, Windows, and macOS.
2. **Standalone Workspace Isolation:** A corporate attic is deployed as its own dedicated workspace directory (like a project/repo). It never injects itself globally into unrelated or personal repositories and coexists cleanly with `meta-project` installations (distinct plugin/skill namespace `meta-pc-corp` / `*-attic`).
3. **Zero Manual Bookkeeping for the Operator:** Agents are explicitly permitted to dump raw notes into `inbox/` and unverified scripts into `tools/drafts/` during active work. A dedicated curation pass (`curate-attic`) organizes, deduplicates, checks privacy, and proposes verified promotions.
4. **Draft vs. Verified Separation:** Executable scripts in `tools/drafts/` or `inbox/` are strictly non-verified drafts until promoted to `tools/scripts/` + `tools/catalog.md`.
5. **No Secrets Ever Stored; Controlled External Export:** Credentials and private keys (`PRIVATE_KEY`, `CREDENTIAL`) are refused everywhere (`corp-attic` and `portable-export` profiles). Internal infrastructure facts (hostnames, RFC1918 IPs, internal DNS, UNC paths) are legitimate inside the corporate attic (`corp-attic`) and strictly redacted/blocked on export or in the framework repository itself (`portable-export`).
6. **Honest Security Boundaries:** Hooks and policies prevent accidental violations and enforce deterministic rules where metadata is available, while explicitly documenting what cannot be enforced from a shell hook (e.g., harnesses that omit model identifiers from hook payloads).
7. **v1 Scope Boundary:** Single corporate contour per deployed workspace; personal attic contour and multi-agent team/handoff orchestration (`team/`, `relay-handoff`, `relaunch-team`) are explicitly out of scope for v1.

---

## 2. Target Workspace Topology and Framework Repository Layout

### 2.1. Deployed Corporate Attic Workspace
```text
<corp-attic-workspace>/
├── AGENTS.md                        # Book manual: North Stars, 5-step working loop, map, fallback CLI
├── .gitignore                       # Ignores workspace/, .attic/runtime/, secrets (.env, *.key, *.pem)
├── policies/                        # RED ZONE — governance & access rules
│   ├── boundaries.md                # Machine-readable Green/Yellow/Red globs + Red-Zone Policy
│   └── access.md                    # Harness/model allowlist, unknown_model_policy, git_remote_policy
├── knowledge/                       # YELLOW ZONE — durable corporate facts & live source recipes
│   ├── organization/                # Org structure + source recipes (TTL)
│   ├── infrastructure/              # Networks, AD/LDAP, services, hosts, internal endpoints
│   ├── environment/                 # Local workstation profiles (<hostname>.md, shells, CLI tools)
│   └── conventions/                 # Naming standards, reporting formats, operational conventions
├── tools/                           # Scripts and reusable utilities
│   ├── catalog.md                   # Index of verified tools (purpose, inputs, outputs, safety)
│   ├── scripts/                     # YELLOW ZONE — verified reusable scripts
│   ├── utilities/                   # YELLOW ZONE — shared helper modules/wrappers
│   └── drafts/                      # GREEN ZONE — unverified draft scripts (status: draft)
├── experience/                      # YELLOW ZONE — structured operational memory
│   ├── solutions.md                 # Verified solutions index/table
│   ├── failures.md                  # Failed approaches & dead ends (anti-repeat log)
│   ├── observations.md              # Undocumented quirks & workarounds
│   └── tasks.md                     # Active tasks & open epistemic diagnostic PROBE rows
├── workflows/                       # YELLOW ZONE — repeatable operational runbooks
├── inbox/                           # GREEN ZONE — raw notes, intermediate dumps, unsorted drafts
├── workspace/                       # GREEN ZONE (gitignored) — ephemeral per-session scratchpad
├── archive/                         # YELLOW ZONE — compacted/retired pages, inbox items, old tools
└── .attic/                          # Book state, live TOC, and framework plumbing
    ├── index.md                     # GREEN ZONE (generated) — compact Table of Contents + STALE/inbox badges
    ├── attic.json                   # YELLOW ZONE — schema_version, profile, registered harnesses
    ├── skills/                      # RED ZONE — workspace-local fallback skills
    ├── scripts/                     # RED ZONE — local stdlib copies for Base Fallback Mode
    ├── reports/                     # YELLOW ZONE — JSON reports (init, curate, tune, update)
    └── runtime/                     # GREEN ZONE (gitignored) — transient runtime cache
```

*Git Usage in Target Workspace:* Optional local-only git repository for diff history and rollback. External remotes and `git push` are forbidden by default via `policies/access.md` (`git_remote_policy: forbid`).

### 2.2. `meta-pc-corp` Framework Repository Layout
```text
meta-pc-corp/
├── AGENTS.md                        # Passport for developing meta-pc-corp itself
├── README.md / README.ru.md         # Documentation & installation guide
├── plugin.json                      # Agent Plugins manifest (name: "meta-pc-corp")
├── hooks.json                       # Antigravity native plugin hook manifest
├── gemini-extension.json            # Gemini CLI extension manifest
├── .claude-plugin/                  # Claude Code & ZCode plugin + marketplace manifests
├── .cursor-plugin/                  # Cursor plugin + marketplace manifests
├── skills/                          # 10 canonical skills (*-attic / attic-scoped namespace)
├── templates/                       # Canonical templates for deployed workspaces & reports
├── scripts/                         # Zero-dependency Python 3.10+ stdlib CLI suite
├── hooks/                           # Thin harness hook adapter (dispatch.py, install.py, hooks.json, README.md)
├── docs/superpowers/specs/          # Design specifications
└── tests/                           # Stdlib unittest suite + run_parallel.py
```

---

## 3. Agent Working Protocol, Artifact Lifecycle, and Dynamic Source Recipes

### 3.1. Five-Step Agent Working Loop (encoded in workspace `AGENTS.md`)

> Alignment note (2026-12-18, v1.1 recall wave): the original v1 design encoded a three-phase protocol (Orient / Work / Capture). The shipped `templates/AGENTS.md` now encodes the extended loop `Orient → Recall → Reuse → Work → Capture` with deterministic `scripts/recall.py` (backlog §1).

1. **Orient:**
   - Read `AGENTS.md` and the live table of contents `.attic/index.md` (single compact read — never scan the entire book blindly).
   - Open only relevant pages in `knowledge/`, `tools/catalog.md`, `workflows/`, and `experience/{solutions,failures,observations}.md`.
   - Check `[STALE]` markers on referenced `source-recipe` pages; refresh from the primary source before relying on stale snapshots.
2. **Recall:**
   - Run `scripts/recall.py --query "<task text>"` to deterministically surface prior art: relevant tools, knowledge pages, known pitfalls, and previous solutions across `tools/`, `knowledge/`, `experience/`, and `workflows/` (stable IDs `SOL-NNN` / `FAIL-NNN` / `OBS-NNN`).
   - Bound the injected context with `--budget <chars>`; use `--json` for machine-readable output.
3. **Reuse:**
   - Prefer recalled verified tools and previous solutions over rewriting from scratch; read `KNOWN PITFALLS` before repeating a failed approach.
   - Verify `[STALE]` status and `last_verified` of recalled source recipes before trusting them.
4. **Work:**
   - Keep disposable session scratch files inside `workspace/`.
   - Place newly written experimental scripts into `tools/drafts/` with a draft metadata header (`status: draft`, `purpose`, `created_at`, `source_task`).
   - Drop raw discoveries, command outputs, and unorganized notes freely into `inbox/` (`YYYY-MM-DD-<slug>.md`).
5. **Capture:**
   - Record non-trivial solutions, dead ends, or environment quirks via `scripts/record_exp.py` (enforces `corp-attic` privacy gate).
   - Refresh `.attic/index.md` via `scripts/build_index.py` whenever pages, drafts, or inbox files are added or changed.

### 3.2. Inbox & Draft Lifecycle (`curate-attic` + `harvest-artifact`)
- **Raw Intake (Green Zone):** `inbox/` and `tools/drafts/` accept free writes without ceremony. Another agent may inspect drafts as references but MUST NOT treat them as verified tools without review.
- **Content Curation (`curate-attic` + `scripts/curate_inbox.py`):**
  1. Scans `inbox/` and `tools/drafts/` and runs `check_privacy.py --profile corp-attic`.
  2. Merges durable textual facts into `knowledge/` and `experience/` using opportunistic non-destructive updates.
  3. Moves one-off disposable notes to `archive/inbox/` (never silent deletion).
  4. Runs static checks on draft scripts (Python `ast` / syntax check, shebang/encoding check, secret scan, metadata header presence) and outputs promotion candidates for `harvest-artifact`.
  5. Checks `[STALE]` source recipes and refreshes read-only recipes (or requests confirmation for state-mutating commands), recording diffs and updating `last_verified`.
  6. Runs `compact_memory.py` checks, proposes deduplication, and rebuilds `.attic/index.md`.
  7. Writes a structured report to `.attic/reports/curate-<timestamp>.json`.
- **Artifact Packaging (`harvest-artifact`):**
  - **Script Promotion:** Parameterizes hardcoded values into CLI flags/env vars, adds `--help` and `--dry-run` (for state-changing scripts), passes `corp-attic` privacy check, moves script from `tools/drafts/` to `tools/scripts/` (or shared logic to `tools/utilities/`), and registers an entry in `tools/catalog.md`. Promoting an executable script from `draft` to `verified` requires operator confirmation.
  - **Workflow Capture:** Converts a validated multi-step operational task into a repeatable runbook under `workflows/` referencing verified tools in `tools/scripts/` and pitfalls in `experience/failures.md`.

### 3.3. Dynamic Source Recipes (Freshness Metadata)
Volatile corporate pages in `knowledge/` use an optional YAML frontmatter block parsed by a minimal stdlib parser (no `PyYAML`):

```yaml
---
kind: source-recipe
source: "Active Directory / GLPI / internal inventory"
refresh_tool: tools/scripts/list_departments.py
read_only: true
ttl_days: 30
last_verified: 2026-12-17
---
```

- `kind`: `static` (default if omitted) or `source-recipe`.
- `read_only`: boolean, defaults to `false` (fail-closed: `curate-attic` requires operator confirmation before executing a refresh command unless `read_only: true` is explicitly declared).
- Freshness calculation: if `kind == "source-recipe"` and `(today - last_verified).days > ttl_days` (or `last_verified` is missing/invalid), `build_index.py` and `inspect_attic.py` mark the page `[STALE]`.

---

## 4. Security Policies, Boundaries, Access Allowlist, and Dual-Profile Privacy Gate

### 4.1. Zone Boundaries (`policies/boundaries.md` — Red Zone)
- **Green Zone** (autonomous writes allowed): `inbox/**`, `workspace/**`, `tools/drafts/**`, `.attic/index.md`, `.attic/runtime/**`.
- **Yellow Zone** (protocol-governed / CLI-managed writes): `knowledge/**`, `experience/**`, `tools/scripts/**`, `tools/utilities/**`, `tools/catalog.md`, `workflows/**`, `archive/**`, `.attic/attic.json`, `.attic/reports/**`.
- **Red Zone** (explicit operator confirmation required): `AGENTS.md`, `policies/**`, `.gitignore`, `.attic/scripts/**`, `.attic/skills/**`.
- **Default Deny (Black Zone):** Any workspace path not explicitly matched in `policies/boundaries.md` is treated as Red Zone.
- **Policy Precedence:** `policies/boundaries.md` directive (`Red-Zone Policy: ask | force_ask | deny`) overrides CLI hook defaults. Storing enforcement policy in Yellow-Zone `.attic/attic.json` is prohibited (ignored if present). Duplicate or invalid policy directives fail closed to `deny`.
- **Manual `tune-attic` Operator Approval Rule (Batch Single-Prompt Apply):**
  - When the operator **manually invokes `tune-attic`** (a direct user request to tune the attic wrapper/policies), the agent stages all proposed Red-Zone edits (`AGENTS.md`, `policies/**`, `.gitignore`) into a structured plan file `.attic/reports/tune-<timestamp>.json` (Yellow Zone — zero prompts).
  - The entire batch is then applied via a **single** CLI call: `python scripts/tune_attic.py apply --plan .attic/reports/tune-<timestamp>.json`, which validates every planned target, snapshots originals for rollback (`tune_attic.py restore`), atomically applies all edits, and records the result in the report.
  - *Honest Boundary at the Hook Layer:* Because per-file `Edit` calls under `Red-Zone Policy: ask` trigger repeated prompts on Claude Code/ZCode/Gemini and degrade to `deny` on Cursor/Codex/Copilot, routing manual `tune-attic` through a single `tune_attic.py apply --plan` command ensures at most **one** confirmation across all 7 harnesses (or `ATTIC_ALLOW_RED_ZONE=1` for operator-run CLI). Background, scheduled, or unprompted `tune-attic` runs never execute `apply` and remain strictly read-only proposals.
- **Read-Only Invariant (ADR #15):** Read-only inspection tools (`read_file`, `Read`, `grep`, `glob`, `list_dir`) are never blocked on Red Zone files.

### 4.2. Access & Egress Policy (`policies/access.md` — Red Zone)
Machine-readable key-value / YAML block inside `policies/access.md`:
- `allowed_harnesses`: list of harness identifiers (`["*"]` before explicit lockdown, or concrete list such as `["claude-code", "codex", "antigravity", "local-cli"]`).
- `allowed_models`: list of glob patterns (e.g., `["local/*", "ollama/*", "vllm/*"]` or `["*"]` until configured).
- `unknown_model_policy`: `warn` (default) or `deny`.
  - *Honest Boundary:* Not all harnesses expose the active model name in hook payloads or environment variables. When harness or model is identified and NOT in the allowlist, `check_access.py` returns `DENY` (exit `1`). When the model cannot be determined from payload/env, `warn` emits an explicit `SessionStart` warning banner instructing the operator to verify a local/approved model is selected; `deny` fails closed.
- `git_remote_policy`: `forbid` (default) or `allowlist` (with `allowed_git_remotes: [...]`).
  - `PreToolUse` Bash guard blocks `git push` and `git remote add`/`set-url` targeting non-allowlisted or external remotes when `git_remote_policy: forbid`.

### 4.3. Dual-Profile Privacy Gate (`scripts/_privacy.py` + `scripts/check_privacy.py`)
Adapted from `meta-project/scripts/_privacy.py` (findings report `File / Line / Category / Action / digest8` and **never** echo raw secret values):

| Category | `corp-attic` Profile (inside workspace) | `portable-export` Profile (`export-sanitized` & framework repo CI) |
|---|---|---|
| `PRIVATE_KEY`, `CREDENTIAL` | **BLOCK (`REFUSE-WRITE`)** | **BLOCK (`REFUSE-WRITE`)** |
| `INTERNAL_IP`, `INTERNAL_DNS`, `HOSTNAME`, `UNC_PATH`, `LOCAL_USER_PATH`, `LOCAL_TEMP_PATH` | **ALLOW** (legitimate corporate attic content) | **BLOCK** (or **REDACT** to deterministic placeholders `<SERVER_01>`, `<UNC_SHARE>`, `<LOCAL_USER_HOME>` in writer/export mode) |
| `DOMAIN_ACCOUNT` | **REVIEW** (advisory, non-blocking) | **BLOCK / REDACT** (`<USER_01>`) |
| `EMAIL`, `SESSION_ID` | **REVIEW** (advisory, non-blocking) | **REVIEW / REDACT** (`<EMAIL_01>`, `<SESSION_01>`) |

- `scripts/export_sanitized.py` supports two modes:
  1. **Artifact export** (single script, workflow, or doc file);
  2. **Context-pack export** (assembling a bounded, sanitized markdown brief from selected pages/keywords for external cloud models or colleagues).
- Every exported output is **re-scanned** by `check_privacy.py --profile portable-export` before being written or emitted; if any `PRIVATE_KEY`/`CREDENTIAL` is present, export fails closed (exit `1`) without writing output; if any residual corporate identifier survives redaction, export fails closed.

---

## 5. Skills Roster, Stdlib CLI Suite, Hooks, and Testing Strategy

### 5.1. Skills Roster (10 Skills, Zero Overlap)
All skills live in `skills/<name>/SKILL.md` with canonical YAML frontmatter, "When to invoke skill", and "Execution steps" sections, using `*-attic` / attic-specific names to avoid collisions with `meta-project`:

| # | Skill | Owns | Must NOT Do |
|---|---|---|---|
| 1 | `init-attic` | Workspace survey (`inspect_attic.py`), non-destructive scaffolding, read-only host environment probe (`knowledge/environment/`) | Overwrite existing pages or hijack a `FOREIGN_WORKSPACE` without confirmation |
| 2 | `scan-attic` | Integrity audit, boundary coverage check, `[STALE]` detection, rebuilding `.attic/index.md` | Mutate policies or re-initialize |
| 3 | `curate-attic` | Book content maintenance: `inbox/` & `tools/drafts/` triage, `[STALE]` recipe refresh, deduplication, compaction, archival | Edit Red-Zone wrapper policies (`AGENTS.md`, `policies/**`) or silently promote executable drafts without review |
| 4 | `tune-attic` | Wrapper & process optimization: friction analysis from reports/observations/failures/tasks; Red-Zone updates to `AGENTS.md` / `policies/**` (manual invocation = operator approval for scoped Red-Zone edits) | Perform routine `inbox/` filing or delete corporate knowledge |
| 5 | `harvest-artifact` | Packaging verified tools (`tools/drafts/` → `tools/scripts/` + `tools/catalog.md`) and capturing recurring procedures (`workflows/`) | Skip privacy scan or promote executable scripts without confirmation |
| 6 | `export-sanitized` | Safe outbound export of scripts/workflows and sanitized `context-pack` briefs via `portable-export` profile | Export raw secrets or bypass post-redaction verification |
| 7 | `ground-attic` | Context recovery after model/harness switch or compaction; separating verified facts from hypotheses | Silently alter policies to hide discrepancies |
| 8 | `record-experience` | Atomic recording of solutions, failures, and observations via `scripts/record_exp.py` | Bypass `corp-attic` privacy gate |
| 9 | `triage-attic` | Evidence-first operational diagnostics (`PROBE` → `record-evidence` → `promote`, Circuit Breaker) in `experience/tasks.md` | Mark hypotheses proven without evidence |
| 10 | `update-attic` | Safe upstream framework updates (`check` / `apply` / `restore`) preserving all user pages | Overwrite `knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, or custom policies |

### 5.2. Stdlib CLI Utilities (`scripts/`)
All CLI tools support `--json`, cross-platform `pathlib` paths, and deterministic exit codes (`0` ok, `1` finding/violation, `2` usage/fail-closed error):

1. `scripts/_common.py` — workspace root detection, atomic file writes, stdlib YAML frontmatter parser, cross-platform glob normalization, and cross-process `attic_lock()` / `@workspace_lock` serialization for mutating entry points (v1.1 locking wave, backlog §3).
2. `scripts/_privacy.py` & `scripts/check_privacy.py` — dual-profile (`corp-attic` / `portable-export`) privacy scanner and deterministic redactor.
3. `scripts/check_boundaries.py` — `policies/boundaries.md` parser, Red-Zone policy resolver, `--audit-tree`, `--path`, `--diff`.
4. `scripts/check_access.py` — `policies/access.md` parser and harness/model/git-remote evaluator.
5. `scripts/inspect_attic.py` — read-only, zero-write inspector classifying any target directory into 6 canonical states:
   - `NONE` — empty/uninitialized directory;
   - `FOREIGN_WORKSPACE` — existing `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, or `.agents/` (e.g., a `meta-project` repo);
   - `HEALTHY_ACTIVE` — intact attic and active registered harness;
   - `HEALTHY_NEW_HARNESS` — intact attic ready to bind an additional harness;
   - `PARTIAL_CORRUPTED` — missing critical components (`policies/boundaries.md`, `policies/access.md`, invalid `attic.json`);
   - `INCOMPATIBLE_SCHEMA` — unsupported `.attic/attic.json` schema version (fail-closed read-only).
   Reports readiness matrix, `[STALE]` recipe list, and `inbox/` + `tools/drafts/` counts.
6. `scripts/init_attic.py` — non-destructive workspace initializer/upgrader (`--target`, `--harness`, `--probe-host`, `--dry-run`).
7. `scripts/build_index.py` — deterministic generator for `.attic/index.md` (knowledge tree with `[STALE]` flags, `tools/catalog.md` summary, `inbox/` & `tools/drafts/` counts, `workflows/`, open `experience/tasks.md` items/probes).
8. `scripts/record_exp.py` — atomic writer for `experience/{solutions,failures,observations}.md` gated by `corp-attic` privacy refusal + index refresh.
9. `scripts/curate_inbox.py` — inventory, privacy check, draft syntax/metadata check, archive/promote CLI, and `.attic/reports/curate-*.json` emitter.
10. `scripts/export_sanitized.py` — single-artifact and multi-source `context-pack` exporter with `portable-export` redaction and mandatory post-redaction verification pass.
11. `scripts/compact_memory.py` — table-size threshold check and non-destructive archival into `archive/` (`--dry-run` / `--apply`).
12. `scripts/triage_incident.py` — epistemic triage ledger tool (`probe`, `record-evidence`, `promote`, `close-probe`, `check-tasks`) wired to `experience/tasks.md`.
13. `scripts/tune_attic.py` — friction analyzer (`analyze`) and atomic batch Red-Zone applier (`apply --plan <report>` / `restore --plan <report>`) for manual `tune-attic` runs with snapshot rollback and privacy verification.
14. `scripts/update_attic.py` — journaled framework updater (`check` / `apply` / `restore`) preserving all workspace pages and custom policies.
15. `scripts/recall.py` — deterministic prior-art recall (`--query`, `--budget`, `--root`, `--json`) across tools, knowledge, experience (stable IDs), and workflows; four fixed output sections (v1.1 recall wave, backlog §1; reuses `build_index.py` markdown helpers).

### 5.3. Thin Harness Hooks Layer (`hooks/`) & Plugin Manifests
- **Design:** Thin adapter (`hooks/dispatch.py`, `hooks/install.py`, `hooks/hooks.json`) importing `scripts/` directly with zero duplicated policy logic, strict single-JSON-object `stdout` purity, and zero writes to the workspace on read/guard events.
- **Silent No-Op Outside Attic:** If `.attic/attic.json` or `policies/boundaries.md` is absent in the workspace, `dispatch.py` immediately exits `0` with an empty/allow payload — zero interference with `meta-project` or normal repositories.
- **Supported Harnesses:** `claude-code`, `zcode`, `antigravity`, `codex`, `gemini`, `cursor`, `copilot` (plus universal fallback via `AGENTS.md` + `.attic/scripts/`).
- **Hook Events:**
  - `SessionStart`: evaluates `check_access.py` (harness/model allowlist), injects compact digest (<= 4000 chars): attic state, `inbox/` & `tools/drafts/` counts, `[STALE]` recipes, open `PROBE` count, and directive to read `.attic/index.md`.
  - `PreToolUse`:
    - Edit/Write tools → `check_boundaries.py` (Read-only tools always allowed; Red/Black zone enforces `policies/boundaries.md` `ask`/`force_ask`/`deny`, degrading cleanly to `deny` on harnesses without interactive `ask`).
    - Shell/Bash tools → blocks `git push` and external `git remote add`/`set-url` (when `git_remote_policy: forbid`), `git commit --no-verify`, and token-printing bypasses.
  - `PostToolUseFailure` / `PostToolUse`: 5-minute sliding-window Circuit Breaker stored in OS temp dir (`tempfile.gettempdir()`).
  - `PreCompact`: checks open unverified `PROBE` items and `experience/*.md` compaction thresholds.
- **Packaging Manifests:** `plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/{plugin,marketplace}.json`, `.cursor-plugin/{plugin,marketplace}.json` — all under package name `meta-pc-corp`.

### 5.4. Testing Strategy (TDD + Adversarial)
Stdlib `unittest` suite executed via `tests/run_parallel.py`:
- **Integrity & Contract Tests (`test_integrity.py`):** validates YAML frontmatter and required sections of all 10 skills, template completeness, JSON schema validity of all plugin manifests, zero skill/plugin name collisions with `meta-project`, and runs `check_privacy.py --profile portable-export --audit-tree` against `meta-pc-corp` itself.
- **Unit & Adversarial Tests per Component:**
  - `_privacy` & `check_privacy`: secret refusal without value echoing; `corp-attic` permits internal IPs/hosts while blocking secrets; `portable-export` blocks/redacts internal infra identifiers.
  - `check_boundaries` & `check_access`: Default Deny on unmapped paths, `../` traversal rejection, conflicting `Red-Zone Policy` fails closed to `deny`, harness/model mismatch fails closed, `unknown_model_policy: warn` vs `deny`, `git push` block under `forbid`.
  - `inspect_attic` & `init_attic`: all 6 canonical states, refusal to overwrite existing pages or `FOREIGN_WORKSPACE`, idempotent re-init, cross-platform host probe.
  - `build_index`, `record_exp`, `curate_inbox`, `tune_attic`, `compact_memory`, `triage_incident`, `update_attic`: `[STALE]` TTL math, secret refusal on `record_exp`, draft syntax validation & promotion, atomic batch apply & rollback in `tune_attic` (including privacy gate refusal on secrets and rollback on partial failure), journaled update & restore without touching user pages.
  - `export_sanitized`: single-file and `context-pack` export with adversarial fixtures verifying zero corporate IPs/hostnames/secrets leak into output.
  - `hooks`: dry-run probes across all 7 harnesses, strict `stdout` JSON purity, silent no-op outside attic and inside a mock `meta-project` repo.
