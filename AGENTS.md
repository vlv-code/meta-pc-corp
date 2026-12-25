# Project Passport: meta-pc-corp (wrapper repository)

## 1. Concept, Principles, and North Stars
- **Service Purpose:** Repository laid out as a two-layer tree: the **meta-project wrapper** (agent-environment framework, canonical deployment at the repository root) stands at the base and governs the whole tree, while the **meta-pc-corp subject** (zero-dependency corporate workstation agent attic "Чердак" framework — the repository's actual product) is hosted as a self-contained subproject in `meta-pc-corp/`.
- **Technology Stack:** Python 3.10+ (stdlib only) in both layers; Markdown; JSON plugin manifests; Git.
- **Key Invariant:** Zero runtime dependencies across both layers; the product tree (`meta-pc-corp/`) must keep passing its strict privacy gate (`portable-export` audit CLEAN), and the wrapper tree stays an engine-managed upstream deployment (framework_version 1.0.2, lock `.agents/framework-lock.json` — 66/69 manifest components recorded; the three remaining components — `scripts/check_boundaries.py` and two `boundaries.md` resources — are protected manual-domain components the engine cannot record; the former `scripts/_report_models.py` + inline waiver deviation was retired in the v1.0.2 wave and the file adopted into the lock) — hand edits to wrapper files are deviations that must be documented.
- **Principles and Architectural Orientations (North Stars):**
  - Product North Stars (zero dependencies, namespace & workspace isolation, strict repository privacy hygiene, fail-closed gates, honest security boundaries) are defined in the product manual: `meta-pc-corp/AGENTS.md` §1 — consult it before changing the product tree.
  - **Circuit Breaker & Flow Tracing:** repeatedly failing edits targeting one defect, contradictory evidence against the working hypothesis, repeated hypothesis revisions, or new regressions in adjacent code are a semantic signal to STOP editing, audit Error-Path and Fallback-Masking paths, and trace the full data path (origin ➔ transport ➔ persistence ➔ consumer) before the next diff. A normal iterative TDD loop is NOT a violation.
  - **Evidence-First Triage & Probe Discipline:** label unverified causes `HYPOTHESIS`; treat any leading user premise as a testable hypothesis verified by a 1-step discriminator before answering; promote to fixes only with verified `evidence:` via `triage-incident`.
  - **Default Deny Boundaries:** Any directory not explicitly mapped in boundaries is strictly Red Zone.
  - **Default Closed Tooling:** Core framework and agents operate in a zero-dependency closed loop by default. External tools and third-party dependencies are permitted ONLY when explicitly declared (opt-in) in project specification or requested by user. Liability for external tool failures rests on the project/operator.
  - **TDD-First:** Implementation work starts from a failing test: the contract is written RED before implementation code exists, adversarial cases ride the same phase, and GREEN is reached only by making the test pass - no implementation lands without a test that failed first. Docs-only and records work are exempt where no testable contract exists.
  - **Adversarial Testing Invariant:** When applying TDD, write negative/adversarial tests (boundary conditions, malformed input, failure modes) and confirm RED before writing implementation code to transition to GREEN.
  - **Single Workspace, Two Layers:** one meta-project workspace (root `.agents/`) governs the whole tree; the product subproject is NOT separately registered (no duplicate `zc-main` identity). The product manual `meta-pc-corp/AGENTS.md` remains the authoritative document for product work.
  *(Any decisions contradicting these principles are prohibited)*

## 2. Repository Meta-Map
- Wrapper layer (repo root, engine-managed meta-project 1.0.2 — lock `.agents/framework-lock.json`, gitignored): `scripts/` (19 runtime tools), `hooks/` (dispatcher + installer), `skills/` (12 framework skills), `templates/` (15 canonical templates), `.agents/` (registry, knowledge slices, shell skills, reports, framework lock)
- Subject layer (`meta-pc-corp/`, self-contained product repository): `AGENTS.md` (product manual), `scripts/` (attic CLI suite), `hooks/` (attic harness adapter), `skills/` (11 attic skills), `templates/` (deployed-workspace book), `tests/` (12 unittest modules), `docs/` (spec, plan, hardening backlogs v1.1–v1.4, compatibility matrix, `site/` landing source), distribution manifests (`plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/`)
- Entry Points: wrapper — `python scripts/inspect_meta_project.py --harness auto --read-only --json`; product — `cd meta-pc-corp && python tests/run_parallel.py`
- Distribution: root `.claude-plugin/marketplace.json` + `.cursor-plugin/marketplace.json` forward to `./meta-pc-corp` (product plugin identity stays in the subject); Antigravity/Gemini/Codex/Copilot installs point at the `meta-pc-corp/` subdirectory
- Configuration: `.agents/meta-project.json` (workspace registry); product configuration lives in `meta-pc-corp/templates/`
- Tests: product — `meta-pc-corp/tests/`; wrapper layer carries no deployed tests (upstream-verified code)
- Full component map: `.agents/project_knowledge/architecture.md`

## 3. Directive Meta-Knowledge Protocol
Before taking any action, the agent MUST consult the corresponding knowledge slices.
**Opportunistic Knowledge Refresh:** when reading any slice, evaluate data completeness — fill in missing details, fix outdated information, and eliminate blind spots without destructive overwriting:

- **Responsibilities and Boundaries (`.agents/project_knowledge/boundaries.md`):**
  - *When to consult:* before modifying wrapper runtime, product code, templates, or distribution manifests.
  - *What to update:* supplement and refine glob path patterns to match the real repository structure.
- **Weak Spots and Risks (`.agents/project_knowledge/weak_spots.md`):**
  - *When to consult:* before touching the dual-layer layout, the plugin-cache hotfix, privacy-audit scope, or the product contract surface.
  - *What to update:* record newly identified risks, hidden couplings, and remove resolved issues.
- **Architectural Foundations (`.agents/project_knowledge/architecture.md`):**
  - *When to consult:* before adding components, changing layer contracts, or relocating anything across the wrapper/subject boundary.
  - *What to update:* eliminate blind spots in the component map (directly or via `sync-architecture`).
- **Observation Base (`.agents/project_knowledge/observations.md`):**
  - *When to consult:* upon test validation errors, runtime issues, or suspicious environment behavior.
  - *What to update:* immediately and atomically record solved non-trivial bugs using `record-observation`.
- **Active Tasks (`.agents/project_knowledge/tasks.md`):**
  - *When to consult:* at the beginning of any session and upon completing subtasks.
  - *What to update:* track execution progress, register new tasks and delegated steps with author and timestamp `[<actor_id> @ ISO_DATETIME]`.

## 4. Procedural Skills Registry
### Built-in meta-project skills (wrapper layer, `skills/`):
- `init-meta-project` — repository scaffolding and non-destructive initialization.
- `manage-meta-project` — scale-adaptive agent team orchestration and materialization.
- `decommission-meta-project` — non-destructive decommissioning, resizing, and archiving of agent roles.
- `ground-meta-project` — context recovery and drift diagnosis.
- `scan-meta-project` — integrity inspection, boundary coverage audit, knowledge backfilling.
- `tune-meta-project` — git friction diagnostics, role topology tuning, North Star crystallization.
- `update-meta-project` — non-destructive upstream updating with local_repo_data preservation.
- `record-observation` — atomic logging of findings into `observations.md`. *(workspace copy: `.agents/skills/record-observation/`)*
- `sync-architecture` — updating the component map in `architecture.md`. *(workspace copy: `.agents/skills/sync-architecture/`)*
- `ground-meta-project` — context recovery and drift diagnosis. *(workspace copy: `.agents/skills/ground-meta-project/`)*
- `triage-incident` — split-runtime epistemic triage, probe discipline, evidence-gated handoff.
- `relay-handoff` — OPTIONAL (scenario `handoff_relay: enabled`): Handoff Packet delivery into another role's session.
- `relaunch-team` — OPTIONAL (installation binding `orchestrator-hosted`): recreates role chats launched by manage.

### Product skills (`meta-pc-corp/skills/`, attic framework — see product manual):
- `init-attic`, `scan-attic`, `curate-attic`, `tune-attic`, `harvest-artifact`, `export-sanitized`, `ground-attic`, `record-experience`, `triage-attic`, `update-attic`, `push-to-hive-attic` — responsibility boundaries (Owns / Must NOT Do): `.agents/project_knowledge/architecture.md` §4 appendix and `meta-pc-corp/AGENTS.md`.

### Skill Responsibility Boundaries (invariant):
| Skill | Owns | Must NOT do |
|---|---|---|
| init | survey, scenario agreement, scaffold prep | deploy teams |
| manage | roles & bindings configuration | re-agree the scenario |
| update | framework components & migrations | revise team composition or North Stars |
| ground | recover understanding of goal/state/authority | change configuration to silence a discrepancy |
| tune | propose config improvements with evidence | apply them directly (routes via manage/update/decommission) |
| triage | probe & evidence discipline, circuit-breaker | mark hypotheses proven or deploy roles |

### Connected stack skills from environment:
- `python-pro` — Python development and refactoring, adhering to Python 3.10+ standards.
- `clean-code` — clean code principles and minimal sufficient changes.
- `code-reviewer` — verification of code and template quality prior to commit.
- `security-review` — privacy-gate and boundary review for security-sensitive changes.
*(Managing build, linting, testing, and framework specifics is delegated to these skills)*

## 5. Local Verification Tooling & Autonomous Fallback
If global agent skills are unavailable in the host harness, operate in **Base Fallback Mode** using zero-dependency Python 3.10+ stdlib utilities.

**Wrapper layer (canonical paths — run from repository root):**
- **Repository Inspection & Capability Audit:** `python scripts/inspect_meta_project.py --harness auto --read-only --json`
- **Role Identity & Binding Verification:** `python scripts/verify_identity.py --check`
- **Boundary Gate & Responsibility Audit:** `python scripts/check_boundaries.py --boundaries .agents/project_knowledge/boundaries.md --audit-tree`
- **Working Tree Diff Verification:** `python scripts/check_boundaries.py --boundaries .agents/project_knowledge/boundaries.md --diff HEAD --allow-red-zone`
- **Memory Compaction Check:** `python scripts/compact_memory.py --dry-run`
- **Atomic Observation Logging:** `python scripts/record_obs.py --category <cat> --path <path> --issue <text> --solution <text>`
- **Ledger Step Recording:** `python scripts/record_step.py --actor-id <actor_id> (--open|--done|--close <N>) --title <text> [--assignment <N>] [--goal <t> --next <t>] [--summary <t>]`
- **Initialization & Management Report Audit:** `python scripts/manage_reports.py verify --report <path>`
- **Epistemic Incident Triage:** `python scripts/triage_incident.py [probe|record-evidence|promote|close-probe|check-tasks|artifact]`

**Product layer (run from `meta-pc-corp/`):**
- **Full product battery:** `python tests/run_parallel.py` (12 modules)
- **Integrity & packaging contract:** `python -m unittest tests/test_integrity.py -v`
- **Product privacy gate:** `python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json` (must be `CLEAN`, `rc == 0`)
- **Whole-repo privacy sweep:** the genesis commit exists — the operative sweep is tracked mode: from the repo root `python meta-pc-corp/scripts/check_privacy.py --profile portable-export --audit-tree --root . --json` (expect CLEAN; the former `scripts/_report_models.py` inline waiver is RETIRED — the aligned product regex made it inert, and the v1.0.2 wave restored the file byte-identical to upstream and adopted it into the lock at 66/69 — see weak_spots §2). Walk mode (`--path .`) is optional disk-level hygiene: it also scans gitignored engine transients (`.agents/update-journal.json`, `.agents/update-plan.json`) and untracked new components — the former walk-only BLOCK `scripts/_privacy.py` L162/L173 self-reference is RESOLVED (2026-12-18: product DOMAIN_ACCOUNT regex aligned to the wrapper 1.0.1 exclusion form, adjudicated packet `h-cb5023c835c3`; verified 0 DOMAIN_ACCOUNT findings in wrapper `_privacy.py`); remaining walk-only findings: engine-transient `LOCAL_USER_PATH` ×3, `DOMAIN_ACCOUNT` literals in gitignored Step-19 packet bodies, and `SESSION_ID`/`EMAIL` REVIEW items in gitignored report/packet state (never visible to tracked mode) — see weak_spots §2.
- **Deployed attic workspace hooks:** `python hooks/install.py verify --harness all --target <attic-dir> --json`

*Layer invariant: wrapper tooling runs from the repository root (`scripts/...`); product tooling runs from `meta-pc-corp/`. Never invoke one layer's tools from the other layer's directory.*

### Read-Only Exploration Mode
When tasked with code exploration, repository assessment, or architecture review without explicit instruction to implement changes:
- Do NOT generate temporary files, `.lock` files, or intermediate scratchpads.
- Do NOT add telemetry rows to role profiles or tasks to `tasks.md`.
- Use `python scripts/inspect_meta_project.py --harness auto --read-only --json` for safe discovery.

## 6. Base Working Protocol
1. Verify against Section 1: ensure the planned solution does not contradict project principles and invariants.
2. Consult the target slice from Section 3; update the slice immediately upon discovering gaps or inaccuracies.
3. Apply stack skills from Section 4 (or local stdlib tools from Section 5 in Base Fallback Mode) to inspect code and run tests.
4. Changes must be minimally sufficient; refactoring of unrelated areas is prohibited; changes must be minimal in diff width, but maximal in root-cause depth.
5. When encountering hidden environment quirks, record the fact via `record-observation` (or `scripts/record_obs.py`).

**Decision-RTL (Architecturally Significant Changes Only):**
When modifying project goals, North Stars, external dependencies, or component contracts (never for routine bugfixes), record a 5-field Decision-RTL in task/commit context:
- `Goal:` Technical or architectural problem addressed.
- `Affected North Stars:` Project invariants impacted.
- `Rationale:` Why this solution was chosen over alternatives.
- `Risks & Trade-offs:` New compromises or constraints introduced.
- `Verification Result & Impact:` Verified empirical outcome and test evidence.

**Execution Routes** (mode chosen by consequences and uncertainty; checks mandated by the agreed scenario are always preserved):
- **short** — unambiguous local task: action → needed check → result (Read-Only Exploration Mode above is the canonical short route).
- **normal** — several related changes with known contracts.
- **extended** — migrations, ambiguous defects, architecture, protected components.
- **Transient subagents** — a role's private assistants, allowed only when the scenario declares `subagents: enabled`; work moves between roles by the structured Handoff Packet only.
- **Interaction topology (`orchestrator-hosted` installations)** — handoffs between role chats follow the interaction mode of the task, read from the `mode:` line of its Assignment row: `route` (every hop mediated by the intake dispatcher) or `chain` (peers exchange Handoff Packets directly).

## 7. Project Agent Team & Multi-Harness Identity
Project roles and multi-harness bindings are authoritative in `.agents/meta-project.json`.
- **Identity Determination Protocol:** Every agent operating in the repository must resolve its qualified `actor_id` (`<project_id>::<harness_id>::<installation_id>::<role_id>`) from `.agents/meta-project.json` using `scripts/verify_identity.py`.
- **Invariance of Identity:** Reading another role's passport (`profile.md`) or private workspace (`notes.md`) does NOT alter the active actor's identity. If identity cannot be verified, the agent must fail closed and report an unresolved identity.
- **Launched Role Chats (`orchestrator-hosted`):** a role may run in a chat that `manage-meta-project` launched and recorded in the latest manage report's `launch` section; its identity is the `ACTIVATED | <actor_id> | ...` verdict line recorded at launch, never a chat title.
- **Active Team Roster:** *(deployed by `manage-meta-project` on 2026-12-18; installation `zc-main`, orchestrator-hosted, route)*
  - [Intake Dispatcher](.agents/team/agent-intake-dispatcher/profile.md) [zc-main: orchestrator-hosted, route] — Task decomposition, user request intake analysis, prompt preparation, and routing across team roles (invoked by: "plan task", "decompose request", "intake", "route task", "prepare prompt for role")
  - [Lead Developer](.agents/team/agent-dev-lead/profile.md) [zc-main] — Rapid execution of core Python utilities, scripts, and feature implementation in the product attic suite (invoked by: "implement feature", "write script", "develop component", "fix logic")
  - [Quality & Meta-Architecture Guardian](.agents/team/agent-quality-guardian/profile.md) [zc-main] — Ecosystem integrity oversight, canonical passport audit, test battery execution, privacy and boundary audits, knowledge-base consistency, and dead code/broken links auditing (invoked by: "verify meta-project structure", "run tests", "audit passport", "audit knowledge base", "check links", "check dead code", "privacy audit", "boundary audit")
  - [GitHub Steward & Release Captain](.agents/team/agent-github-steward/profile.md) [zc-main] — Git hygiene, conventional commits, release readiness, distribution-manifest parity, and Code-to-README truth parity (invoked by: "git hygiene", "audit ci", "prepare release", "check readme parity", "conventional commit", "distribution manifests")

## 8. Dual-Entry & Canonical Repository Badge
For shared discovery across human operators and external agent harnesses, `README.md` incorporates the canonical block:
```markdown
<!-- META-PROJECT:ENTRY:BEGIN -->
[![Built with Meta-Project](https://img.shields.io/badge/Built%20with-Meta--Project-blueviolet)](https://github.com/vlv-code/meta-project)

Agent instructions: [AGENTS.md](AGENTS.md) | Policy: [.agents/project_knowledge/boundaries.md](.agents/project_knowledge/boundaries.md)
*To inspect, configure, or adapt your environment, run `python scripts/inspect_meta_project.py` or invoke the `init-meta-project` skill.*
<!-- META-PROJECT:ENTRY:END -->
```
