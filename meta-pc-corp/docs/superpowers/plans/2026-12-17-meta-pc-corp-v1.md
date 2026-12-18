# `meta-pc-corp` v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `meta-pc-corp` v1 — a portable, cross-platform, cross-harness framework-installer that deploys and maintains an isolated corporate workstation agent attic ("Чердак") as a standalone workspace.

**Architecture:** Zero-dependency Python 3.10+ standard-library CLI suite (`scripts/`), canonical workspace templates (`templates/`), 10 attic-scoped procedural skills (`skills/`), thin multi-harness hooks (`hooks/`), plugin manifests for 7 harnesses, and a parallel stdlib `unittest` suite (`tests/`). Target workspaces separate the book manual (`AGENTS.md`), book pages (`knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, `workspace/`, `archive/`, `policies/`), and book state/TOC (`.attic/`).

**Tech Stack:** Python 3.10+ (stdlib only: `pathlib`, `re`, `json`, `ast`, `hashlib`, `shutil`, `subprocess`, `tempfile`, `unittest`, `concurrent.futures`, `datetime`, `fnmatch`), Markdown, JSON plugin manifests, Git.

**Spec:** `docs/superpowers/specs/2026-12-17-meta-pc-corp-design.md`

## Global Constraints

- **Python floor:** Python 3.10+ standard library only; zero external runtime dependencies (no `PyYAML`, no `pytest`, no third-party packages).
- **Cross-platform:** Must work identically on Linux, Windows, and macOS using `pathlib` and normalized POSIX glob matching (`/`).
- **Namespace isolation:** Plugin package name is strictly `meta-pc-corp`; all 10 skills use unique names (`init-attic`, `scan-attic`, `curate-attic`, `tune-attic`, `harvest-artifact`, `export-sanitized`, `ground-attic`, `record-experience`, `triage-attic`, `update-attic`) with zero collisions against `meta-project` skills.
- **No secret echoing:** Privacy findings and refusal messages report `File / Line / Category / Action / digest8` and NEVER print raw matched secret values.
- **Dual privacy profiles:** `corp-attic` blocks `PRIVATE_KEY` and `CREDENTIAL`, allows internal infra (`INTERNAL_IP`, `INTERNAL_DNS`, `HOSTNAME`, `UNC_PATH`, `LOCAL_USER_PATH`, `LOCAL_TEMP_PATH`), and marks `DOMAIN_ACCOUNT`/`EMAIL`/`SESSION_ID` as `REVIEW`; `portable-export` blocks/redacts secrets AND all corporate identifiers/paths.
- **Exit code contract:** `0` = ok/clean, `1` = policy/privacy/validation finding or refusal, `2` = usage error or fail-closed internal/parse error.
- **Hook stdout purity:** Every `hooks/dispatch.py` invocation prints strictly one valid JSON object to `stdout`; all diagnostics go to `stderr`; outside an attic workspace, hooks execute a silent zero-write no-op (`rc=0`).
- **TDD-First & Adversarial:** Every task writes failing unit + adversarial tests first, confirms RED, implements minimal code to pass GREEN, runs the full test check, and commits.
- **Test fixture privacy hygiene:** Because `tests/test_integrity.py` audits the repository itself under `--profile portable-export`, synthetic secret fixtures in `tests/` are assembled via string concatenation (e.g., `"ghp_" + "1234..."`) and synthetic infra fixtures use either string assembly or `# PRIVACY-WAIVE: <CATEGORY>` markers — never weakening any detection rule.

---

## File Structure Overview

- `scripts/__init__.py` — package marker for tests and hook imports.
- `scripts/_common.py` — workspace root detection, atomic writes, stdlib YAML frontmatter parser, POSIX path normalization, JSON output helpers.
- `scripts/_privacy.py` — dual-profile (`corp-attic` / `portable-export`) detector, `Finding`, `PrivacyRefusal`, `classify()`, `redact()`, `sanitize_or_refuse()`.
- `scripts/check_privacy.py` — CLI for `--profile`, `--audit-tree`, `--staged`, `--path`, `--json`.
- `scripts/check_boundaries.py` — parser for `policies/boundaries.md`, `Red-Zone Policy` resolver (fail-closed), zone classifier, CLI (`--audit-tree`, `--path`, `--diff`).
- `scripts/check_access.py` — parser for `policies/access.md`, harness/model allowlist evaluator, `git_remote_policy` shell command guard.
- `scripts/build_index.py` — deterministic generator for `.attic/index.md` with `[STALE]` TTL detection and inbox/draft/task counts.
- `scripts/inspect_attic.py` — zero-write read-only workspace classifier (6 canonical states) + readiness matrix.
- `scripts/init_attic.py` — non-destructive workspace initializer/upgrader + read-only host environment probe.
- `scripts/record_exp.py` — atomic writer for `experience/{solutions,failures,observations}.md` gated by `corp-attic` privacy refusal.
- `scripts/compact_memory.py` — table-size checker and archival rotator for `experience/*.md` → `archive/experience/`.
- `scripts/triage_incident.py` — epistemic triage CLI (`probe`, `record-evidence`, `promote`, `close-probe`, `check-tasks`) for `experience/tasks.md`.
- `scripts/curate_inbox.py` — `inbox/` + `tools/drafts/` scanner, privacy/syntax checker, archive/promote actions, JSON curate report emitter.
- `scripts/tune_attic.py` — friction analyzer (`analyze`) + atomic batch Red-Zone applier (`apply --plan` / `restore --plan`) with rollback snapshots.
- `scripts/export_sanitized.py` — artifact & `context-pack` exporter using `portable-export` redaction + mandatory post-redaction verification pass.
- `scripts/update_attic.py` — journaled framework updater (`check` / `apply` / `restore`) preserving all user pages and custom policies.
- `templates/` — canonical workspace templates (`AGENTS.md`, `gitignore.tmpl`, `policies/`, `knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, `reports/`).
- `hooks/` — `dispatch.py`, `install.py`, `hooks.json`, `README.md`.
- `skills/` — 10 canonical `SKILL.md` files.
- Root packaging & docs — `plugin.json`, `hooks.json`, `gemini-extension.json`, `.claude-plugin/{plugin,marketplace}.json`, `.cursor-plugin/{plugin,marketplace}.json`, `AGENTS.md`, `README.md`, `README.ru.md`, `.gitignore`, `LICENSE`.
- `tests/` — `run_parallel.py` + 8 focused test modules.

---

### Task 1: Foundation (`scripts/_common.py`, `scripts/_privacy.py`, `scripts/check_privacy.py`) & Test Runner

**Files:**
- Create: `scripts/__init__.py`
- Create: `scripts/_common.py`
- Create: `scripts/_privacy.py`
- Create: `scripts/check_privacy.py`
- Create: `tests/run_parallel.py`
- Test: `tests/test_common_and_privacy.py`

**Interfaces:**
- Consumes: Python 3.10+ stdlib only.
- Produces:
  - `scripts._common`: `ATTIC_DIR = ".attic"`, `SCHEMA_VERSION = 1`, `normalize_relpath(path: str | Path, root: Path) -> str`, `find_attic_root(start: Path | None = None) -> Path | None`, `atomic_write_text(path: Path, text: str) -> None`, `parse_frontmatter(text: str) -> tuple[dict[str, object], str]`, `today_iso() -> str`, `utc_now_iso() -> str`
  - `scripts._privacy`: `PROFILES = ("corp-attic", "portable-export")`, `SECRET_CATEGORIES = frozenset({"PRIVATE_KEY", "CREDENTIAL"})`, `Finding(category: str, severity: str, line: int, column: int, digest8: str, action: str)`, `PrivacyRefusal(ValueError)` with `.findings: list[Finding]`, `classify(text: str, *, profile: str = "corp-attic") -> list[Finding]`, `redact(text: str, *, profile: str = "portable-export") -> tuple[str, list[Finding]]`, `sanitize_or_refuse(text: str, *, profile: str = "corp-attic") -> tuple[str, list[Finding]]`
  - `scripts.check_privacy`: CLI `main(argv: list[str] | None = None) -> int` supporting `--profile {corp-attic,portable-export}`, `--path <path>`, `--audit-tree`, `--staged`, `--root <dir>`, `--json`.

- [ ] **Step 1: Write failing unit and adversarial tests in `tests/test_common_and_privacy.py`**

```python
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestCommonHelpers(unittest.TestCase):
    def test_parse_frontmatter_extracts_scalars_and_lists(self):
        from scripts._common import parse_frontmatter

        raw = (
            "---\n"
            "kind: source-recipe\n"
            "read_only: true\n"
            "ttl_days: 30\n"
            "last_verified: 2026-12-17\n"
            "tags: [ad, inventory]\n"
            "---\n"
            "# Title\nBody\n"
        )
        meta, body = parse_frontmatter(raw)
        self.assertEqual(meta["kind"], "source-recipe")
        self.assertIs(meta["read_only"], True)
        self.assertEqual(meta["ttl_days"], 30)
        self.assertEqual(meta["last_verified"], "2026-12-17")
        self.assertEqual(meta["tags"], ["ad", "inventory"])
        self.assertTrue(body.startswith("# Title"))

    def test_normalize_relpath_rejects_traversal_outside_root(self):
        from scripts._common import normalize_relpath

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(normalize_relpath("inbox\\note.md", root), "inbox/note.md")
            with self.assertRaises(ValueError):
                normalize_relpath("../outside.txt", root)


class TestDualProfilePrivacy(unittest.TestCase):
    def test_corp_attic_allows_internal_infra_but_refuses_secrets_without_echo(self):
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        corp_text = "DC host " + "dc01." + "corp." + "local at " + "10." + "20.30.40 share \\\\filesrv01\\it\\scripts"
        findings = classify(corp_text, profile="corp-attic")
        blocking = [f for f in findings if f.severity == "BLOCK"]
        self.assertEqual(blocking, [])

        secret = "ghp_" + "1234567890abcdef1234567890abcdef1234"
        with self.assertRaises(PrivacyRefusal) as ctx:
            sanitize_or_refuse(f"api_token = '{secret}'\n", profile="corp-attic")
        self.assertNotIn(secret, str(ctx.exception))
        self.assertTrue(any(f.category == "CREDENTIAL" for f in ctx.exception.findings))

    def test_portable_export_blocks_and_redacts_internal_infra_deterministically(self):
        from scripts._privacy import classify, redact

        corp_ip = "10." + "20.30.40"
        corp_dns = "dc01." + "corp." + "local"
        corp_user = "CORP\\" + "jdoe"
        win_home = "C:\\" + "Users\\jdoe\\work"
        corp_text = (
            f"Connect to {corp_ip} ({corp_dns}) and repeat {corp_ip} "
            f"using {corp_user} from {win_home}"
        )
        findings = classify(corp_text, profile="portable-export")
        cats = {f.category for f in findings if f.severity == "BLOCK"}
        self.assertIn("INTERNAL_IP", cats)
        self.assertIn("INTERNAL_DNS", cats)
        self.assertIn("DOMAIN_ACCOUNT", cats)
        self.assertIn("LOCAL_USER_PATH", cats)

        redacted, _ = redact(corp_text, profile="portable-export")
        self.assertNotIn(corp_ip, redacted)
        self.assertNotIn(corp_dns, redacted)
        self.assertNotIn(corp_user, redacted)
        self.assertNotIn("jdoe", redacted)
        self.assertEqual(redacted.count("<SERVER_01>"), 2)

    def test_check_privacy_cli_json_blocks_secret_and_never_echoes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "leak.md"
            sample_key = "\n".join([
                "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
                "AAAAFAKEKEYDATA12345",
                "-----END OPENSSH " + "PRIVATE KEY-----",
                "",
            ])
            p.write_text(sample_key, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"),
                 "--profile", "corp-attic", "--path", str(p), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("AAAAFAKEKEYDATA12345", proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "BLOCK")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails (RED)**

Run: `python -m unittest tests/test_common_and_privacy.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts'`.

- [ ] **Step 3: Implement `scripts/__init__.py`, `scripts/_common.py`, `scripts/_privacy.py`, `scripts/check_privacy.py`, and `tests/run_parallel.py`**

Key implementation details:
- `scripts/_common.py`:
  - `normalize_relpath`: resolves relative to `root`, rejects `..` escaping `root` (raises `ValueError`), normalizes backslashes to `/`.
  - `parse_frontmatter`: parses leading `---\n...\n---\n` block supporting `key: value`, booleans (`true`/`false`), ints, inline lists (`[a, b]`), and multiline `- item` lists. Returns `(meta_dict, body_str)`.
  - `atomic_write_text`: creates parent dirs, writes to a sibling temp file with UTF-8 + `\n` newlines, and replaces via `os.replace()`.
- `scripts/_privacy.py`:
  - Patterns adapted from `meta-project/scripts/_privacy.py`:
    - `PRIVATE_KEY`: PEM/OpenSSH private key headers.
    - `CREDENTIAL`: high-confidence tokens (`ghp_`, `github_pat_`, `glpat-`, `sk-`, `AKIA...`, `xox[baprs]-`, bearer/basic auth headers, `password`/`secret`/`token`/`api_key` assignments whose value is quoted or has digits/symbols).
    - `UNC_PATH`, `LOCAL_USER_PATH` (Windows/POSIX/macOS user home directory paths), `LOCAL_TEMP_PATH`, `INTERNAL_IP` (RFC1918 `10/8`, `172.16/12`, `192.168/16`, excluding RFC5737 docs & `127.0.0.1`), `INTERNAL_DNS` (`.local`, `.corp`, `.lan`, `.internal`, `.intranet`, `.ad`), `DOMAIN_ACCOUNT` (NetBIOS `DOMAIN/<user>` account form), `HOSTNAME` (repeated UNC server names), `EMAIL` (excluding `example.com/org/net`), `SESSION_ID`.
  - `PRIVACY-WAIVE: <CATEGORY>` inline waiver support (own category only; NEVER waives `PRIVATE_KEY` or `CREDENTIAL`).
  - `PROFILE_SEVERITY`:
    - `corp-attic`: `PRIVATE_KEY`/`CREDENTIAL` → `BLOCK`; `DOMAIN_ACCOUNT`/`EMAIL`/`SESSION_ID` → `REVIEW`; infra categories → skipped/allowed.
    - `portable-export`: `PRIVATE_KEY`/`CREDENTIAL` → `BLOCK` (`REFUSE-WRITE`); infra + `DOMAIN_ACCOUNT` + local paths → `BLOCK` (`REDACT-TO-PLACEHOLDER`); `EMAIL`/`SESSION_ID` → `REVIEW` (`REDACT-TO-PLACEHOLDER` during `redact()`).
  - `redact()`: refuses with `PrivacyRefusal` if any secret is present? No: `redact()` replaces non-secret identifiers with deterministic numbered placeholders (`<SERVER_01>`, `<USER_01>`, `<EMAIL_01>`, `<SESSION_01>`, `<UNC_SHARE>`, `<LOCAL_USER_HOME>`, `<LOCAL_TEMP>`) and replaces secrets only if called directly? Wait — keep it fail-closed: `sanitize_or_refuse()` ALWAYS raises `PrivacyRefusal` on `SECRET_CATEGORIES` without echoing raw values, and in `portable-export` profile redacts all other categories! `redact()` refuses secrets or delegates cleanly so nothing ever leaks.
- `scripts/check_privacy.py`: supports `--profile`, `--path` (file or directory), `--audit-tree` (git tracked files if git repo, else walk workspace skipping `.git/` and `workspace/`), `--staged` (`git show :<path>`), `--json`. Binary files skipped with `INFO`.
- `tests/run_parallel.py`: discovers `tests/test_*.py`, runs each test module in parallel via `ThreadPoolExecutor` / `ProcessPoolExecutor` subprocesses, prints summary and exits `0` iff all pass.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_common_and_privacy.py -v`
Expected: PASS (all tests green).

- [ ] **Step 5: Commit**

```bash
git add scripts/__init__.py scripts/_common.py scripts/_privacy.py scripts/check_privacy.py tests/run_parallel.py tests/test_common_and_privacy.py
git commit -m "feat(core): add stdlib common helpers and dual-profile privacy engine"
```

---

### Task 2: Policy Engines (`scripts/check_boundaries.py`, `scripts/check_access.py`)

**Files:**
- Create: `scripts/check_boundaries.py`
- Create: `scripts/check_access.py`
- Test: `tests/test_boundaries_and_access.py`

**Interfaces:**
- Consumes: `scripts._common` (`normalize_relpath`, `parse_frontmatter`, `find_attic_root`).
- Produces:
  - `scripts.check_boundaries`: `parse_boundaries(path: Path) -> BoundarySpec` (fields: `green: list[str]`, `yellow: list[str]`, `red: list[str]`, `red_policy: str | None`, `policy_error: str | None`), `classify_path(relpath: str, spec: BoundarySpec) -> str` (`"green" | "yellow" | "red" | "black"`), `resolve_red_policy(spec: BoundarySpec, cli_policy: str = "ask") -> str` (`"ask" | "force_ask" | "deny"` — fails closed to `"deny"` on conflict/invalid), CLI `main(argv) -> int` supporting `--boundaries`, `--root`, `--path`, `--audit-tree`, `--diff`, `--allow-red-zone`, `--json`.
  - `scripts.check_access`: `parse_access_policy(path: Path) -> AccessPolicy` (fields: `allowed_harnesses: list[str]`, `allowed_models: list[str]`, `unknown_model_policy: str`, `git_remote_policy: str`, `allowed_git_remotes: list[str]`, `parse_error: str | None`), `evaluate_session_access(policy: AccessPolicy, *, harness: str | None, model: str | None) -> dict[str, object]` (`decision: "allow" | "warn" | "deny"`, `reason: str`), `check_shell_command(policy: AccessPolicy, command: str) -> dict[str, object]` (`decision: "allow" | "deny"`, `reason: str`), CLI `main(argv) -> int`.

- [ ] **Step 1: Write failing unit and adversarial tests in `tests/test_boundaries_and_access.py`**

```python
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


SAMPLE_BOUNDARIES = """# Boundaries
Red-Zone Policy: ask

## Green Zone
- `inbox/**`
- `workspace/**`
- `tools/drafts/**`
- `.attic/index.md`

## Yellow Zone
- `knowledge/**`
- `experience/**`
- `tools/scripts/**`

## Red Zone
- `AGENTS.md`
- `policies/**`
"""

SAMPLE_ACCESS = """---
allowed_harnesses: [claude-code, antigravity, codex]
allowed_models: [local/*, ollama/*]
unknown_model_policy: warn
git_remote_policy: forbid
allowed_git_remotes: []
---
# Access Policy
"""


class TestBoundaries(unittest.TestCase):
    def test_zone_classification_and_default_deny(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(SAMPLE_BOUNDARIES, encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertEqual(classify_path("inbox/2026-12-17-note.md", spec), "green")
            self.assertEqual(classify_path("knowledge/org/units.md", spec), "yellow")
            self.assertEqual(classify_path("policies/access.md", spec), "red")
            self.assertEqual(classify_path("unmapped/secret.txt", spec), "black")

    def test_conflicting_red_policy_fails_closed_to_deny(self):
        from scripts.check_boundaries import parse_boundaries, resolve_red_policy

        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(
                "Red-Zone Policy: ask\nRed-Zone Policy: force_ask\n## Green Zone\n- `inbox/**`\n",
                encoding="utf-8",
            )
            spec = parse_boundaries(bf)
            self.assertEqual(resolve_red_policy(spec, cli_policy="ask"), "deny")


class TestAccessPolicy(unittest.TestCase):
    def test_allowlist_and_unknown_model_policy(self):
        from scripts.check_access import evaluate_session_access, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            ok = evaluate_session_access(pol, harness="codex", model="local/qwen2.5")
            self.assertEqual(ok["decision"], "allow")

            bad_model = evaluate_session_access(pol, harness="codex", model="openai/gpt-5")
            self.assertEqual(bad_model["decision"], "deny")

            bad_harness = evaluate_session_access(pol, harness="cursor", model="local/qwen2.5")
            self.assertEqual(bad_harness["decision"], "deny")

            unknown_model = evaluate_session_access(pol, harness="codex", model=None)
            self.assertEqual(unknown_model["decision"], "warn")

    def test_git_remote_forbid_blocks_push_and_external_remote_add(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            self.assertEqual(check_shell_command(pol, "git push origin main")["decision"], "deny")
            self.assertEqual(
                check_shell_command(pol, "git remote add origin https://github.com/org/repo.git")["decision"],
                "deny",
            )
            self.assertEqual(check_shell_command(pol, "git commit -m 'local' --no-verify")["decision"], "deny")
            self.assertEqual(check_shell_command(pol, "git status -sb")["decision"], "allow")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_boundaries_and_access.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scripts/check_boundaries.py` and `scripts/check_access.py`**

Key implementation details:
- `check_boundaries.py`: ignores fenced code blocks when scanning `Red-Zone Policy: <val>` or `<!-- red-zone-policy: <val> -->`; supports recursive `**` glob matching on normalized POSIX paths (correctly matching both `dir/file` and `dir/sub/file`); precedence `Red > Yellow > Green`, unmapped → `black` (treated as Red-Zone protected); CLI supports `--diff` (optional git diff) and `--allow-red-zone` / `ATTIC_ALLOW_RED_ZONE=1`.
- `check_access.py`: parses YAML frontmatter in `policies/access.md`; fails closed (`decision: "deny"`) if file missing/malformed or `unknown_model_policy` invalid; shell guard blocks `git push`, `git remote add`/`set-url` (unless remote matches `allowed_git_remotes` when `git_remote_policy: allowlist`), `git commit --no-verify`/`-n`, and env token dump commands (`ANTIGRAVITY_CSRF_TOKEN`).

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_boundaries_and_access.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/check_boundaries.py scripts/check_access.py tests/test_boundaries_and_access.py
git commit -m "feat(policy): add boundaries and access allowlist engines"
```

---

### Task 3: Canonical Templates (`templates/`) & Live Book Indexer (`scripts/build_index.py`)

**Files:**
- Create: `templates/AGENTS.md`
- Create: `templates/gitignore.tmpl`
- Create: `templates/policies/boundaries.md`
- Create: `templates/policies/access.md`
- Create: `templates/knowledge/organization/README.md`
- Create: `templates/knowledge/infrastructure/README.md`
- Create: `templates/knowledge/environment/README.md`
- Create: `templates/knowledge/conventions/README.md`
- Create: `templates/tools/catalog.md`
- Create: `templates/experience/solutions.md`
- Create: `templates/experience/failures.md`
- Create: `templates/experience/observations.md`
- Create: `templates/experience/tasks.md`
- Create: `templates/workflows/README.md`
- Create: `templates/inbox/README.md`
- Create: `templates/reports/init_report.json`
- Create: `templates/reports/curate_report.json`
- Create: `templates/reports/tune_report.json`
- Create: `templates/reports/update_report.json`
- Create: `scripts/build_index.py`
- Test: `tests/test_build_index.py`

**Interfaces:**
- Consumes: `scripts._common` (`parse_frontmatter`, `atomic_write_text`, `today_iso`).
- Produces:
  - `scripts.build_index`: `collect_book_state(root: Path, *, today: date | None = None) -> dict[str, object]` (keys: `knowledge`, `stale_recipes`, `verified_tools`, `draft_scripts`, `inbox_items`, `workflows`, `open_tasks`, `open_probes`), `render_index_markdown(state: dict[str, object]) -> str`, `build_index(root: Path, *, write: bool = True, today: date | None = None) -> dict[str, object]`, CLI `main(argv) -> int`.

- [ ] **Step 1: Write failing tests in `tests/test_build_index.py`**

```python
import datetime
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestBuildIndex(unittest.TestCase):
    def test_detects_stale_source_recipes_and_counts_inbox_and_drafts(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "knowledge" / "organization").mkdir(parents=True)
            (root / "knowledge" / "organization" / "departments.md").write_text(
                "---\n"
                "kind: source-recipe\n"
                "source: AD\n"
                "refresh_tool: tools/scripts/list_depts.py\n"
                "read_only: true\n"
                "ttl_days: 14\n"
                "last_verified: 2026-11-01\n"
                "---\n"
                "# Departments\n",
                encoding="utf-8",
            )
            (root / "knowledge" / "organization" / "fresh.md").write_text(
                "---\n"
                "kind: source-recipe\n"
                "source: GLPI\n"
                "ttl_days: 30\n"
                "last_verified: 2026-12-10\n"
                "---\n"
                "# Fresh\n",
                encoding="utf-8",
            )
            (root / "inbox").mkdir()
            (root / "inbox" / "2026-12-17-dump.md").write_text("raw note\n", encoding="utf-8")
            (root / "tools" / "drafts").mkdir(parents=True)
            (root / "tools" / "drafts" / "pc_stats.py").write_text("# status: draft\nprint(1)\n", encoding="utf-8")
            (root / "tools" / "catalog.md").write_text(
                "# Tools Catalog\n\n| Name | Path | Purpose | Status |\n|---|---|---|---|\n"
                "| list-depts | `tools/scripts/list_depts.py` | List org units | verified |\n",
                encoding="utf-8",
            )
            (root / "experience").mkdir()
            (root / "experience" / "tasks.md").write_text(
                "# Tasks\n\n- [ ] [PROBE] Check LDAP timeout\n- [x] Done item\n",
                encoding="utf-8",
            )

            state = build_index(root, write=True, today=datetime.date(2026, 12, 17))
            self.assertEqual(len(state["stale_recipes"]), 1)
            self.assertEqual(state["stale_recipes"][0]["path"], "knowledge/organization/departments.md")
            self.assertEqual(len(state["inbox_items"]), 1)
            self.assertEqual(len(state["draft_scripts"]), 1)
            self.assertEqual(state["open_probes"], 1)

            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("[STALE]", index_md)
            self.assertIn("knowledge/organization/departments.md", index_md)
            self.assertIn("pc_stats.py", index_md)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_build_index.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Create all canonical templates in `templates/` and implement `scripts/build_index.py`**

Key implementation details:
- `templates/AGENTS.md`: concise book manual encoding the 3-phase agent protocol (Orient via `.attic/index.md`, Work with `workspace/`/`tools/drafts/`/`inbox/`, Capture via `record_exp.py` + `build_index.py`), North Stars, skills registry, and Base Fallback CLI commands. *(Superseded 2026-12-18: the shipped template encodes the 5-step loop `Orient → Recall → Reuse → Work → Capture` — v1.1 recall wave, `scripts/recall.py`; see Spec §3.1 alignment note.)*
- `templates/policies/boundaries.md`: exact Green/Yellow/Red globs from Spec §4.1 + `Red-Zone Policy: ask`.
- `templates/policies/access.md`: default YAML frontmatter (`allowed_harnesses: ["*"]`, `allowed_models: ["*"]`, `unknown_model_policy: warn`, `git_remote_policy: forbid`, `allowed_git_remotes: []`) + instructions for locking down to local models.
- `templates/gitignore.tmpl`: ignores `workspace/`, `.attic/runtime/`, `.env`, `.env.*`, `*.key`, `*.pem`, `*.pfx`, `*.p12`, `__pycache__/`.
- `scripts/build_index.py`: ignores `README.md` placeholders in `inbox/` when counting unsorted inbox items; marks `source-recipe` stale when `last_verified` is missing/unparseable or `(today - last_verified).days > ttl_days`; emits compact deterministic Markdown to `.attic/index.md`.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_build_index.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add templates/ scripts/build_index.py tests/test_build_index.py
git commit -m "feat(templates): add canonical workspace templates and book index generator"
```

---

### Task 4: Read-Only Inspector & Non-Destructive Initializer (`scripts/inspect_attic.py`, `scripts/init_attic.py`)

**Files:**
- Create: `scripts/inspect_attic.py`
- Create: `scripts/init_attic.py`
- Test: `tests/test_inspect_and_init.py`

**Interfaces:**
- Consumes: `scripts._common`, `scripts.check_boundaries`, `scripts.check_access`, `scripts.build_index`, `templates/`.
- Produces:
  - `scripts.inspect_attic`: `CANONICAL_STATES = ("NONE", "FOREIGN_WORKSPACE", "HEALTHY_ACTIVE", "HEALTHY_NEW_HARNESS", "PARTIAL_CORRUPTED", "INCOMPATIBLE_SCHEMA")`, `inspect_workspace(target: Path, *, harness: str | None = None) -> dict[str, object]` (strictly read-only, zero filesystem writes), CLI `main(argv) -> int`.
  - `scripts.init_attic`: `probe_host_environment() -> dict[str, object]` (read-only OS/shell/tool detection, zero secrets), `init_workspace(target: Path, *, harness: str = "generic", probe_host: bool = False, dry_run: bool = False, force_foreign: bool = False) -> dict[str, object]`, CLI `main(argv) -> int`.

- [ ] **Step 1: Write failing tests in `tests/test_inspect_and_init.py`**

```python
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestInspectAndInit(unittest.TestCase):
    def test_inspect_classifies_all_six_states(self):
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            # 1. NONE
            d_none = base / "empty"
            d_none.mkdir()
            self.assertEqual(inspect_workspace(d_none, harness="codex")["state"], "NONE")

            # 2. FOREIGN_WORKSPACE (e.g., meta-project repo)
            d_foreign = base / "foreign"
            (d_foreign / ".agents" / "project_knowledge").mkdir(parents=True)
            (d_foreign / "AGENTS.md").write_text("# Meta-Project\n", encoding="utf-8")
            self.assertEqual(inspect_workspace(d_foreign, harness="codex")["state"], "FOREIGN_WORKSPACE")

            # 3. HEALTHY_ACTIVE after init
            d_attic = base / "corp"
            init_workspace(d_attic, harness="codex", probe_host=True)
            res_active = inspect_workspace(d_attic, harness="codex")
            self.assertEqual(res_active["state"], "HEALTHY_ACTIVE")
            self.assertTrue((d_attic / ".attic" / "index.md").is_file())
            self.assertTrue((d_attic / ".attic" / "scripts" / "build_index.py").is_file())

            # 4. HEALTHY_NEW_HARNESS
            res_new = inspect_workspace(d_attic, harness="claude-code")
            self.assertEqual(res_new["state"], "HEALTHY_NEW_HARNESS")

            # 5. PARTIAL_CORRUPTED (remove boundaries.md)
            (d_attic / "policies" / "boundaries.md").unlink()
            self.assertEqual(inspect_workspace(d_attic, harness="codex")["state"], "PARTIAL_CORRUPTED")

            # 6. INCOMPATIBLE_SCHEMA
            d_incompat = base / "incompat"
            (d_incompat / ".attic").mkdir(parents=True)
            (d_incompat / ".attic" / "attic.json").write_text(
                json.dumps({"schema_version": 999, "profile": "corp-attic", "harnesses": []}),
                encoding="utf-8",
            )
            self.assertEqual(inspect_workspace(d_incompat, harness="codex")["state"], "INCOMPATIBLE_SCHEMA")

    def test_init_refuses_foreign_workspace_and_preserves_existing_pages(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            foreign = base / "repo"
            foreign.mkdir()
            (foreign / "CLAUDE.md").write_text("# Foreign\n", encoding="utf-8")
            res = init_workspace(foreign, harness="claude-code")
            self.assertEqual(res["status"], "REFUSED_FOREIGN_WORKSPACE")

            attic = base / "attic"
            init_workspace(attic, harness="codex")
            custom = attic / "knowledge" / "organization" / "custom.md"
            custom.write_text("My corp org data\n", encoding="utf-8")
            # Re-init with second harness must NOT overwrite existing pages
            res2 = init_workspace(attic, harness="claude-code")
            self.assertEqual(res2["status"], "OK")
            self.assertEqual(custom.read_text(encoding="utf-8"), "My corp org data\n")
            reg = json.loads((attic / ".attic" / "attic.json").read_text(encoding="utf-8"))
            self.assertIn("codex", reg["harnesses"])
            self.assertIn("claude-code", reg["harnesses"])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_inspect_and_init.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scripts/inspect_attic.py` and `scripts/init_attic.py`**

Key implementation details:
- `inspect_attic.py`: never writes any file; checks `.attic/attic.json` schema version first (`INCOMPATIBLE_SCHEMA` if `> SCHEMA_VERSION` or non-integer); detects `FOREIGN_WORKSPACE` when `.attic/attic.json` is absent and any of `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, `.windsurfrules`, `.agents/` exist; validates critical files (`AGENTS.md`, `policies/boundaries.md`, `policies/access.md`, `.attic/attic.json`); calls `collect_book_state()` read-only for `stale_recipes`, `inbox_count`, `draft_count`, `open_probes`.
- `init_attic.py`: refuses `FOREIGN_WORKSPACE` unless `force_foreign=True`; refuses `INCOMPATIBLE_SCHEMA` unconditionally; copies missing template files without overwriting existing files; creates `.gitignore` from `templates/gitignore.tmpl` if absent; copies stdlib scripts from repo `scripts/` into `.attic/scripts/` (fallback mode) and registers harness in `.attic/attic.json`; when `probe_host=True`, detects OS (`platform`), shell, Python version, and presence of common admin CLI tools via `shutil.which` (`git`, `ssh`, `jq`, `curl`, `docker`, `kubectl`, `ansible`, `ldapsearch`, `pwsh`, `powershell`, `rg`) and writes `knowledge/environment/host-profile.md` (with `kind: source-recipe`, `ttl_days: 30`, `read_only: true`); builds `.attic/index.md` and writes `.attic/reports/init-<ts>.json`.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_inspect_and_init.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/inspect_attic.py scripts/init_attic.py tests/test_inspect_and_init.py
git commit -m "feat(lifecycle): add read-only attic inspector and non-destructive initializer"
```

---

### Task 5: Operational Memory & Epistemic Triage (`scripts/record_exp.py`, `scripts/compact_memory.py`, `scripts/triage_incident.py`)

**Files:**
- Create: `scripts/record_exp.py`
- Create: `scripts/compact_memory.py`
- Create: `scripts/triage_incident.py`
- Test: `tests/test_experience_and_triage.py`

**Interfaces:**
- Consumes: `scripts._common`, `scripts._privacy`, `scripts.build_index`.
- Produces:
  - `scripts.record_exp`: `record_entry(root: Path, *, kind: str, category: str, target: str, summary: str, outcome: str, pin: bool = False, date_str: str | None = None) -> dict[str, object]` (`kind` in `{"solution", "failure", "observation"}`), CLI `main(argv) -> int`.
  - `scripts.compact_memory`: `compact_experience(root: Path, *, max_rows: int = 30, keep_rows: int = 15, dry_run: bool = True) -> dict[str, object]`, CLI `main(argv) -> int`.
  - `scripts.triage_incident`: `open_probe(...)`, `record_evidence(...)`, `promote_probe(...)`, `close_probe(...)`, `check_tasks(root: Path) -> dict[str, object]`, CLI `main(argv) -> int` supporting subcommands `probe`, `record-evidence`, `promote`, `close-probe`, `check-tasks`.

- [ ] **Step 1: Write failing tests in `tests/test_experience_and_triage.py`**

```python
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestExperienceAndTriage(unittest.TestCase):
    def setUp(self):
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self):
        self._tmp.cleanup()

    def test_record_exp_writes_and_refuses_secrets_without_echo(self):
        from scripts._privacy import PrivacyRefusal
        from scripts.record_exp import record_entry

        corp_dns = "dc01." + "corp." + "local"
        corp_ip = "10." + "10.0.5"
        res = record_entry(
            self.root,
            kind="solution",
            category="ldap",
            target=corp_dns,
            summary="Query AD units | with pipe",
            outcome=f"Use ldapsearch -LLL over {corp_ip}",
        )
        self.assertEqual(res["status"], "OK")
        content = (self.root / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(corp_dns, content)
        self.assertIn(r"\|", content)

        secret = "ghp_" + "secretTokenValue1234567890abcdef1234"
        with self.assertRaises(PrivacyRefusal) as ctx:
            record_entry(
                self.root,
                kind="observation",
                category="auth",
                target="api",
                summary="failed login",
                outcome=f"token='{secret}'",
            )
        self.assertNotIn(secret, str(ctx.exception))

    def test_compact_memory_rotates_unpinned_rows_to_archive(self):
        from scripts.compact_memory import compact_experience
        from scripts.record_exp import record_entry

        record_entry(self.root, kind="observation", category="env", target="a", summary="pinned", outcome="keep", pin=True)
        for i in range(6):
            record_entry(self.root, kind="observation", category="env", target=f"t{i}", summary=f"s{i}", outcome=f"o{i}")

        dry = compact_experience(self.root, max_rows=4, keep_rows=2, dry_run=True)
        self.assertGreater(dry["files"]["experience/observations.md"]["rotate_count"], 0)
        applied = compact_experience(self.root, max_rows=4, keep_rows=2, dry_run=False)
        self.assertEqual(applied["status"], "COMPACTED")
        obs_text = (self.root / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertIn("[pin]", obs_text)
        archive_files = list((self.root / "archive" / "experience").glob("observations_*.md"))
        self.assertEqual(len(archive_files), 1)

    def test_triage_probe_evidence_promote_gate(self):
        from scripts.triage_incident import check_tasks, open_probe, promote_probe, record_evidence

        p = open_probe(self.root, hypothesis="DNS timeout on vlan 20", discriminator="dig @192.0.2.2 host.example.invalid")
        probe_id = p["probe_id"]
        self.assertEqual(check_tasks(self.root)["open_probes"], 1)

        # Promoting without evidence must fail closed
        denied = promote_probe(self.root, probe_id=probe_id, fix_plan="Switch resolver")
        self.assertEqual(denied["status"], "BLOCKED_NO_EVIDENCE")

        record_evidence(self.root, probe_id=probe_id, evidence="dig timed out after 5s on 192.0.2.2; 192.0.2.3 ok")
        ok = promote_probe(self.root, probe_id=probe_id, fix_plan="Use 192.0.2.3")
        self.assertEqual(ok["status"], "PROMOTED")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_experience_and_triage.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scripts/record_exp.py`, `scripts/compact_memory.py`, and `scripts/triage_incident.py`**

Key implementation details:
- `record_exp.py`: maps `solution` → `experience/solutions.md`, `failure` → `experience/failures.md`, `observation` → `experience/observations.md`; runs `sanitize_or_refuse(combined, profile="corp-attic")`; escapes `|` as `\|` and collapses newlines; appends row atomically; triggers `build_index(root, write=True)`.
- `compact_memory.py`: inspects `experience/{solutions,failures,observations}.md`; preserves header + `[pin]` rows + newest `keep_rows` unpinned rows; appends rotated rows to `archive/experience/<stem>_YYYYMM.md`.
- `triage_incident.py`: tracks `DIAG-NNN` probes in `experience/tasks.md` (`- [ ] [PROBE] DIAG-001 | ...`, `- [ ] [EVIDENCE] DIAG-001 | ...`, `- [ ] [FIX] DIAG-001 | ...`, `- [x] [CLOSED] DIAG-001 | ...`); runs `corp-attic` privacy refusal on all inputs; `promote_probe` refuses if no `[EVIDENCE]` line exists for `probe_id`.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_experience_and_triage.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/record_exp.py scripts/compact_memory.py scripts/triage_incident.py tests/test_experience_and_triage.py
git commit -m "feat(memory): add experience recorder, compaction, and epistemic triage CLI"
```

---

### Task 6: Curation, Batch Red-Zone Tuning, Sanitized Export & Updater (`scripts/curate_inbox.py`, `scripts/tune_attic.py`, `scripts/export_sanitized.py`, `scripts/update_attic.py`)

**Files:**
- Create: `scripts/curate_inbox.py`
- Create: `scripts/tune_attic.py`
- Create: `scripts/export_sanitized.py`
- Create: `scripts/update_attic.py`
- Test: `tests/test_curate_tune_export_update.py`

**Interfaces:**
- Consumes: `scripts._common`, `scripts._privacy`, `scripts.check_boundaries`, `scripts.build_index`, `scripts.compact_memory`.
- Produces:
  - `scripts.curate_inbox`: `scan_inbox_and_drafts(root: Path) -> dict[str, object]`, `promote_draft(root: Path, draft_relpath: str, *, target_name: str, purpose: str, safety: str = "read-only") -> dict[str, object]`, `archive_item(root: Path, relpath: str) -> dict[str, object]`, CLI `main(argv) -> int`.
  - `scripts.tune_attic`: `analyze_friction(root: Path) -> dict[str, object]`, `apply_tune_plan(root: Path, plan_path: Path) -> dict[str, object]` (validates Red-Zone targets, runs `corp-attic` privacy gate, snapshots originals to `.attic/reports/snapshots/<plan_id>/`, atomically writes all files with rollback on error), `restore_tune_plan(root: Path, plan_path: Path) -> dict[str, object]`, CLI `main(argv) -> int`.
  - `scripts.export_sanitized`: `export_artifact(root: Path, source_relpath: str, *, out_path: Path | None = None) -> dict[str, object]`, `export_context_pack(root: Path, *, relpaths: list[str] | None = None, query: str | None = None, max_chars: int = 8000, out_path: Path | None = None) -> dict[str, object]`, CLI `main(argv) -> int`.
  - `scripts.update_attic`: `check_update(target: Path, source_repo: Path) -> dict[str, object]`, `apply_update(target: Path, source_repo: Path) -> dict[str, object]`, `restore_update(target: Path, journal_path: Path) -> dict[str, object]`, CLI `main(argv) -> int`.

- [ ] **Step 1: Write failing unit and adversarial tests in `tests/test_curate_tune_export_update.py`**

```python
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestCurateTuneExportUpdate(unittest.TestCase):
    def setUp(self):
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self):
        self._tmp.cleanup()

    def test_curate_scans_draft_syntax_and_promotes_to_catalog(self):
        from scripts.curate_inbox import promote_draft, scan_inbox_and_drafts

        good = self.root / "tools" / "drafts" / "inventory.py"
        good.write_text("# status: draft\n# purpose: query pcs\nprint('ok')\n", encoding="utf-8")
        bad = self.root / "tools" / "drafts" / "broken.py"
        bad.write_text("def broken(:\n", encoding="utf-8")

        scan = scan_inbox_and_drafts(self.root)
        by_path = {d["path"]: d for d in scan["drafts"]}
        self.assertTrue(by_path["tools/drafts/inventory.py"]["syntax_ok"])
        self.assertFalse(by_path["tools/drafts/broken.py"]["syntax_ok"])

        promoted = promote_draft(
            self.root, "tools/drafts/inventory.py",
            target_name="inventory.py", purpose="Query PC inventory",
        )
        self.assertEqual(promoted["status"], "PROMOTED")
        self.assertTrue((self.root / "tools" / "scripts" / "inventory.py").is_file())
        self.assertFalse(good.exists())
        self.assertIn("inventory.py", (self.root / "tools" / "catalog.md").read_text(encoding="utf-8"))

    def test_tune_batch_apply_and_rollback_and_secret_refusal(self):
        from scripts.tune_attic import apply_tune_plan, restore_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        plan_path = self.root / ".attic" / "reports" / "tune-20261217.json"
        plan = {
            "plan_id": "tune-20261217",
            "edits": [
                {"path": "AGENTS.md", "content": orig_agents + "\n<!-- tuned -->\n"},
                {"path": ".gitignore", "content": "workspace/\n.attic/runtime/\n*.log\n"},
            ],
        }
        plan_path.write_text(json.dumps(plan), encoding="utf-8")

        res = apply_tune_plan(self.root, plan_path)
        self.assertEqual(res["status"], "APPLIED")
        self.assertIn("<!-- tuned -->", (self.root / "AGENTS.md").read_text(encoding="utf-8"))

        restored = restore_tune_plan(self.root, plan_path)
        self.assertEqual(restored["status"], "RESTORED")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)

        # Adversarial: secret in plan must refuse before writing ANY file
        bad_plan = self.root / ".attic" / "reports" / "tune-bad.json"
        bad_plan.write_text(json.dumps({
            "plan_id": "tune-bad",
            "edits": [
                {"path": "AGENTS.md", "content": "changed\n"},
                {"path": ".gitignore", "content": "token = '" + "ghp_" + "1234567890abcdef1234567890abcdef1234'\n"},
            ],
        }), encoding="utf-8")
        bad_res = apply_tune_plan(self.root, bad_plan)
        self.assertEqual(bad_res["status"], "REFUSED_PRIVACY")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)

    def test_export_sanitized_artifact_and_context_pack_scrubs_corp_infra(self):
        from scripts.export_sanitized import export_artifact, export_context_pack

        corp_dns = "dc01." + "corp." + "local"
        corp_ip = "10." + "20.30.40"
        corp_user = "CORP\\" + "admin01"
        src = self.root / "knowledge" / "infrastructure" / "ad.md"
        src.write_text(
            f"# AD Notes\nPrimary DC is {corp_dns} ({corp_ip}), share \\\\fs01\\sys, user {corp_user}.\n",
            encoding="utf-8",
        )
        out_art = export_artifact(self.root, "knowledge/infrastructure/ad.md")
        self.assertEqual(out_art["status"], "EXPORTED")
        self.assertNotIn(corp_ip, out_art["content"])
        self.assertNotIn(corp_dns, out_art["content"])
        self.assertNotIn(corp_user, out_art["content"])

        pack = export_context_pack(self.root, query="Primary DC", max_chars=2000)
        self.assertEqual(pack["status"], "EXPORTED")
        self.assertIn("<SERVER_01>", pack["content"])
        self.assertNotIn(corp_ip, pack["content"])

    def test_update_attic_updates_framework_scripts_without_touching_user_pages(self):
        from scripts.update_attic import apply_update, check_update, restore_update

        user_page = self.root / "knowledge" / "organization" / "my_org.md"
        user_page.write_text("Confidential org tree\n", encoding="utf-8")
        # Simulate stale fallback script
        (self.root / ".attic" / "scripts" / "build_index.py").write_text("# old copy\n", encoding="utf-8")

        chk = check_update(self.root, REPO_ROOT)
        self.assertGreater(len(chk["changed_files"]), 0)

        upd = apply_update(self.root, REPO_ROOT)
        self.assertEqual(upd["status"], "UPDATED")
        self.assertEqual(user_page.read_text(encoding="utf-8"), "Confidential org tree\n")

        rest = restore_update(self.root, Path(upd["journal_path"]))
        self.assertEqual(rest["status"], "RESTORED")
        self.assertEqual((self.root / ".attic" / "scripts" / "build_index.py").read_text(encoding="utf-8"), "# old copy\n")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_curate_tune_export_update.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scripts/curate_inbox.py`, `scripts/tune_attic.py`, `scripts/export_sanitized.py`, and `scripts/update_attic.py`**

Key implementation details:
- `curate_inbox.py`: refuses promoting drafts with syntax errors (`ast.parse` for `.py`) or `corp-attic` privacy blocks; removes `# status: draft` marker or updates header to `verified` when promoting to `tools/scripts/`; appends catalog row to `tools/catalog.md`; rebuilds `.attic/index.md` and writes `.attic/reports/curate-<ts>.json`.
- `tune_attic.py`:
  - `analyze_friction`: summarizes inbox backlog, stale recipes, failure/observation counts, and boundary audit findings.
  - `apply_tune_plan`: validates every edit path via `normalize_relpath` (rejecting traversal), runs `sanitize_or_refuse(..., profile="corp-attic")` across ALL planned file contents BEFORE touching disk (all-or-nothing), creates snapshot directory `.attic/reports/snapshots/<plan_id>/`, saves original files + manifest JSON, applies edits via `atomic_write_text`, and rolls back all already-written files if any write raises an exception.
  - `restore_tune_plan`: restores every file from its snapshot manifest.
- `export_sanitized.py`:
  - Runs `sanitize_or_refuse(text, profile="portable-export")` (refusing secrets immediately), then runs a **second verification pass** `classify(redacted, profile="portable-export")` asserting zero `BLOCK` findings survive before returning/writing.
  - `export_context_pack`: selects pages from `knowledge/`, `tools/catalog.md`, `experience/`, `workflows/` by explicit `relpaths` or keyword match (`query`), bounds total size to `max_chars`, redacts across the whole pack using one shared alias map so `<SERVER_01>` stays consistent across sections, then runs the mandatory verification pass.
- `update_attic.py`: compares framework-managed `.attic/scripts/*` and `.attic/skills/*` by sha256 against `source_repo`; never modifies `knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, `policies/`, or `AGENTS.md`; writes journal + backups under `.attic/reports/update-<ts>.json` for atomic `restore_update`.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_curate_tune_export_update.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/curate_inbox.py scripts/tune_attic.py scripts/export_sanitized.py scripts/update_attic.py tests/test_curate_tune_export_update.py
git commit -m "feat(workflows): add curate, batch tune, sanitized export, and framework updater CLIs"
```

---

### Task 7: Thin Cross-Harness Hooks Layer (`hooks/dispatch.py`, `hooks/install.py`, `hooks/hooks.json`, `hooks/README.md`)

**Files:**
- Create: `hooks/dispatch.py`
- Create: `hooks/install.py`
- Create: `hooks/hooks.json`
- Create: `hooks/README.md`
- Test: `tests/test_hooks.py`

**Interfaces:**
- Consumes: `scripts.inspect_attic`, `scripts.check_boundaries`, `scripts.check_access`, `scripts.compact_memory`, `scripts.triage_incident`.
- Produces:
  - `hooks/dispatch.py`: CLI `--harness {claude-code,zcode,antigravity,codex,gemini,cursor,copilot} --event {session-start,pre-tool-use,post-tool-use,post-tool-use-failure,pre-invocation,pre-compact} [--red-policy {ask,force_ask,deny}] [--cwd <dir>]`; reads JSON payload from `stdin`, emits strictly one JSON object on `stdout`.
  - `hooks/install.py`: CLI `install | verify | uninstall` for `--harness <name|all> [--red-policy ask|force_ask|deny] [--target <dir>]`.

- [ ] **Step 1: Write failing unit and adversarial tests in `tests/test_hooks.py`**

```python
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestHooksDispatcher(unittest.TestCase):
    def _run_hook(self, harness: str, event: str, payload: dict, cwd: Path, extra: list[str] | None = None):
        cmd = [
            sys.executable,
            str(REPO_ROOT / "hooks" / "dispatch.py"),
            "--harness", harness,
            "--event", event,
            "--cwd", str(cwd),
            *(extra or []),
        ]
        return subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True)

    def test_silent_noop_outside_attic_and_inside_meta_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            foreign = Path(tmp) / "meta-repo"
            (foreign / ".agents" / "project_knowledge").mkdir(parents=True)
            (foreign / "AGENTS.md").write_text("# Meta-Project\n", encoding="utf-8")

            for harness in ("claude-code", "antigravity", "gemini", "codex", "cursor", "copilot", "zcode"):
                proc = self._run_hook(harness, "session-start", {}, foreign)
                self.assertEqual(proc.returncode, 0, msg=f"{harness}: {proc.stderr}")
                parsed = json.loads(proc.stdout)
                self.assertIsInstance(parsed, dict)

    def test_pre_tool_use_enforces_boundaries_read_exemption_and_git_push_block(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")

            # Green write -> allow
            p_green = self._run_hook(
                "claude-code", "pre-tool-use",
                {"tool_name": "Write", "tool_input": {"file_path": str(attic / "inbox" / "note.md")}},
                attic, ["--red-policy", "ask"],
            )
            self.assertEqual(p_green.returncode, 0)
            self.assertEqual(json.loads(p_green.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")

            # Red write -> ask on claude-code, deny (rc=2) on codex
            p_red_cc = self._run_hook(
                "claude-code", "pre-tool-use",
                {"tool_name": "Edit", "tool_input": {"file_path": str(attic / "policies" / "access.md")}},
                attic, ["--red-policy", "ask"],
            )
            self.assertEqual(p_red_cc.returncode, 0)
            self.assertEqual(json.loads(p_red_cc.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

            p_red_codex = self._run_hook(
                "codex", "pre-tool-use",
                {"tool_name": "Edit", "tool_input": {"file_path": str(attic / "policies" / "access.md")}},
                attic, ["--red-policy", "ask"],
            )
            self.assertEqual(p_red_codex.returncode, 2)

            # Read on Red Zone -> ALWAYS allow (ADR #15)
            p_read = self._run_hook(
                "codex", "pre-tool-use",
                {"tool_name": "Read", "tool_input": {"file_path": str(attic / "policies" / "access.md")}},
                attic, ["--red-policy", "deny"],
            )
            self.assertEqual(p_read.returncode, 0)

            # Bash git push blocked under default git_remote_policy: forbid
            p_push = self._run_hook(
                "antigravity", "pre-tool-use",
                {"tool_name": "run_command", "tool_input": {"CommandLine": "git push origin main"}},
                attic,
            )
            self.assertEqual(p_push.returncode, 0)
            self.assertEqual(json.loads(p_push.stdout)["decision"], "deny")

    def test_session_start_injects_digest_under_4000_chars(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="antigravity")
            proc = self._run_hook("antigravity", "session-start", {}, attic)
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertLessEqual(len(msg), 4000)
            self.assertIn(".attic/index.md", msg)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_hooks.py -v`
Expected: FAIL because `hooks/dispatch.py` does not exist yet.

- [ ] **Step 3: Implement `hooks/dispatch.py`, `hooks/install.py`, `hooks/hooks.json`, and `hooks/README.md`**

Key implementation details:
- Strictly match per-harness JSON schemas and exit codes verified from `meta-project/hooks/README.md`:
  - `antigravity`: always `rc=0`; `PreToolUse` returns `{"decision": "allow"|"ask"|"force_ask"|"deny", "reason": ...}`; `SessionStart`/`PreInvocation` returns `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`; `PostToolUse` strictly returns `{}`.
  - `claude-code` / `zcode`: `PreToolUse` returns `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"|"ask"|"deny", "permissionDecisionReason": ...}}` (`rc=2` on `deny`, `rc=0` on `allow`/`ask`); `SessionStart` returns `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "..."}}`.
  - `gemini`: always `rc=0`; `PreToolUse` returns `{"decision": "allow"|"ask"|"deny", "reason": ...}`; `SessionStart` returns `{"systemMessage": "..."}`.
  - `cursor` / `copilot` / `codex`: no interactive `ask` — `ask`/`force_ask` degrade fail-closed to `deny`/`block` (`rc=2`); `SessionStart` returns `{"additionalContext": "..."}`.
- Sliding-window Circuit Breaker cache stored exclusively in `Path(tempfile.gettempdir()) / "meta-pc-corp-cb"` (zero writes to workspace).
- `hooks/install.py` installs/verifies/uninstalls hook configs cleanly with a marker `"meta-pc-corp"` so user hooks and `meta-project` hooks are never disturbed.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m unittest tests/test_hooks.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add hooks/ tests/test_hooks.py
git commit -m "feat(hooks): add thin multi-harness hook dispatcher and installer"
```

---

### Task 8: 10 Canonical Skills (`skills/`), Plugin Manifests, Docs & Integrity Suite (`tests/test_integrity.py`)

**Files:**
- Create: `skills/init-attic/SKILL.md`
- Create: `skills/scan-attic/SKILL.md`
- Create: `skills/curate-attic/SKILL.md`
- Create: `skills/tune-attic/SKILL.md`
- Create: `skills/harvest-artifact/SKILL.md`
- Create: `skills/export-sanitized/SKILL.md`
- Create: `skills/ground-attic/SKILL.md`
- Create: `skills/record-experience/SKILL.md`
- Create: `skills/triage-attic/SKILL.md`
- Create: `skills/update-attic/SKILL.md`
- Create: `plugin.json`
- Create: `hooks.json`
- Create: `gemini-extension.json`
- Create: `.claude-plugin/plugin.json`
- Create: `.claude-plugin/marketplace.json`
- Create: `.cursor-plugin/plugin.json`
- Create: `.cursor-plugin/marketplace.json`
- Create: `AGENTS.md`
- Create: `README.md`
- Create: `README.ru.md`
- Create: `.gitignore`
- Create: `LICENSE`
- Test: `tests/test_integrity.py`

**Interfaces:**
- Consumes: All `scripts/`, `templates/`, `hooks/` from Tasks 1–7.
- Produces: Complete installable cross-harness plugin package `meta-pc-corp` + full integrity and privacy verification gate.

- [ ] **Step 1: Write failing integrity & contract tests in `tests/test_integrity.py`**

```python
import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

EXPECTED_SKILLS = {
    "init-attic",
    "scan-attic",
    "curate-attic",
    "tune-attic",
    "harvest-artifact",
    "export-sanitized",
    "ground-attic",
    "record-experience",
    "triage-attic",
    "update-attic",
}

META_PROJECT_RESERVED_SKILLS = {
    "init-meta-project",
    "manage-meta-project",
    "decommission-meta-project",
    "ground-meta-project",
    "scan-meta-project",
    "tune-meta-project",
    "update-meta-project",
    "record-observation",
    "sync-architecture",
    "triage-incident",
    "relay-handoff",
    "relaunch-team",
}


class TestIntegrity(unittest.TestCase):
    def test_all_ten_skills_canonical_and_disjoint_from_meta_project(self):
        from scripts._common import parse_frontmatter

        skills_dir = REPO_ROOT / "skills"
        found = {p.name for p in skills_dir.iterdir() if p.is_dir()}
        self.assertEqual(found, EXPECTED_SKILLS)
        self.assertEqual(found & META_PROJECT_RESERVED_SKILLS, set())

        for skill_name in sorted(EXPECTED_SKILLS):
            skill_md = skills_dir / skill_name / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
            text = skill_md.read_text(encoding="utf-8")
            meta, body = parse_frontmatter(text)
            self.assertEqual(meta.get("name"), skill_name)
            self.assertTrue(meta.get("description"))
            self.assertIn("## When to invoke skill", body)
            self.assertIn("## Execution steps", body)

    def test_all_plugin_manifests_valid_and_namespaced_meta_pc_corp(self):
        manifest_paths = [
            REPO_ROOT / "plugin.json",
            REPO_ROOT / "gemini-extension.json",
            REPO_ROOT / ".claude-plugin" / "plugin.json",
            REPO_ROOT / ".claude-plugin" / "marketplace.json",
            REPO_ROOT / ".cursor-plugin" / "plugin.json",
            REPO_ROOT / ".cursor-plugin" / "marketplace.json",
        ]
        for mp in manifest_paths:
            self.assertTrue(mp.is_file(), f"Missing manifest {mp}")
            data = json.loads(mp.read_text(encoding="utf-8"))
            self.assertEqual(data["name"], "meta-pc-corp")

        ag_hooks = json.loads((REPO_ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("meta-pc-corp-guard", ag_hooks)
        cc_hooks = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("hooks", cc_hooks)

    def test_framework_repo_passes_strict_portable_export_privacy_audit(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"),
             "--profile", "portable-export", "--audit-tree", "--root", str(REPO_ROOT), "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Privacy violations in repo:\n{proc.stdout}\n{proc.stderr}")

    def test_end_to_end_init_curate_tune_export_lifecycle(self):
        import tempfile
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "e2e-attic"
            init_workspace(ws, harness="antigravity", probe_host=True)
            info = inspect_workspace(ws, harness="antigravity")
            self.assertEqual(info["state"], "HEALTHY_ACTIVE")
            self.assertTrue((ws / ".attic" / "skills" / "curate-attic" / "SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify RED**

Run: `python -m unittest tests/test_integrity.py -v`
Expected: FAIL (missing `skills/`, manifests, docs).

- [ ] **Step 3: Create the 10 skills, plugin manifests, `AGENTS.md`, `README.md`, `README.ru.md`, `.gitignore`, `LICENSE`, and wire `.attic/skills/` copying in `scripts/init_attic.py`**

Key implementation details:
- Every skill has YAML frontmatter (`name`, `license: MIT`, `compatibility: "Requires Python 3.10+"`, `description`), `## When to invoke skill`, `## Execution steps`, and explicit responsibility boundaries matching Spec §5.1.
- `skills/tune-attic/SKILL.md` explicitly encodes the manual-invocation batch apply workflow: stage Red-Zone edits into `.attic/reports/tune-<ts>.json`, apply via single `python scripts/tune_attic.py apply --plan ...` command, and never run `apply` during unprompted/background passes.
- `skills/curate-attic/SKILL.md` explicitly encodes `read_only: true` gating for refreshing `[STALE]` source recipes (fail-closed: request confirmation if `read_only` is `false` or omitted).
- `scripts/init_attic.py` copies canonical skills from `skills/` into `<target>/.attic/skills/` (if present in framework repo) so Base Fallback Mode has both scripts and local skills.
- `AGENTS.md` (repo root) documents `meta-pc-corp` itself (North Stars, repo map, CLI verification commands, `python tests/run_parallel.py`).

- [ ] **Step 4: Run full parallel test suite to verify GREEN**

Run: `python tests/run_parallel.py`
Expected: ALL test modules PASS (0 failures, 0 errors).

- [ ] **Step 5: Commit**

```bash
git add skills/ plugin.json hooks.json gemini-extension.json .claude-plugin/ .cursor-plugin/ AGENTS.md README.md README.ru.md .gitignore LICENSE scripts/init_attic.py tests/test_integrity.py
git commit -m "feat(package): add 10 canonical skills, multi-harness manifests, docs, and integrity suite"
```
