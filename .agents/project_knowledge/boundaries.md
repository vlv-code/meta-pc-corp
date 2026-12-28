# Responsibility Zones and Change Boundaries

This document defines the agent's level of autonomy when modifying the repository using explicit file path glob patterns.

Repository layout: two-layer tree — meta-project wrapper (repo root, verbatim upstream deployment) + meta-pc-corp product subproject (`meta-pc-corp/`, self-contained). This single workspace governs the whole tree.

Red-Zone Policy: ask
> *Hook enforcement mode for Red/Black Zone edits (`ask` | `force_ask` | `deny`): `ask` prompts for interactive confirmation; `force_ask` always prompts in Antigravity without "Always Allow" caching; `deny` blocks hard. Overrides global plugin `--red-policy` per repository; edit here to customize, while invalid or duplicate directives fail closed to `deny`.*

---

## Green Zone (Autonomous Modification)
Files and directories that the agent can modify autonomously to accomplish the current task:
- Creating new product test files (`meta-pc-corp/tests/test_*.py`) to cover new features within a TDD session.
- `meta-pc-corp/docs/**` — product design specifications, implementation plans, review backlog, technical documentation.
- `README.md`, `README.ru.md` (root and product), `LICENSE` (root and product) — public documentation and licenses.
- `.gitattributes` — VCS and repository metadata hygiene.
- `.agents/handoffs/**` — handoff relay packets (local working state, ignored by VCS; never committed). Note: the product privacy audit walks the product tree (skipping `.git/`, `workspace/`, `.superpowers/`, `__pycache__/`); keep packets free of internal infrastructure facts regardless.
- `.agents/team/*/notes.md` — private workspace notes modified exclusively by the role owner.
- In-code documentation (docstrings, function comments).

---

## Yellow Zone (Modification with Mandatory Verification)
Areas requiring elevated caution and mandatory local test and linter execution prior to delivery:
- `AGENTS.md` — root workspace passport (requires careful verification and opportunistic refresh). The product manual `meta-pc-corp/AGENTS.md` additionally follows product-native policy: prefer explicit operator confirmation for edits.
- `scripts/**` (except `scripts/check_boundaries.py`) — meta-project wrapper runtime, verbatim upstream deployment (framework_version 1.0.0-beta.7). Hand edits are documented deviations only; prefer the journaled `update_meta_project.py` flow.
- `hooks/**`, `skills/**`, `templates/**` — wrapper layer, same verbatim-upstream rule as `scripts/**`.
- `meta-pc-corp/**` — the product tree (primary work area). Mandatory verification before delivery: `python tests/run_parallel.py` (8/8) + product privacy gate CLEAN, both run from `meta-pc-corp/`. **Test emasculation protection invariant:** it is forbidden to weaken `assert`/`expect`, comment out checks, or adjust golden data to match broken code; a test failure indicates a bug in implementation, not a need to rewrite the test. Modifying existing checks is permitted only when user requirements change explicitly.
- `meta-pc-corp/plugin.json`, `meta-pc-corp/hooks.json`, `meta-pc-corp/gemini-extension.json`, `meta-pc-corp/.claude-plugin/**`, `meta-pc-corp/.cursor-plugin/**` — product distribution manifests (external contracts; schema-validated by the product integrity suite).
- `.claude-plugin/**`, `.cursor-plugin/**` (root) — repository marketplace manifests forwarding to `./meta-pc-corp` (distribution contract).
- `.gitignore` (root and `meta-pc-corp/.gitignore`) — VCS hygiene; product-native policy treats `.gitignore` edits as operator-confirmed; follow the append-if-absent pattern.
- `.agents/meta-project.json` — project registry and identity binding definitions (managed through the workspace runtime and report engine).
- `.agents/project_knowledge/**` — meta-knowledge slices (opportunistic refresh; the `*boundaries.md` file itself is Red).
- `.agents/team/**` — active role passports, system prompts, and team materialization (deployed by `manage-meta-project` on 2026-12-18; telemetry rows are role-owned; prompt text verified by `sync_templates.py --check --prompts`).
- `.agents/reports/**` — initialization and team management audit reports.
- `.agents/skills/**` — verbatim-deployed meta-project shell skills (record-observation, sync-architecture, ground-meta-project).

---

## Red Zone (Prohibited Without Direct User Confirmation)
Critical areas of the project. Any modification requires mandatory prior confirmation from the user:
- Architectural integrity and external contract tests: `*integrity*`, `*contract*`, `*schema*`, E2E/snapshot tests of public APIs and integrations (in this repository: `meta-pc-corp/tests/test_integrity.py`).
- `scripts/check_boundaries.py` — core security and boundary gate enforcement script (wrapper layer).
- `*boundaries.md` — responsibility boundaries and security policy definitions (root slice; `meta-pc-corp/templates/policies/boundaries.md`).
- `meta-pc-corp/templates/policies/**` — product governance policy templates for deployed attics (`boundaries.md`, `access.md`); Red per product-native policy.
- `.env*`, `config/secrets/**`, `*.pem`, `*.key` — configurations containing secrets and environment variables.
- `Dockerfile*`, `docker-compose*.yml`, `k8s/**`, `helm/**` — containerization and deployment infrastructure (none present; mandatory security default kept).
- `.github/workflows/**`, `.gitlab-ci.yml`, `Jenkinsfile` — CI/CD pipelines. Present: `sync-dist.yml` (E1/D1 dist-sync — ACTIVATED 2026-12-23 under the operator word «делаем»; runs the battery (A24/F2) AND, since A39 2026-12-28 (sanction: operator menu pick «CI-порт»), the product walk + repo tracked privacy gates fail-closed before the mirror push; documented wrapper deviation, contact pre-authorized by operator adjudication h-def9be0a1ba9 and re-authorized by the A39 sanction; framework lock cannot record it — protected-manual-component class). Mandatory security default kept for the rest.
- `.github/CODEOWNERS` — repository code ownership and pull request approval rules (mandatory default kept).
- `src/auth/**`, `src/security/**`, `src/crypto/**` — authentication, authorization, sessions, tokens (none present; mandatory default kept).
- `src/billing/**`, `src/payments/**` — billing and financial transactions (none present; mandatory default kept).

---

## Default Deny (Black Zone / Unmapped Paths Invariant)
Any directory or file path not explicitly listed in Green, Yellow, or Red zones above is strictly classified as **Red Zone by Default**. Autonomous modifications to unmapped paths are prohibited. Prior to touching unmapped code, the agent MUST consult the user and perform an *Opportunistic Refresh* of `boundaries.md` to map the path to its appropriate zone.
