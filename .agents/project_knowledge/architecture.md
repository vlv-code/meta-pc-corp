# Architectural Foundations

**Map update rule:** The map is updated IN THE SAME CHANGE that touches a component — a decision without a map update is an incomplete change. One row per component, no prose.

## 1. Component Map

### 1.1 Wrapper layer (repository root — meta-project, engine-managed deployment 1.0.2 @ `64686e1`)

| Component | Location | Role | Depends on |
| :--- | :--- | :--- | :--- |
| Wrapper runtime | `scripts/` (19 tools) | Inspection, boundaries, access/identity, privacy checkers (`_privacy.py`, `check_privacy.py` — new in 1.0.1), observations, ledger, reports, triage, update engine, handoff channel (release manifest subset) | internal cross-imports only |
| Wrapper hooks | `hooks/` | Cross-harness dispatcher + installer + Antigravity manifest + docs (NOT installed locally; enforcement = installed ZCode plugin + product hooks for attics) | `scripts/` runtime |
| Wrapper skills | `skills/` (12) | Framework procedures: init/manage/decommission/ground/scan/tune/update/record-observation/sync-architecture/triage-incident/relay-handoff/relaunch-team | `scripts/` runtime |
| Wrapper templates | `templates/` (15) | Canonical passport template, project_knowledge/team templates, release manifest, report schemas | — |
| Workspace registry | `.agents/meta-project.json` | schema 1.1.0: scenario, installations (`zc-main`/`zcode`, active), roles (quad, active) | — |
| Framework lock | `.agents/framework-lock.json` (gitignored) | engine pin state: v1.0.2 @ `64686e1`, 66/69 components recorded, `source.repository` sanitized to `<LOCAL_SOURCE>` placeholder; 3 protected manual-domain components unrecorded (weak_spots §1) | `scripts/update_meta_project.py` |
| Meta-knowledge slices | `.agents/project_knowledge/` | `architecture.md`, `boundaries.md`, `observations.md`, `tasks.md`, `weak_spots.md` (+ `archive/`) — govern the WHOLE tree (wrapper + product) | `scripts/` runtime |
| Shell skills | `.agents/skills/` | Workspace skill copies (engine runtime layout): 12 SKILL.md + init/manage resources + relay-handoff references (migrated from root `skills/` by the v1.0.2 engine `migrate` op) + the 3 original shell skills; canonical-placement decision pending — split-brain persists for init/manage/update references (weak_spots §1); A19 T3(c): `sync_templates --write` provenance-aware — lock-fresh mirrors preserved + reverse drift reported (documented wrapper deviation, weak_spots §1) | `scripts/` runtime |
| Audit reports | `.agents/reports/` | init / manage / tune / update JSON reports for installation `zc-main` | `_report_models`, `_report_intake` |
| Marketplace manifests | `.claude-plugin/`, `.cursor-plugin/` (root) | Repository marketplace identity; plugin `source: "./meta-pc-corp"` forwards installs to the product subproject | product subproject |
| Dist-sync workflow (INERT) | `.github/workflows/sync-dist.yml` | E1/D1 dist-branch sync CI — one of TWO documented root deviations (the other: the A19 T3(c) `scripts/sync_templates.py` provenance guard, weak_spots §1; F3-(ii), packet h-def9be0a1ba9): INERT artifact until a remote + the operator word exist (activation condition in the YAML header); sync logic product-side (`meta-pc-corp/scripts/sync_dist_branch.py`); pattern studied from meta-project's sync-dist.yml (READ-ONLY reference, adapted not copied). Framework lock CANNOT record it — protected-manual-component class (adjudication pre-authorized) | product script; wrapper deviation |

### 1.2 Product layer (`meta-pc-corp/` — self-contained subject subproject)

| Component | Location (product-relative) | Role | Depends on |
| :--- | :--- | :--- | :--- |
| Product manual | `meta-pc-corp/AGENTS.md` | Attic framework passport: North Stars, product map, skills roster, verification commands | — |
| Attic skills (11) | `meta-pc-corp/skills/` | Canonical SKILL.md procedures: init / scan / curate / tune / harvest / export / ground / record / triage / update attic + push-to-hive-attic (optional; v1.2 s6) | product `scripts/` |
| Product CLI suite | `meta-pc-corp/scripts/` | Zero-dependency Python 3.10+ tools (`init_attic`, `inspect_attic`, `build_index`, `recall`, `check_boundaries`, `check_access`, `check_privacy`, `record_exp`, `curate_inbox`, `compact_memory`, `triage_incident`, `tune_attic`, `export_sanitized`, `update_attic`, `task_ledger`, `pref_ledger`, `sync_dist_branch` (maintainer-only — dist-sync E1/D1; NOT a deployed attic script; the managed floors tolerate it as an extra) + `_common`, `_privacy`, `_toolcards`, `_workpolicy`); regular package (`__init__.py` — load-bearing for tests); mutating entry points serialize via `_common.attic_lock()`/`@workspace_lock` (initialized attics only; read-only paths never lock); `_toolcards` = single source of truth for tool lifecycle cards (`tools/scripts/<name>.meta.json`; lifecycle `draft→syntax_checked→tested→verified→deprecated`; canonical-bytes sha256, CRLF/LF-stable) — `unverified_modified` invalidation surfaced in build_index/inspect_attic/curate_inbox/recall; `curate_inbox promote` writes the card (privacy-checked before write) | `scripts/_common.py`, `scripts/_privacy.py`, `scripts/_toolcards.py` (product-relative); `recall` reuses `build_index` markdown helpers |
| Product templates | `meta-pc-corp/templates/` | Canonical deployed-workspace book: manual, `policies/` (access/privacy/work), `knowledge/`, `experience/`, `tools/`, `workflows/`, `inbox/`, `tasks/` seeds (s3), `personalization/` seeds (s5), report schemas, `gitignore.tmpl` | — |
| Product hooks | `meta-pc-corp/hooks/` | Thin cross-harness adapter (`dispatch.py`, `install.py`, `hooks.json`, `README.md`); silent no-op outside attic workspaces | product `scripts/` |
| Product tests | `meta-pc-corp/tests/` | 12 stdlib unittest modules + `run_parallel.py` (auto-discovery glob): skill roster (pin: 11 skills, v1.2 s6), manifest schemas, full-tree portable-export privacy audit (product tree), hooks verification (incl. Write-Policy decision class, s2), recall contract, cross-process locking + 6-process stress, cross-agent E2E acceptance scenario (Agent A→B discovery/reuse via recall — backlog §8 / Step 18), task-system ledger + personalization gates/budget/compaction (s3/s5), hive-push posture + push-scope exclusions (s4) | product `scripts/`, `templates/` |
| Product docs | `meta-pc-corp/docs/` | Approved v1 design spec, v1 implementation plan, v1.1 hardening backlog | — |
| Product manifests | `meta-pc-corp/plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/`, `.cursor-plugin/` | Product distribution identity (`name: "meta-pc-corp"`); plugin root for harness installs | — |

## 2. Stack and Invariants
- **Stack:** Python 3.10+ stdlib only in both layers (`pathlib`, `re`, `json`, `ast`, `hashlib`, `unittest`, `argparse`); Markdown; JSON manifests; Git.
- **State + Single Source of Truth:** workspace truth = `.agents/meta-project.json` (registry); product design truth = `meta-pc-corp/docs/superpowers/specs/2026-12-17-meta-pc-corp-design.md` + `meta-pc-corp/tests/test_integrity.py` contracts; wrapper layer truth = engine-managed pinned upstream (framework_version 1.0.2, lock `.agents/framework-lock.json`, release manifest at `templates/release_manifest.json`).
- **Cross-border contracts:** hook stdout = exactly one JSON object (diagnostics to stderr); product privacy profiles `corp-attic` / `portable-export` (findings never echo raw secret values); product CLI exit codes `0` ok / `1` finding / `2` usage-or-fail-closed; product manifests schema-validated by the product integrity suite; root marketplace manifests forward plugin source to `./meta-pc-corp`.
- **Layer invariant (coexistence):** wrapper tooling runs from the repository root (`scripts/...` — namespace packaging, no `__init__.py`); product tooling runs from `meta-pc-corp/` (regular package). The two trees never cross-import. The dispatcher's `_find_repo_root` upward search always resolves to the repository root (the product tree carries no separate `.agents/`), so wrapper hooks govern product files too, through this workspace's `boundaries.md`.
- **Structural shadowing resolution:** the historical import-shadowing defect (regular `scripts/` package beating the framework's namespace portions, see `observations.md`) cannot trigger from this layout (the only regular product package is never on the dispatcher's sys.path; repo_root = repository root), and upstream v1.0.1 additionally fixed the framework side (bare-import-first fallbacks + Wave R robust loader). The plugin-cache hotfix is retired; `hooks/dispatch.py` is pristine v1.0.2 and lock-recorded.

*(Section 3 "End-to-End Data Flows" omitted per its conditional rule: single-layer CLI/framework project.)*

## 4. Appendix — Product Canonical Skills Responsibility Table (product manual §Canonical Skills, relocated 2026-12-17)

| Skill | Owns | Must NOT Do |
|---|---|---|
| `init-attic` | Workspace survey (`inspect_attic.py`), non-destructive scaffolding, host probe | Overwrite existing pages or force-init `FOREIGN_WORKSPACE` without confirmation |
| `scan-attic` | Read-only integrity, boundary coverage, privacy, `[STALE]` audit, index rebuild | Mutate policies or re-initialize |
| `curate-attic` | `inbox/` & `tools/drafts/` triage, `read_only: true` recipe refresh, compaction, archival | Edit Red-Zone policies (`AGENTS.md`, `policies/**`) or silently promote drafts |
| `tune-attic` | Friction analysis (`analyze`), staged Red-Zone plan + single-command `apply` / `restore` under operator-binding controls: `--confirm-sha256` plan binding (raw plan bytes), per-target `base_sha256` TOCTOU preflight (whole-plan atomic refusal), Red-policy gate with logged `ATTIC_ALLOW_RED_ZONE=1` override, `IN_PROGRESS`/`APPLIED`/`ROLLED_BACK` manifest state machine with `restore` recovery. `restore` contract (v1.4 A14–A15): TWO-LAYER Write-Policy directive gate — CLI `--confirm-write` (kept as defense-in-depth) + library `authorize_write` gate BEFORE the plan load (A15 JC-5, the migrate_ids two-layer shape; refusal names both authorization paths; `confirm` kwarg passthrough); forged/external-snapshot containment `REFUSED_PATH` + validate-all-then-write `REFUSED_ENCODING`/`REFUSED_PRIVACY`/`REFUSED_POLICY` (A14 C4-full) | Run `apply` in unprompted/background passes or delete corporate knowledge |
| `harvest-artifact` | Harden drafts, privacy scan, operator-confirmed `promote`, capture `workflows/` | Skip privacy checks or promote executable scripts without confirmation |
| `export-sanitized` | Single-artifact and `context-pack` export under `portable-export` with verification | Export raw secrets or bypass post-redaction verification |
| `ground-attic` | Context recovery from `AGENTS.md`, `.attic/index.md`, `inspect_attic.py`, `check-tasks` | Alter policies to silence discrepancies |
| `record-experience` | Atomic recording to `experience/{solutions,failures,observations}.md` via `record_exp.py` | Bypass `corp-attic` privacy refusal |
| `triage-attic` | Evidence-first `DIAG-NNN` probes, evidence recording, gated `promote`, `close-probe` | Promote `[FIX]` without recorded evidence |
| `update-attic` | Safe journaled updates of `.attic/scripts/` & `.attic/skills/` (`check`/`apply`/`restore`) | Overwrite user pages or custom policies |
| `push-to-hive-attic` | OPTIONAL push orchestration under explicit per-push operator instruction + pre-push gate sequence (tracked sweep, battery, hive-push second filter via CLI surface ONLY, push-gate verdict) + honest JSON reporting (`.attic/reports/` attics / operator-visible summary framework repo); remote configuration ONLY on explicit instruction with operator-supplied URL | Configure/modify remotes without explicit instruction; push without per-push instruction (never imply standing permission); hardcode URLs; bypass gates; push excluded paths (`tasks/`, `personalization/`, drafts, `inbox/`) |

## 5. Coexistence & Deployment Note (restructure 2026-12-17)

- The former `.agents/runtime/` overlay is RETIRED: the wrapper runtime is now canonically deployed at the repository root (`scripts/`, `hooks/`, `skills/`, `templates/`), so wrapper tooling needs no path disambiguation from the root, and the update engine's manifest paths (`scripts/...`) match the on-disk layout.
- The product tree moved wholesale into `meta-pc-corp/` (git renames; `REPO_ROOT = Path(__file__).parents[1]` in every test module keeps it self-contained). The product privacy audit now covers the product tree only; wrapper files are verbatim upstream code.
- Distribution: product plugin root = `meta-pc-corp/`; root marketplace manifests forward to it. Antigravity/Gemini/Codex/Copilot installs point at the subdirectory.
- ZCode-installed meta-project plugin hooks remain active repo-wide; see `observations.md` for the import-shadowing defect, its local hotfix, and why the new layout is structurally immune at root level.
