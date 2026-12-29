import datetime
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]

# A42 registry self-sandboxing (H18 INFO-1): every direct invocation gets a
# per-process temp trust registry — the shared user profile is never touched.
import sys as _sys
from pathlib import Path as _Path

_A42_ROOT = _Path(__file__).resolve().parents[1]
if str(_A42_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_A42_ROOT))
from tests._registry_sandbox import install as _reg_install, restore as _reg_restore


if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# v1.2 §B (s2, packet h-8b237f35730a): fixtures in this module run as
# AUTHORIZED sessions (the deployed work.md template is deny-default) so the
# pre-s2 mutator behavior they pin stays unchanged; the Write-Policy gates
# themselves are pinned by TestWritePolicyGate in test_boundaries_and_access.
# Scoped to module lifecycle (setUpModule/tearDownModule) so combined
# single-process unittest discovery never leaks ATTIC_ALLOW_WRITE across modules.
_PREV_ATTIC_ALLOW_WRITE: str | None = None


def setUpModule() -> None:
    _reg_install()  # A42: FIRST line of the body (merge rule — never a second def)
    global _PREV_ATTIC_ALLOW_WRITE
    _PREV_ATTIC_ALLOW_WRITE = os.environ.get("ATTIC_ALLOW_WRITE")
    os.environ["ATTIC_ALLOW_WRITE"] = "1"


def tearDownModule() -> None:
    if _PREV_ATTIC_ALLOW_WRITE is None:
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
    else:
        os.environ["ATTIC_ALLOW_WRITE"] = _PREV_ATTIC_ALLOW_WRITE
    _reg_restore()  # A42: LAST line of the body (merge rule)


def _snapshot_tree(root: Path) -> dict[str, tuple[str, int]]:
    """Capture relative paths, types/hashes-free mtime_ns/size to verify zero writes."""
    if not root.exists():
        return {}
    snap: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for d in dirnames:
            p = Path(dirpath) / d
            snap[p.relative_to(root).as_posix() + "/"] = ("dir", p.stat().st_mtime_ns)
        for f in sorted(filenames):
            p = Path(dirpath) / f
            st = p.stat()
            snap[p.relative_to(root).as_posix()] = ("file", st.st_mtime_ns ^ st.st_size)
    return snap


def _write_minimal_healthy_attic(
    root: Path,
    *,
    schema_version: object = 1,
    harnesses: object = None,
    include_index: bool = True,
    include_scripts: bool = True,
) -> None:
    if harnesses is None:
        harnesses = ["codex"]
    (root / "policies").mkdir(parents=True, exist_ok=True)
    (root / ".attic").mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text("# Attic Agent Instructions\n", encoding="utf-8")
    (root / "policies" / "boundaries.md").write_text(
        (REPO_ROOT / "templates" / "policies" / "boundaries.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (root / "policies" / "access.md").write_text(
        (REPO_ROOT / "templates" / "policies" / "access.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (root / ".attic" / "attic.json").write_text(
        json.dumps(
            {
                "schema_version": schema_version,
                "profile": "corp-attic",
                "created_at": "2026-12-17T00:00:00Z",
                "updated_at": "2026-12-17T00:00:00Z",
                "harnesses": harnesses,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    if include_index:
        (root / ".attic" / "index.md").write_text("# Attic Book Index\n", encoding="utf-8")
    if include_scripts:
        (root / ".attic" / "scripts").mkdir(parents=True, exist_ok=True)
        (root / ".attic" / "scripts" / "_common.py").write_text("# stub\n", encoding="utf-8")


class TestInspectAttic(unittest.TestCase):
    def test_canonical_states_constant(self):
        from scripts.inspect_attic import CANONICAL_STATES

        self.assertEqual(
            CANONICAL_STATES,
            (
                "NONE",
                "FOREIGN_WORKSPACE",
                "HEALTHY_ACTIVE",
                "HEALTHY_NEW_HARNESS",
                "PARTIAL_CORRUPTED",
                "INCOMPATIBLE_SCHEMA",
            ),
        )

    def test_classify_none_for_empty_and_nonexistent_dir(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = inspect_workspace(root, harness="codex")
            self.assertEqual(res["state"], "NONE")
            self.assertEqual(res["target"], root.resolve().as_posix())
            self.assertEqual(res["harness"], "codex")
            self.assertIsNone(res["schema_version"])
            self.assertEqual(res["registered_harnesses"], [])
            self.assertEqual(res["issues"], [])
            self.assertFalse(any(res["readiness"].values()))

            missing = root / "does-not-exist"
            res_missing = inspect_workspace(missing)
            self.assertEqual(res_missing["state"], "NONE")
            self.assertFalse(missing.exists())

    def test_classify_foreign_workspace_markers(self):
        from scripts.inspect_attic import inspect_workspace

        markers = ["AGENTS.md", "CLAUDE.md", ".cursorrules", ".windsurfrules", ".agents"]
        for marker in markers:
            with self.subTest(marker=marker), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target_marker = root / marker
                if marker == ".agents":
                    target_marker.mkdir()
                else:
                    target_marker.write_text("# foreign\n", encoding="utf-8")

                res = inspect_workspace(root)
                self.assertEqual(res["state"], "FOREIGN_WORKSPACE")
                self.assertTrue(any(marker in issue for issue in res["issues"]))

    def test_classify_healthy_active_and_new_harness_and_metrics(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, schema_version=1, harnesses=["codex"])
            (root / "knowledge" / "organization").mkdir(parents=True)
            (root / "knowledge" / "organization" / "team.md").write_text(
                "---\ntitle: Team\nkind: note\n---\n# Team\n",
                encoding="utf-8",
            )
            (root / "inbox").mkdir(parents=True)
            (root / "inbox" / "note.md").write_text("pending note\n", encoding="utf-8")
            (root / "experience").mkdir(parents=True)
            (root / "experience" / "tasks.md").write_text(
                "- [ ] [PROBE] Open probe\n- [x] Done task\n",
                encoding="utf-8",
            )
            # D3/O1 (adjudicated F5-A, packet h-adea16f97d7b): open_tasks
            # counts the AGENT book (open + in-flight); the DIAG book keeps
            # feeding open_probes ONLY — J-1 pin update, disclosed.
            (root / "tasks").mkdir(parents=True, exist_ok=True)
            (root / "tasks" / "agent.md").write_text(
                "# Agent Task Book\n\n"
                "- [ ] [agent @ 2026-12-20 10:00] First open task\n"
                "- [>] [agent @ 2026-12-20 10:05] In-flight task\n",
                encoding="utf-8",
            )

            active = inspect_workspace(root, harness="codex")
            self.assertEqual(active["state"], "HEALTHY_ACTIVE")
            self.assertEqual(active["schema_version"], 1)
            self.assertEqual(active["registered_harnesses"], ["codex"])
            self.assertEqual(
                active["readiness"],
                {
                    "instructions": True,
                    "boundaries": True,
                    "access": True,
                    "index": True,
                    "scripts": True,
                },
            )
            self.assertEqual(active["metrics"]["knowledge_count"], 1)
            self.assertEqual(active["metrics"]["inbox_count"], 1)
            self.assertEqual(active["metrics"]["open_tasks"], 2)
            self.assertEqual(active["metrics"]["open_probes"], 1)
            self.assertEqual(active["issues"], [])

            new_harness = inspect_workspace(root, harness="claude-code")
            self.assertEqual(new_harness["state"], "HEALTHY_NEW_HARNESS")

            no_harness = inspect_workspace(root, harness=None)
            self.assertEqual(no_harness["state"], "HEALTHY_ACTIVE")

    def test_classify_partial_corrupted_cases(self):
        from scripts.inspect_attic import inspect_workspace

        # 1. .attic/ without attic.json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")

        # 2. policies/boundaries.md without attic.json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "policies").mkdir()
            (root / "policies" / "boundaries.md").write_text("# Boundaries\n", encoding="utf-8")
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")

        # 3. Invalid JSON in attic.json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / ".attic" / "attic.json").write_text("{not-json", encoding="utf-8")
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")

        # 4. attic.json missing schema_version or not a dict
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / ".attic" / "attic.json").write_text("[]", encoding="utf-8")
            self.assertEqual(inspect_workspace(root)["state"], "PARTIAL_CORRUPTED")

            (root / ".attic" / "attic.json").write_text('{"profile": "corp-attic"}', encoding="utf-8")
            self.assertEqual(inspect_workspace(root)["state"], "PARTIAL_CORRUPTED")

        # 5. Missing AGENTS.md / invalid boundaries / invalid access / bad harnesses
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root)
            (root / "AGENTS.md").unlink()
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")
            self.assertFalse(res["readiness"]["instructions"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root)
            (root / "policies" / "boundaries.md").write_text(
                "Red-Zone Policy: bogus\n", encoding="utf-8"
            )
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")
            self.assertFalse(res["readiness"]["boundaries"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root)
            (root / "policies" / "access.md").write_text("no frontmatter\n", encoding="utf-8")
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")
            self.assertFalse(res["readiness"]["access"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses="codex")
            self.assertEqual(inspect_workspace(root)["state"], "PARTIAL_CORRUPTED")

            _write_minimal_healthy_attic(root, harnesses=["codex", 42])
            self.assertEqual(inspect_workspace(root)["state"], "PARTIAL_CORRUPTED")

    def test_classify_incompatible_schema_rejects_bool_and_out_of_range(self):
        from scripts.inspect_attic import inspect_workspace

        for bad_ver in (True, False, 0, -1, 2, 99, "1", None):
            with self.subTest(schema_version=bad_ver), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write_minimal_healthy_attic(root, schema_version=bad_ver)
                res = inspect_workspace(root)
                self.assertEqual(res["state"], "INCOMPATIBLE_SCHEMA")

    def test_inspect_performs_zero_filesystem_writes(self):
        from scripts.inspect_attic import inspect_workspace, main

        with tempfile.TemporaryDirectory() as tmp:
            empty_dir = Path(tmp) / "empty"
            empty_dir.mkdir()
            before_empty = _snapshot_tree(empty_dir)
            inspect_workspace(empty_dir)
            self.assertEqual(_snapshot_tree(empty_dir), before_empty)

            healthy_dir = Path(tmp) / "healthy"
            _write_minimal_healthy_attic(healthy_dir)
            before_healthy = _snapshot_tree(healthy_dir)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["--target", str(healthy_dir), "--harness", "codex", "--read-only", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(_snapshot_tree(healthy_dir), before_healthy)

    def test_inspect_cli_json_exit_codes(self):
        from scripts.inspect_attic import main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # NONE -> 0
            none_dir = root / "none"
            none_dir.mkdir()
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(none_dir), "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["state"], "NONE")

            # FOREIGN_WORKSPACE -> 1
            foreign_dir = root / "foreign"
            foreign_dir.mkdir()
            (foreign_dir / "CLAUDE.md").write_text("# claude\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(foreign_dir), "--json"])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["state"], "FOREIGN_WORKSPACE")

            # PARTIAL_CORRUPTED -> 1
            partial_dir = root / "partial"
            (partial_dir / ".attic").mkdir(parents=True)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(partial_dir), "--json"])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["state"], "PARTIAL_CORRUPTED")

            # INCOMPATIBLE_SCHEMA -> 2
            incompat_dir = root / "incompat"
            _write_minimal_healthy_attic(incompat_dir, schema_version=99)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(incompat_dir), "--json"])
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(out.getvalue())["state"], "INCOMPATIBLE_SCHEMA")

            # Missing target dir -> 2
            missing_dir = root / "nonexistent"
            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(["--target", str(missing_dir), "--json"])
            self.assertEqual(rc, 2)


class TestInitAttic(unittest.TestCase):
    def test_probe_host_environment_returns_safe_fields(self):
        from scripts.init_attic import probe_host_environment

        info = probe_host_environment()
        self.assertIn("os_system", info)
        self.assertIn("os_release", info)
        self.assertIn("machine", info)
        self.assertIn("python_version", info)
        self.assertIn("shell", info)
        self.assertIn("available_tools", info)
        self.assertIsInstance(info["available_tools"], list)
        self.assertEqual(info["available_tools"], sorted(info["available_tools"]))
        # Ensure shell is basename only, no path separators
        shell = str(info["shell"])
        self.assertNotIn("/", shell)
        self.assertNotIn("\\", shell)

    def test_init_refuses_foreign_workspace_unless_forced(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("# My Claude instructions\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# Existing AGENTS\n", encoding="utf-8")
            (root / ".agents").mkdir()

            refused = init_workspace(root, harness="claude-code", source_repo=REPO_ROOT)
            self.assertEqual(refused["status"], "REFUSED_FOREIGN_WORKSPACE")
            self.assertFalse((root / ".attic").exists())

            forced = init_workspace(
                root, harness="claude-code", force_foreign=True, source_repo=REPO_ROOT
            )
            self.assertEqual(forced["status"], "OK")
            self.assertEqual(forced["state_before"], "FOREIGN_WORKSPACE")
            self.assertEqual(forced["state_after"], "HEALTHY_ACTIVE")
            # Existing foreign files preserved untouched
            self.assertEqual(
                (root / "CLAUDE.md").read_text(encoding="utf-8"),
                "# My Claude instructions\n",
            )
            self.assertEqual(
                (root / "AGENTS.md").read_text(encoding="utf-8"),
                "# Existing AGENTS\n",
            )
            self.assertIn("AGENTS.md", forced["skipped_existing"])

    def test_init_refuses_incompatible_schema_unconditionally(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, schema_version=True)
            res = init_workspace(
                root, harness="codex", force_foreign=True, source_repo=REPO_ROOT
            )
            self.assertEqual(res["status"], "REFUSED_INCOMPATIBLE_SCHEMA")

            _write_minimal_healthy_attic(root, schema_version=99)
            res2 = init_workspace(
                root, harness="codex", force_foreign=True, source_repo=REPO_ROOT
            )
            self.assertEqual(res2["status"], "REFUSED_INCOMPATIBLE_SCHEMA")

    def test_init_full_workspace_structure_scripts_index_report_and_host_probe(self):
        from scripts._common import parse_frontmatter
        from scripts.check_privacy import main as privacy_main
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace-target"
            res = init_workspace(
                root,
                harness="codex",
                probe_host=True,
                source_repo=REPO_ROOT,
            )
            self.assertEqual(res["status"], "OK")
            self.assertEqual(res["state_before"], "NONE")
            self.assertEqual(res["state_after"], "HEALTHY_ACTIVE")

            expected_dirs = [
                "policies",
                "knowledge/organization",
                "knowledge/infrastructure",
                "knowledge/environment",
                "knowledge/conventions",
                "tools/scripts",
                "tools/utilities",
                "tools/drafts",
                "experience",
                "workflows",
                "inbox",
                "workspace",
                "archive/experience",
                "archive/inbox",
                ".attic/scripts",
                ".attic/skills",
                ".attic/reports",
                ".attic/runtime",
            ]
            for rel in expected_dirs:
                self.assertTrue((root / rel).is_dir(), f"missing directory: {rel}")

            self.assertTrue((root / ".gitignore").is_file())
            self.assertTrue((root / "AGENTS.md").is_file())
            self.assertTrue((root / "policies" / "boundaries.md").is_file())
            self.assertTrue((root / "policies" / "access.md").is_file())
            self.assertFalse((root / "reports").exists())
            self.assertTrue((root / ".attic" / "index.md").is_file())
            self.assertTrue((root / ".attic" / "scripts" / "inspect_attic.py").is_file())
            self.assertTrue((root / ".attic" / "scripts" / "init_attic.py").is_file())
            self.assertTrue((root / ".attic" / "scripts" / "_common.py").is_file())

            report_rel = res["report_path"]
            self.assertTrue(report_rel.startswith(".attic/reports/init-"))
            self.assertTrue((root / report_rel).is_file())
            report_json = json.loads((root / report_rel).read_text(encoding="utf-8"))
            self.assertEqual(report_json["schema_version"], 1)
            self.assertEqual(report_json["status"], "OK")

            attic_meta = json.loads((root / ".attic" / "attic.json").read_text(encoding="utf-8"))
            self.assertEqual(attic_meta["schema_version"], 1)
            self.assertEqual(attic_meta["profile"], "corp-attic")
            self.assertEqual(attic_meta["harnesses"], ["codex"])

            # Host profile validation
            hp = root / "knowledge" / "environment" / "host-profile.md"
            self.assertTrue(hp.is_file())
            meta, body = parse_frontmatter(hp.read_text(encoding="utf-8"))
            self.assertEqual(meta.get("kind"), "source-recipe")
            self.assertEqual(meta.get("source"), "local workstation probe")
            self.assertEqual(
                meta.get("refresh_tool"), ".attic/scripts/init_attic.py --probe-host"
            )
            self.assertIs(meta.get("read_only"), True)
            self.assertEqual(meta.get("ttl_days"), 30)
            self.assertEqual(meta.get("last_verified"), datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"))
            self.assertIn("Host Environment Profile", body)

            # Privacy check on generated host-profile.md
            p_out = io.StringIO()
            with redirect_stdout(p_out):
                prc = privacy_main(["--profile", "portable-export", "--path", str(hp), "--json"])
            self.assertEqual(prc, 0)
            self.assertEqual(json.loads(p_out.getvalue())["status"], "CLEAN")

            # Inspector confirms fully ready workspace
            inspected = inspect_workspace(root, harness="codex")
            self.assertEqual(inspected["state"], "HEALTHY_ACTIVE")
            self.assertTrue(all(inspected["readiness"].values()))
            self.assertEqual(inspected["metrics"]["knowledge_count"], 1)

    def test_init_copies_skills_folder_when_present_in_source_repo(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_repo = tmp_path / "mock_repo"
            (mock_repo / "templates").mkdir(parents=True)
            (mock_repo / "templates" / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
            (mock_repo / "templates" / "policies").mkdir(parents=True)
            (mock_repo / "templates" / "policies" / "boundaries.md").write_text(
                (REPO_ROOT / "templates" / "policies" / "boundaries.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (mock_repo / "templates" / "policies" / "access.md").write_text(
                (REPO_ROOT / "templates" / "policies" / "access.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (mock_repo / "scripts").mkdir(parents=True)
            (mock_repo / "scripts" / "_common.py").write_text(
                (REPO_ROOT / "scripts" / "_common.py").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (mock_repo / "skills" / "init-attic").mkdir(parents=True)
            (mock_repo / "skills" / "init-attic" / "SKILL.md").write_text(
                "---\nname: init-attic\n---\n", encoding="utf-8"
            )

            target = tmp_path / "target"
            res = init_workspace(target, harness="codex", source_repo=mock_repo)
            self.assertEqual(res["status"], "OK")
            self.assertTrue((target / ".attic" / "skills" / "init-attic" / "SKILL.md").is_file())

    def test_idempotent_reinit_second_harness_preserves_user_pages(self):
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = init_workspace(root, harness="codex", source_repo=REPO_ROOT)
            self.assertEqual(first["status"], "OK")

            first_attic = json.loads((root / ".attic" / "attic.json").read_text(encoding="utf-8"))
            created_at = first_attic["created_at"]

            # Customize existing template & add user knowledge page
            custom_agents = "# Custom AGENTS instructions\n"
            (root / "AGENTS.md").write_text(custom_agents, encoding="utf-8")
            custom_page = root / "knowledge" / "organization" / "org-notes.md"
            custom_page.write_text("# Org Notes\nUser content\n", encoding="utf-8")

            # New harness should inspect as HEALTHY_NEW_HARNESS before re-init
            pre = inspect_workspace(root, harness="claude-code")
            self.assertEqual(pre["state"], "HEALTHY_NEW_HARNESS")

            second = init_workspace(root, harness="claude-code", source_repo=REPO_ROOT)
            self.assertEqual(second["status"], "OK")
            self.assertEqual(second["state_before"], "HEALTHY_NEW_HARNESS")
            self.assertEqual(second["state_after"], "HEALTHY_ACTIVE")
            self.assertEqual((root / "AGENTS.md").read_text(encoding="utf-8"), custom_agents)
            self.assertEqual(custom_page.read_text(encoding="utf-8"), "# Org Notes\nUser content\n")
            self.assertIn("AGENTS.md", second["skipped_existing"])

            second_attic = json.loads((root / ".attic" / "attic.json").read_text(encoding="utf-8"))
            self.assertEqual(second_attic["created_at"], created_at)
            self.assertEqual(second_attic["harnesses"], ["claude-code", "codex"])

    def test_dry_run_creates_zero_files_or_directories(self):
        from scripts.init_attic import init_workspace, main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_target = root / "never-created"
            res = init_workspace(
                missing_target, harness="codex", dry_run=True, probe_host=True, source_repo=REPO_ROOT
            )
            self.assertEqual(res["status"], "DRY_RUN")
            self.assertEqual(res["state_before"], "NONE")
            self.assertTrue(len(res["planned_actions"]) > 0)
            self.assertFalse(missing_target.exists())

            existing_empty = root / "existing-empty"
            existing_empty.mkdir()
            snap_before = _snapshot_tree(existing_empty)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(existing_empty), "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "DRY_RUN")
            self.assertEqual(_snapshot_tree(existing_empty), snap_before)

    def test_init_cli_exit_codes_and_standalone_from_attic_scripts(self):
        from scripts.init_attic import main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # FOREIGN_WORKSPACE -> 1
            foreign = root / "foreign"
            foreign.mkdir()
            (foreign / "CLAUDE.md").write_text("# claude\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(foreign), "--json"])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["status"], "REFUSED_FOREIGN_WORKSPACE")

            # INCOMPATIBLE_SCHEMA -> 2
            incompat = root / "incompat"
            _write_minimal_healthy_attic(incompat, schema_version=2)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(incompat), "--json"])
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(out.getvalue())["status"], "REFUSED_INCOMPATIBLE_SCHEMA")

            # OK -> 0 via subprocess and standalone .attic/scripts/init_attic.py --probe-host
            target = root / "ws"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "init_attic.py"),
                    "--target",
                    str(target),
                    "--harness",
                    "codex",
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "OK")

            # Run copied .attic/scripts/init_attic.py --probe-host directly
            proc2 = subprocess.run(
                [
                    sys.executable,
                    str(target / ".attic" / "scripts" / "init_attic.py"),
                    "--target",
                    str(target),
                    "--harness",
                    "codex",
                    "--probe-host",
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            self.assertEqual(json.loads(proc2.stdout)["status"], "OK")
            self.assertTrue((target / "knowledge" / "environment" / "host-profile.md").is_file())

    def test_missing_templates_fails_closed_except_in_place_self_refresh(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Explicit source_repo without templates/ fails closed even on HEALTHY_ACTIVE target
            healthy = root / "healthy"
            _write_minimal_healthy_attic(healthy)
            bad_source = root / "bad_source"
            bad_source.mkdir()
            res = init_workspace(healthy, harness="codex", source_repo=bad_source)
            self.assertEqual(res["status"], "ERROR")
            self.assertEqual(res["rc"], 2)

            # 2. Workspace A's .attic/scripts/init_attic.py against foreign workspace B with AGENTS.md
            ws_a = root / "ws_a"
            init_res = init_workspace(ws_a, harness="codex", source_repo=REPO_ROOT)
            self.assertEqual(init_res["status"], "OK")

            ws_b = root / "ws_b"
            ws_b.mkdir()
            (ws_b / "AGENTS.md").write_text("# Foreign AGENTS\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ws_a / ".attic" / "scripts" / "init_attic.py"),
                    "--target",
                    str(ws_b),
                    "--force-foreign",
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "ERROR")

    def test_reinit_partial_corrupted_surfaces_unresolved_issues_in_report_warnings(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root)
            # Break policies/boundaries.md; init_workspace preserves it untouched
            broken_boundaries = "Red-Zone Policy: bogus\n"
            (root / "policies" / "boundaries.md").write_text(broken_boundaries, encoding="utf-8")

            res = init_workspace(root, harness="codex", source_repo=REPO_ROOT)
            # W5 #3: post-init PARTIAL_CORRUPTED never claims unconditional OK
            self.assertEqual(res["status"], "INCOMPLETE_INIT")
            self.assertEqual(res["rc"], 1)
            self.assertEqual(res["state_before"], "PARTIAL_CORRUPTED")
            self.assertEqual(res["state_after"], "PARTIAL_CORRUPTED")
            self.assertEqual(
                (root / "policies" / "boundaries.md").read_text(encoding="utf-8"),
                broken_boundaries,
            )

            report = json.loads((root / res["report_path"]).read_text(encoding="utf-8"))
            self.assertTrue(report["warnings"])
            self.assertTrue(any("boundaries.md" in w for w in report["warnings"]))


class TestAccessProfilesInit(unittest.TestCase):
    """init-attic --access-profile wiring (backlog §2; routed 2026-12-18)."""

    def _init(self, root: Path, **kwargs) -> dict:
        from scripts.init_attic import init_workspace

        res = init_workspace(root, harness="codex", source_repo=REPO_ROOT, **kwargs)
        self.assertEqual(res["status"], "OK", res)
        return res

    def test_default_deploys_corp_strict(self):
        from scripts.check_access import get_access_profile, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init(root)
            access = root / "policies" / "access.md"
            self.assertTrue(access.is_file())
            text = access.read_text(encoding="utf-8")
            self.assertIn("access_profile: corp-strict", text)
            policy = parse_access_policy(access)
            self.assertIsNone(policy.parse_error)
            strict = get_access_profile("corp-strict")
            self.assertEqual(policy.allowed_harnesses, strict["allowed_harnesses"])
            self.assertEqual(policy.allowed_models, strict["allowed_models"])
            self.assertEqual(policy.unknown_model_policy, "deny")
            self.assertEqual(policy.allowed_endpoints, strict["allowed_endpoints"])
            self.assertEqual(policy.git_remote_policy, "forbid")
            self.assertEqual(policy.allowed_git_remotes, [])

    def test_corp_managed_profile_deployed_on_selection(self):
        from scripts.check_access import get_access_profile, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init(root, access_profile="corp-managed")
            access = root / "policies" / "access.md"
            text = access.read_text(encoding="utf-8")
            self.assertIn("access_profile: corp-managed", text)
            policy = parse_access_policy(access)
            self.assertIsNone(policy.parse_error)
            managed = get_access_profile("corp-managed")
            strict = get_access_profile("corp-strict")
            self.assertEqual(policy.unknown_model_policy, "deny")
            self.assertEqual(policy.allowed_harnesses, managed["allowed_harnesses"])
            self.assertEqual(policy.allowed_models, managed["allowed_models"])
            self.assertEqual(policy.allowed_endpoints, managed["allowed_endpoints"])
            self.assertEqual(policy.allowed_harnesses, strict["allowed_harnesses"])
            self.assertEqual(policy.allowed_endpoints, strict["allowed_endpoints"])
            self.assertEqual(policy.git_remote_policy, "allowlist")
            self.assertEqual(policy.allowed_git_remotes, [])

    def test_unknown_profile_fails_closed(self):
        from scripts.init_attic import init_workspace, main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = init_workspace(
                root, harness="codex", source_repo=REPO_ROOT, access_profile="corp-loose"
            )
            self.assertEqual(res["status"], "ERROR")
            self.assertEqual(res["rc"], 2)
            self.assertIn("corp-loose", str(res.get("error", "")))
            self.assertFalse((root / "policies" / "access.md").exists())

            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    main(["--target", str(root), "--access-profile", "corp-loose"])
            self.assertEqual(ctx.exception.code, 2)

    def test_reinit_never_overwrites_existing_access_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init(root)
            customized = (
                "---\n"
                "allowed_harnesses: [codex]\n"
                "allowed_models: [local/*]\n"
                "unknown_model_policy: deny\n"
                "allowed_endpoints: []\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n"
                "# user customization\n"
            )
            (root / "policies" / "access.md").write_text(customized, encoding="utf-8")
            self._init(root, access_profile="corp-managed")
            self.assertEqual(
                (root / "policies" / "access.md").read_text(encoding="utf-8"), customized
            )


class TestInspectToolIntegrityMetrics(unittest.TestCase):
    """Backlog item 6: inspect_attic metrics surface tool-card integrity state."""

    def test_unverified_and_invalid_tool_card_counts_in_metrics(self):
        import hashlib

        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, schema_version=1, harnesses=["codex"])

            # Catalog-verified tool whose card hash diverges from disk -> 1 unverified.
            (root / "tools" / "scripts").mkdir(parents=True, exist_ok=True)
            (root / "tools" / "scripts" / "list_depts.py").write_text(
                '"""List zephyrshelf units."""\n', encoding="utf-8"
            )
            stale = hashlib.sha256(b"an older version\n").hexdigest()
            (root / "tools" / "scripts" / "list_depts.meta.json").write_text(
                json.dumps({"name": "list-depts", "status": "verified", "sha256": stale}) + "\n",
                encoding="utf-8",
            )
            # A schema-malformed card on a second catalog tool -> 1 invalid.
            (root / "tools" / "scripts" / "audit_net.py").write_text(
                '"""Check quarknet routes."""\n', encoding="utf-8"
            )
            (root / "tools" / "scripts" / "audit_net.meta.json").write_text(
                json.dumps({"name": "audit-net", "status": "banana"}) + "\n", encoding="utf-8"
            )
            (root / "tools" / "catalog.md").write_text(
                "# Tools Catalog\n\n"
                "| Name | Path | Purpose | Safety | Status |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| list-depts | `tools/scripts/list_depts.py` | List zephyrshelf units | read-only | verified |\n"
                "| audit-net | `tools/scripts/audit_net.py` | Check quarknet routes | read-only | verified |\n",
                encoding="utf-8",
            )

            result = inspect_workspace(root, harness="codex")
            self.assertEqual(result["state"], "HEALTHY_ACTIVE")
            self.assertEqual(result["metrics"]["unverified_tools"], 1)
            self.assertEqual(result["metrics"]["invalid_tool_cards"], 1)
            # Integrity findings are surfaced honestly as issues, never crash.
            self.assertTrue(
                any("unverified_modified" in issue for issue in result["issues"]),
                result["issues"],
            )
            self.assertTrue(
                any("invalid tool card" in issue for issue in result["issues"]),
                result["issues"],
            )


# ==============================================================================
# v1.2 §E (s5, packet h-30c5306e66fd + ruling h-02d786ad7b58): personalization —
# size-bounded (120 lines/page ~6 KB; 360 total ~18 KB ≈ 3 pages, annotation 4),
# ALWAYS consulted (joint Orient preload, annotation 5), ethics-gated
# (explicit-user-instruction-only write gate + PRIVATE_PII first at the door),
# gitignored local-only, hive-push excluded (s4 prefix — pinned end-to-end here).
#
# Fixture discipline (s3/s4 lessons applied from the start):
# - every private-form literal is SPLIT at its detection adjacency (the product
#   gate scans this source — construction, assertions AND comments);
# - zero-mutation refusals are verified with a CONTENT fingerprint (the mandated
#   @workspace_lock cycles the lockfile inside every mutator call, so the module's
#   shared mtime snapshot would flag transient lock runtime as a mutation).
# ==============================================================================


def _content_snapshot(root: Path) -> dict[str, tuple[str, int, str]]:
    """Content fingerprint: (size, sha256-16) per file; bare dir markers."""
    if not root.exists():
        return {}
    snap: dict[str, tuple[str, int, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for d in dirnames:
            p = Path(dirpath) / d
            snap[p.relative_to(root).as_posix() + "/"] = ("dir", 0, "")
        for f in sorted(filenames):
            p = Path(dirpath) / f
            data = p.read_bytes()
            snap[p.relative_to(root).as_posix()] = (
                "file",
                len(data),
                hashlib.sha256(data).hexdigest()[:16],
            )
    return snap


def _pref_page(n_body_lines: int, last_verified: str | None = "2026-12-01") -> str:
    """Build a knowledge-like personalization page (frontmatter + body lines)."""
    head = "---\nkind: personalization\n"
    if last_verified is not None:
        head += f"last_verified: {last_verified}\n"
    head += "---\n"
    body = "\n".join(f"- preference line {i}" for i in range(n_body_lines))
    return head + body + "\n"


class TestPersonalizationScaffold(unittest.TestCase):
    """§5.1: init scaffolds the section, seeds, archive dir, gitignore exclusion;
    the SANCTIONED boundaries mapping (ruling h-02d786ad7b58) keeps audits clean."""

    def _attic(self) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="s5-attic-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        return root

    def test_init_scaffolds_personalization_section(self):
        root = self._attic()
        self.assertTrue((root / "personalization" / "README.md").is_file(), "README seed missing")
        self.assertTrue((root / "personalization" / "preferences.md").is_file(), "starter seed missing")
        self.assertTrue((root / "personalization" / "archive").is_dir(), "archive dir missing")
        gitignore = (root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("personalization/", gitignore, "section must never enter git")

    def test_seeds_carry_knowledge_like_conventions(self):
        root = self._attic()
        from scripts._common import parse_frontmatter

        text = (root / "personalization" / "preferences.md").read_text(encoding="utf-8")
        meta, _body = parse_frontmatter(text)
        self.assertEqual(meta.get("kind"), "personalization")
        self.assertRegex(str(meta.get("last_verified")), r"^\d{4}-\d{2}-\d{2}$")
        readme = (root / "personalization" / "README.md").read_text(encoding="utf-8")
        for needle in ("communication style", "standing instructions", "tools", "recipes"):
            self.assertIn(needle.lower(), readme.lower(), f"taxonomy term missing: {needle}")
        self.assertIn("120", readme, "budget numbers must be documented in the guide")
        self.assertIn("360", readme)

    def test_boundaries_map_personalization_yellow_and_audit_clean(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        root = self._attic()
        spec = parse_boundaries(REPO_ROOT / "templates" / "policies" / "boundaries.md")
        self.assertEqual(classify_path("personalization/preferences.md", spec), "yellow")
        self.assertEqual(classify_path("personalization/archive/2026-12.md", spec), "yellow")
        proc = subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "scripts" / "check_boundaries.py"),
                "--root", str(root), "--audit-tree", "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload.get("status"), "CLEAN")
        self.assertEqual(payload.get("black_files"), [])


class TestPersonalizationPreload(unittest.TestCase):
    """§5.3 (annotation 5): the joint Orient preload is completed ADDITIVELY —
    s3 wording (agent tasks + Write-Policy state) stays intact verbatim."""

    def test_templates_agents_orient_preload_additive(self):
        text = (REPO_ROOT / "templates" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("personalization", text)
        # Joint read: personalization joins the s3 preload in the SAME Orient step.
        orient = text.split("### 2. Recall")[0]
        self.assertIn("personalization", orient, "preload must live in the Orient step")
        self.assertIn("tasks/agent.md", orient, "s3 agent-tasks preload must stay intact")
        self.assertIn("policies/work.md", orient, "s3 Write-Policy preload must stay intact")

    def test_ground_attic_skill_encodes_preload(self):
        text = (REPO_ROOT / "skills" / "ground-attic" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("personalization", text)
        self.assertIn("pref_ledger.py list", text, "read-only budget state command")
        self.assertIn("tasks/agent.md", text, "s3 preload intact")


class TestPersonalizationWriteGate(unittest.TestCase):
    """§5.4: updates ONLY on explicit user instruction — dedicated
    --personalization flag (env deliberately insufficient, user-book pattern),
    every sanctioned write logged, PRIVATE_PII refused FIRST at the door."""

    def _attic(self) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="s5-gate-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        return root

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        from scripts.pref_ledger import main

        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(argv)
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    def test_set_without_flag_refused_zero_writes(self):
        root = self._attic()
        before = _content_snapshot(root)
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                ["set", "--root", str(root), "--page", "style",
                 "--text", "- prefers concise answers\n", "--json"]
            )
        self.assertEqual(rc, 1, out + err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "REFUSED_WRITE_POLICY")
        self.assertIn("--personalization", payload["reason"])
        self.assertEqual(before, _content_snapshot(root), "refusal must perform zero writes")

    def test_env_override_insufficient_for_personalization(self):
        # The s3 user-book pattern extends: the env NEVER authorizes
        # personalization writes (explicit user instruction only).
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            rc, out, _ = self._run(
                ["set", "--root", str(root), "--page", "style",
                 "--text", "- prefers concise answers\n", "--json"]
            )
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")

    def test_set_with_flag_ok_and_logged(self):
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                ["set", "--root", str(root), "--page", "style",
                 "--text", "- prefers concise answers\n", "--personalization", "--json"]
            )
        self.assertEqual(rc, 0, out + err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["write_policy"], "deny")
        self.assertTrue(payload["write_override"])
        self.assertEqual(payload["write_authorization"], "flag")
        self.assertTrue((root / "personalization" / "style.md").is_file())
        rc2, out2, _ = self._run(["list", "--root", str(root), "--json"])
        pages = [p["name"] for p in json.loads(out2)["pages"]]
        self.assertIn("style", pages)

    def test_private_pii_refused_first_at_the_door(self):
        root = self._attic()
        # Split-concatenated PRIVATE_PII fixture (detection adjacency broken).
        pii_text = "адрес: ул. " + "Центр" + "альная, д. " + "7, кв. " + "12\n"
        before = _content_snapshot(root)
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                ["set", "--root", str(root), "--page", "style",
                 "--text", pii_text, "--personalization", "--json"]
            )
        self.assertEqual(rc, 1, out + err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "PRIVACY_REFUSAL")
        self.assertEqual(before, _content_snapshot(root), "door refusal: zero writes")


class TestPersonalizationBudget(unittest.TestCase):
    """§5.2 (annotation 4, operator-binding): 120 lines/page (~6 KB), 360 total
    (~18 KB ≈ 3 pages). Line counting = len(text.splitlines()) of the whole
    file (frontmatter included) — semantics documented in code + report §7."""

    def _attic(self) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="s5-budget-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        return root

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        from scripts.pref_ledger import main

        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(argv)
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    def _set_page(self, root: Path, page: str, n_lines: int) -> tuple[int, dict]:
        rc, out, _ = self._run(
            ["set", "--root", str(root), "--page", page,
             "--text", _pref_page(n_lines), "--personalization", "--json"]
        )
        return rc, (json.loads(out) if out.strip() else {})

    def test_page_cap_boundary_exactly_120_passes_121_refuses(self):
        root = self._attic()
        # Page total = 4 frontmatter lines + body lines.
        rc, payload = self._set_page(root, "style", 116)  # 120 total
        self.assertEqual(rc, 0, payload)
        self.assertEqual(payload["lines"], 120)
        rc2, payload2 = self._set_page(root, "instructions", 117)  # 121 total
        self.assertEqual(rc2, 1, payload2)
        self.assertEqual(payload2["status"], "BUDGET_EXCEEDED")
        self.assertEqual(payload2["cap"], "page")
        self.assertEqual(payload2["limit"], 120)
        # A single over-cap page is trimmed/consolidated (compact fixes SECTION
        # overflow; page-cap refusals name the trim remedy instead).
        self.assertIn("trim", payload2["reason"].lower())

    def test_total_cap_boundary_dynamic_from_list(self):
        root = self._attic()
        rc, out, _ = self._run(["list", "--root", str(root), "--json"])
        self.assertEqual(rc, 0, out)
        listing = json.loads(out)
        self.assertEqual(listing["caps"], {"page": 120, "section": 360})
        # Stay under BOTH caps while driving the total to exactly 360:
        # two at-cap pages, then a final page sized to the remaining room.
        rc1, payload1 = self._set_page(root, "style", 116)  # 120-line page
        self.assertEqual(rc1, 0, payload1)
        rc2, payload2 = self._set_page(root, "instructions", 116)  # 120-line page
        self.assertEqual(rc2, 0, payload2)
        rc3, out3, _ = self._run(["list", "--root", str(root), "--json"])
        total = json.loads(out3)["section_total"]
        room = 360 - total  # remaining lines; the final page sits exactly at 360
        self.assertGreaterEqual(room, 5)
        self.assertLessEqual(room, 120)  # seed + 2x120 keeps room within the page cap
        rc4, payload4 = self._set_page(root, "tools", room - 4)  # page total == room
        self.assertEqual(rc4, 0, payload4)
        rc5, out5, _ = self._run(["list", "--root", str(root), "--json"])
        self.assertEqual(json.loads(out5)["section_total"], 360)
        # One line over the section cap -> refusal naming the cap + remedy.
        rc6, payload6 = self._set_page(root, "extra", 1)  # 5-line page -> 365 total
        self.assertEqual(rc6, 1, payload6)
        self.assertEqual(payload6["status"], "BUDGET_EXCEEDED")
        self.assertEqual(payload6["cap"], "section")
        self.assertEqual(payload6["limit"], 360)
        self.assertIn("compact", payload6["reason"])  # section overflow remedy: compact

    def test_list_is_free_and_reports_budget_state(self):
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, _ = self._run(["list", "--root", str(root), "--json"])
        self.assertEqual(rc, 0, out)
        payload = json.loads(out)
        names = [p["name"] for p in payload["pages"]]
        self.assertIn("preferences", names)
        self.assertNotIn("README", names, "README is structural, not a preference page")
        self.assertNotIn("archive", names)
        self.assertTrue(payload["within_budget"])
        for page in payload["pages"]:
            self.assertIn("lines", page)


class TestPersonalizationCompaction(unittest.TestCase):
    """§5.2 overflow → s3 §3.5 mechanism family: oldest-first into
    personalization/archive/<YYYY-MM>.md (timestamped chunks, verbatim page
    text, never destructive), gated like every write."""

    def _attic(self) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="s5-compact-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        return root

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        from scripts.pref_ledger import main

        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(argv)
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    def _write_page(self, root: Path, name: str, last_verified: str, body_lines: int) -> str:
        text = _pref_page(body_lines, last_verified=last_verified)
        (root / "personalization" / f"{name}.md").write_text(text, encoding="utf-8")
        return text

    def test_compact_requires_flag_and_is_honest_noop_within_budget(self):
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, _ = self._run(["compact", "--root", str(root), "--json"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        rc2, out2, _ = self._run(["compact", "--root", str(root), "--personalization", "--json"])
        self.assertEqual(rc2, 0, out2)
        payload = json.loads(out2)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["archived"], 0, "within budget: honest no-op")
        self.assertTrue((root / "personalization" / "preferences.md").is_file())

    def test_compact_archives_oldest_first_byte_equal_never_destructive(self):
        root = self._attic()
        oldest = self._write_page(root, "style", "2026-10-01", 116)       # 120 total
        self._write_page(root, "instructions", "2026-11-01", 116)
        self._write_page(root, "tools", "2026-12-01", 116)
        rc, out, _ = self._run(["list", "--root", str(root), "--json"])
        self.assertGreater(json.loads(out)["section_total"], 360, "fixture must overflow")
        rc2, out2, err2 = self._run(["compact", "--root", str(root), "--personalization", "--json"])
        self.assertEqual(rc2, 0, out2 + err2)
        payload = json.loads(out2)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["archived_pages"], ["style"], "oldest-first, minimal set")
        archive_rel = payload["archive_path"]
        self.assertTrue(archive_rel.startswith("personalization/archive/"), archive_rel)
        self.assertTrue(archive_rel.endswith(".md"))
        archive = root / archive_rel
        self.assertTrue(archive.is_file())
        archive_text = archive.read_text(encoding="utf-8")
        self.assertIn(oldest, archive_text, "byte-equality: verbatim page text in the archive")
        self.assertFalse((root / "personalization" / "style.md").exists(), "archived page leaves live")
        self.assertTrue((root / "personalization" / "README.md").is_file(), "README never archives")
        self.assertTrue((root / "personalization" / "instructions.md").is_file())
        rc3, out3, _ = self._run(["list", "--root", str(root), "--json"])
        self.assertLessEqual(json.loads(out3)["section_total"], 360, "post-compact total fits")

    def test_compact_append_only_second_round(self):
        root = self._attic()
        self._write_page(root, "style", "2026-10-01", 116)
        self._write_page(root, "instructions", "2026-11-01", 116)
        self._write_page(root, "tools", "2026-12-01", 116)
        rc1, out1, _ = self._run(["compact", "--root", str(root), "--personalization", "--json"])
        self.assertEqual(rc1, 0, out1)
        archive = root / json.loads(out1)["archive_path"]
        first_text = archive.read_text(encoding="utf-8")
        # Re-add an even-older page -> next compact appends to the SAME monthly file.
        self._write_page(root, "style", "2026-09-01", 116)
        rc2, out2, _ = self._run(["compact", "--root", str(root), "--personalization", "--json"])
        self.assertEqual(rc2, 0, out2)
        second_payload = json.loads(out2)
        self.assertEqual(second_payload["archived_pages"], ["style"])
        self.assertEqual(root / second_payload["archive_path"], archive, "same month: one file")
        second_text = archive.read_text(encoding="utf-8")
        self.assertTrue(second_text.startswith(first_text.rstrip("\n")), "append-only: prior chunk verbatim")

    def test_compact_refuses_to_empty_section_on_pathological_page(self):
        # MINOR-1 rework pin (guardian h-c12dc9c039aa / ruling attempt 1):
        # a section whose minimal archive set would EMPTY the live section
        # must refuse BUDGET_UNRESOLVED BEFORE any write — never silently
        # empty (the documented fail-closed posture).
        root = self._attic()
        # Simulate a hand-kept section holding ONE pathological over-cap page.
        (root / "personalization" / "preferences.md").unlink()
        self._write_page(root, "style", "2026-10-01", 496)  # 500 total lines
        before = _content_snapshot(root)
        rc, out, err = self._run(
            ["compact", "--root", str(root), "--personalization", "--json"]
        )
        self.assertEqual(rc, 1, out + err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "BUDGET_UNRESOLVED")
        self.assertTrue(
            (root / "personalization" / "style.md").is_file(),
            "refusal, not emptying: the live page survives",
        )
        archive_dir = root / "personalization" / "archive"
        self.assertFalse(
            any(archive_dir.glob("*.md")) if archive_dir.is_dir() else False,
            "archive untouched by the refusal",
        )
        self.assertEqual(before, _content_snapshot(root), "zero mutations on refusal")

    def test_compact_refuses_when_archiving_would_still_leave_over_cap_total(self):
        # The guard's exhaustion path: the NEWEST page alone exceeds the cap,
        # so archiving the healthy older pages cannot fit the total — refuse
        # (zero mutations) instead of emptying the section around the bad page.
        root = self._attic()
        (root / "personalization" / "preferences.md").unlink()
        self._write_page(root, "style", "2026-10-01", 116)  # 120 lines (healthy, older)
        self._write_page(root, "tools", "2026-12-01", 496)  # 500 lines (newest, over cap)
        before = _content_snapshot(root)
        rc, out, err = self._run(
            ["compact", "--root", str(root), "--personalization", "--json"]
        )
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "BUDGET_UNRESOLVED")
        self.assertEqual(before, _content_snapshot(root), "zero mutations on refusal")
        rc2, out2, _ = self._run(["list", "--root", str(root), "--json"])
        names = sorted(p["name"] for p in json.loads(out2)["pages"])
        self.assertEqual(names, ["style", "tools"], "both live pages survive the refusal")


class TestPersonalizationPushExclusion(unittest.TestCase):
    """§5.4 / s4 prefix: personalization content NEVER leaves under hive-push —
    the end-to-end pin on the REAL scaffolded section (s4 pinned the hand-built
    tree; this pins the deployed seeds through the actual CLI)."""

    def test_hive_push_refuses_personalization_end_to_end(self):
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="s5-push-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        proc = subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"),
                "--profile", "hive-push", "--root", str(root),
                "--path", "personalization", "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "REFUSED_PUSH_SCOPE")
        excluded = payload["excluded_paths"]
        self.assertIn("personalization/README.md", excluded)
        self.assertIn("personalization/preferences.md", excluded)
        self.assertIn("personalization", payload["push_exclusions"])


class TestStructuralDriftInventory(unittest.TestCase):
    """v1.3 Wave B / B2-U2 F6 (packet h-fe9300062ed3): read-only structural
    drift inventory in ``inspect_attic``.

    The inventory surfaces what the code-only update surface never sees:
    missing structural files (policies + books), missing .gitignore
    exclusion lines, the write-policy gate state (including the inactive
    reason), the ump-ordering exposure (bare wildcard in access.md), and —
    best-effort — the deployed code vs source package comparison.
    Contract: lock-free, best-effort, NEVER raises on corrupt state (R5);
    ``inspect_workspace`` carries it as ``structural_drift``; verdicts stay
    in ``update_attic check`` (``migration_drift``).
    """

    MIGRATION_COMPONENTS = (
        "policies/work.md",
        "policies/privacy.md",
        "tasks/agent.md",
        "tasks/user.md",
        "personalization/README.md",
        "personalization/preferences.md",
    )

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.target = self.base / "attic"
        res = init_workspace(self.target, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        # old-install simulation (recon method): structural files missing,
        # .gitignore without the local-state exclusions
        for rel in self.MIGRATION_COMPONENTS:
            (self.target / rel).unlink(missing_ok=True)
        (self.target / ".gitignore").write_text(
            "# old-version .gitignore (pre local-state exclusions)\n"
            "OLD-INSTALL-GITIGNORE-MARKER\n"
            ".env\n"
            "__pycache__/\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _inventory(self, **kwargs):
        from scripts.inspect_attic import structural_drift_inventory

        return structural_drift_inventory(self.target, **kwargs)

    def test_inventory_reports_missing_components_and_gitignore_lines(self) -> None:
        inv = self._inventory()
        self.assertEqual(set(inv["missing_components"]), set(self.MIGRATION_COMPONENTS))
        self.assertEqual(inv["intent_declared"], [])
        for want in ("tasks/", "personalization/", "workspace/", ".attic/runtime/"):
            self.assertIn(want, inv["gitignore_missing_lines"])
        # the already-present exclusion lines are NOT reported missing
        self.assertNotIn(".env", inv["gitignore_missing_lines"])
        self.assertNotIn("__pycache__/", inv["gitignore_missing_lines"])

    def test_inventory_reflects_intent_declarations(self) -> None:
        (self.target / "policies" / "migration-intent.json").write_text(
            json.dumps({"components": {"tasks/user.md": "intentionally-absent"}}),
            encoding="utf-8",
        )
        inv = self._inventory()
        self.assertEqual(inv["intent_declared"], ["tasks/user.md"])
        # intent does not materialize files — the component stays missing
        self.assertIn("tasks/user.md", inv["missing_components"])

    def test_inventory_write_policy_gate_states(self) -> None:
        inv = self._inventory()
        self.assertEqual(inv["write_policy"]["state"], "inactive")
        self.assertIn("work.md", inv["write_policy"]["reason"])
        # deny via the deployed template default (deny-default)
        work_md = self.target / "policies" / "work.md"
        work_md.write_text(
            (REPO_ROOT / "templates" / "policies" / "work.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        inv2 = self._inventory()
        self.assertEqual(inv2["write_policy"]["state"], "deny")
        # directive-less / malformed file fails closed to a legible state
        work_md.write_text("# {{{ no directive block here\n", encoding="utf-8")
        inv3 = self._inventory()
        self.assertEqual(inv3["write_policy"]["state"], "invalid")

    def test_inventory_ump_exposure_is_data_only(self) -> None:
        inv = self._inventory()
        # deployed corp-strict default: explicit models, no wildcard
        self.assertFalse(inv["ump_exposure"]["wildcard_present"])
        # legacy wildcard fixture: exposure surfaced (data only, no verdict)
        (self.target / "policies" / "access.md").write_text(
            '---\n'
            'allowed_harnesses: ["*"]\n'
            'allowed_models: ["*"]\n'
            'unknown_model_policy: warn\n'
            'git_remote_policy: forbid\n'
            'allowed_git_remotes: []\n'
            '---\n',
            encoding="utf-8",
        )
        inv2 = self._inventory()
        self.assertTrue(inv2["ump_exposure"]["wildcard_present"])
        self.assertIn("unknown_model_policy", inv2["ump_exposure"]["note"])

    def test_inventory_code_vs_source_is_optional_and_best_effort(self) -> None:
        inv = self._inventory()
        self.assertFalse(inv["code_vs_source"]["compared"])
        inv2 = self._inventory(source_repo=REPO_ROOT)
        self.assertTrue(inv2["code_vs_source"]["compared"])
        # the fixture workspace was initialized from this very repo: no drift
        self.assertEqual(inv2["code_vs_source"]["drifted"], [])

    def test_inventory_is_read_only_and_lock_free(self) -> None:
        lock = self.target / ".attic" / "runtime" / "attic.lock"
        if lock.exists():
            lock.unlink()
        before = _snapshot_tree(self.target)
        self._inventory()
        self._inventory(source_repo=REPO_ROOT)
        self.assertEqual(_snapshot_tree(self.target), before)
        self.assertFalse(lock.exists())  # inventory NEVER acquires the lock

    def test_inventory_never_raises_on_corrupt_state(self) -> None:
        # corrupt everything the inventory touches (R5: best-effort, no raise)
        (self.target / "policies" / "access.md").write_text("not a policy {{{\n", encoding="utf-8")
        (self.target / "policies" / "boundaries.md").write_text("---\n: : :\n---\n", encoding="utf-8")
        (self.target / ".attic" / "attic.json").write_text("{garbage", encoding="utf-8")
        (self.target / "policies" / "work.md").write_text("# {{{\n", encoding="utf-8")
        try:
            inv = self._inventory(source_repo=self.base / "no-such-source")
        except Exception as exc:  # noqa: BLE001 — the pin IS "no raise"
            self.fail(f"structural_drift_inventory raised on corrupt state: {exc!r}")
        self.assertIsInstance(inv, dict)
        self.assertIn("missing_components", inv)
        # missing root directory: still no raise
        try:
            from scripts.inspect_attic import structural_drift_inventory

            inv2 = structural_drift_inventory(self.base / "nowhere")
        except Exception as exc:  # noqa: BLE001
            self.fail(f"structural_drift_inventory raised on missing root: {exc!r}")
        self.assertIsInstance(inv2, dict)

    def test_inspect_workspace_and_cli_carry_structural_drift(self) -> None:
        from scripts.inspect_attic import inspect_workspace

        res = inspect_workspace(self.target)
        self.assertIn("structural_drift", res)
        self.assertEqual(
            set(res["structural_drift"]["missing_components"]),
            set(self.MIGRATION_COMPONENTS),
        )
        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "inspect_attic.py"),
             "--target", str(self.target), "--read-only", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIn("structural_drift", payload)
        self.assertIn("policies/work.md", payload["structural_drift"]["missing_components"])


class TestInitPreservationAndConcurrency(unittest.TestCase):
    """v1.3 Wave B / B2-U2 F5 + JC3 (packet h-fe9300062ed3).

    F5: re-init semantics stay CORRECT as documented — preserve-old (existing
    files, including Red files, are never edited in place) and reseed missing
    pages. The drift fix is visibility (inventory) + repair (migration), NOT
    a changed init contract; re-init is NOT an overwrite surface.

    JC3: the re-init mutation phase is serialized under the workspace lock
    (bare-root first-init passes through when ``.attic`` is absent — the
    decorator's documented contract) and the Write-Policy gate re-check runs
    INSIDE the lock (closes the gate-TOCTOU, concurrent-mutators and
    concurrent-inits races). Library callers without ``write_confirm`` keep
    the backward-compatible contract (gate stays CLI-side).
    """

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.target = self.base / "attic"
        res = init_workspace(self.target, harness="codex")
        self.assertEqual(res["status"], "OK", res)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _deploy_deny_work_policy(self) -> None:
        work_md = self.target / "policies" / "work.md"
        work_md.write_text(
            (REPO_ROOT / "templates" / "policies" / "work.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    def _content_snapshot(self) -> dict[str, object]:
        """Content-hash snapshot (zero-mutation pins).

        Content-based, NOT mtime-based: the JC3 lock file is created and
        unlinked inside ``.attic/runtime/`` during a locked phase, which
        churns directory mtimes without any content mutation — the mtime
        snapshot helper would flag that churn as a change.
        """
        snap: dict[str, object] = {}
        for p in sorted(self.target.rglob("*")):
            rel = p.relative_to(self.target).as_posix()
            if p.is_file():
                snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
            else:
                snap[rel + "/"] = "dir"
        return snap

    # -- F5: preserve-old re-init contract (regression pins) -----------------

    def test_reinit_preserves_existing_files_and_reseeds_missing(self) -> None:
        from scripts.init_attic import init_workspace

        agents_before = (self.target / "AGENTS.md").read_text(encoding="utf-8")
        access_before = (self.target / "policies" / "access.md").read_text(encoding="utf-8")
        gitignore_text = "# old-version .gitignore\nOLD-INSTALL-GITIGNORE-MARKER\n"
        (self.target / ".gitignore").write_text(gitignore_text, encoding="utf-8")
        stripped = (
            "tasks/agent.md", "personalization/preferences.md", "policies/work.md",
        )
        for rel in stripped:
            (self.target / rel).unlink(missing_ok=True)
        res = init_workspace(self.target, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        # preserve-old: existing files byte-identical (never edited in place)
        self.assertEqual((self.target / "AGENTS.md").read_text(encoding="utf-8"), agents_before)
        self.assertEqual(
            (self.target / "policies" / "access.md").read_text(encoding="utf-8"), access_before
        )
        self.assertEqual((self.target / ".gitignore").read_text(encoding="utf-8"), gitignore_text)
        # reseed: missing pages recreated (current init behavior — auditor fact 6)
        for rel in stripped:
            self.assertTrue((self.target / rel).is_file(), rel)

    # -- JC3: gate re-check inside the lock ----------------------------------

    def test_write_policy_recheck_runs_inside_lock(self) -> None:
        from scripts import init_attic as init_mod
        from scripts.init_attic import init_workspace

        # Initialized workspace WITHOUT work.md (gate INACTIVE at entry): the
        # re-check still runs — inside the locked mutation phase.
        (self.target / "policies" / "work.md").unlink(missing_ok=True)
        lock = self.target / ".attic" / "runtime" / "attic.lock"
        if lock.exists():
            lock.unlink()
        calls: list[dict] = []
        real_authorize = init_mod.authorize_write

        def spy(root, **kwargs):
            calls.append({"lock_existed": lock.exists(), "kwargs": kwargs})
            return real_authorize(root, **kwargs)

        with mock.patch.object(init_mod, "authorize_write", side_effect=spy):
            res = init_workspace(self.target, harness="codex", write_confirm=False)
        self.assertEqual(res["status"], "OK", res)
        self.assertEqual(len(calls), 1)  # library call: only the internal re-check
        self.assertTrue(
            calls[0]["lock_existed"],
            "the Write-Policy gate re-check must run INSIDE the workspace lock",
        )

    def test_toctou_gate_flip_caught_by_locked_recheck(self) -> None:
        from scripts._workpolicy import authorize_write
        from scripts.init_attic import init_workspace

        self._deploy_deny_work_policy()
        snap_before = self._content_snapshot()
        # Gate-time verdict: an authorized session passes the CLI gate…
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            auth = authorize_write(self.target, confirm=False)
            self.assertTrue(auth["allowed"])
        # …then the session loses authorization before the mutation phase:
        # the locked re-check must catch the flip (zero mutations).
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = init_workspace(self.target, harness="codex", write_confirm=False)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertEqual(self._content_snapshot(), snap_before)
        # the lockfile is released (unlink at depth 0) — no residue
        self.assertFalse((self.target / ".attic" / "runtime" / "attic.lock").exists())

    # -- v1.4 Bug 6b: CLI rc-mapping for the in-lock refusal family ----------

    def test_bug6b_cli_rc_one_for_inlock_refusal_after_precheck_pass(self) -> None:
        """RED for A9 item 7 (Bug 6b): the JC3 in-lock Write-Policy recheck can
        deny AFTER the CLI pre-check passed (the gate-TOCTOU window). The CLI
        rc-map routed REFUSED_WRITE_POLICY to the else-branch (rc=2) AND
        overwrote the library's authoritative ``"rc": 1`` — the refusal family
        must exit 1 and the payload rc must stay the library's."""
        from scripts import init_attic as init_mod
        from scripts.init_attic import main as init_main

        self._deploy_deny_work_policy()
        snap_before = self._content_snapshot()
        real_authorize = init_mod.authorize_write
        calls = {"n": 0}

        def flip(root, **kwargs):
            # Call 1 = CLI pre-check: an authorized session passes (env=1).
            # Call 2 = the in-lock recheck: authorization lost (env="").
            calls["n"] += 1
            env_value = "1" if calls["n"] == 1 else ""
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": env_value}):
                return real_authorize(root, **kwargs)

        with mock.patch.object(init_mod, "authorize_write", side_effect=flip):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = init_main(["--target", str(self.target), "--harness", "codex", "--json"])
        self.assertEqual(calls["n"], 2, "expected the pre-check + the in-lock recheck")
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(rc, 1, "in-lock Write-Policy refusal must exit 1, not 2")
        self.assertEqual(
            payload["rc"], 1, "the library's authoritative rc must not be overwritten"
        )
        self.assertEqual(self._content_snapshot(), snap_before)  # zero mutations

    def test_bug6b_cli_precheck_refusal_rc_one_unchanged(self) -> None:
        """Regression pin: the EARLY pre-check refusal path (CLI-side gate
        before init_workspace) already exits 1 — the rc-map fix must not
        change it."""
        from scripts.init_attic import main as init_main

        self._deploy_deny_work_policy()
        snap_before = self._content_snapshot()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = init_main(["--target", str(self.target), "--harness", "codex", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(rc, 1)
        self.assertEqual(self._content_snapshot(), snap_before)

    def test_bug6b_cli_ok_reinit_rc_zero(self) -> None:
        """Regression pin: the success side of the rc-map — a healthy re-init
        under an active write gate with per-call authorization stays
        status OK / rc 0."""
        from scripts.init_attic import main as init_main

        self._deploy_deny_work_policy()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = init_main(["--target", str(self.target), "--harness", "codex", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(rc, 0)

    def test_dry_run_stays_open_under_deny_without_confirm(self) -> None:
        from scripts.init_attic import init_workspace

        self._deploy_deny_work_policy()
        snap_before = self._content_snapshot()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = init_workspace(
                self.target, harness="codex", dry_run=True, write_confirm=False
            )
        # dry-run performs no mutation — it stays open (CLI contract)
        self.assertEqual(res["status"], "DRY_RUN", res)
        self.assertEqual(self._content_snapshot(), snap_before)

    def test_library_call_without_write_confirm_stays_backward_compatible(self) -> None:
        # Bare library call (no write_confirm): the gate stays CLI-side —
        # init proceeds under a deny policy without per-call consent
        # (documented backward-compatible contract, unchanged by JC3).
        from scripts.init_attic import init_workspace

        self._deploy_deny_work_policy()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = init_workspace(self.target, harness="codex")
        self.assertEqual(res["status"], "OK", res)

    # -- JC3: concurrency (subprocess-based, B1 precedent) --------------------

    def test_concurrent_reinits_and_mutator_serialize(self) -> None:
        """Three concurrent CLI re-inits plus a record_exp mutator on the SAME
        workspace must all complete consistently — the mutation phase is
        serialized under the workspace lock (no torn state, no lock errors,
        mutator row intact, final state HEALTHY)."""
        env = dict(os.environ)  # module posture: ATTIC_ALLOW_WRITE=1
        init_code = (
            "import sys; sys.path.insert(0, {repo!r});"
            "from scripts.init_attic import main;"
            "sys.exit(main(['--target', {target!r}, '--harness', 'codex', '--json']))"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-B", "-c",
                 init_code.format(repo=str(REPO_ROOT), target=str(self.target))],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", env=env,
            )
            for _ in range(3)
        ]
        mutator = subprocess.Popen(
            [sys.executable, "-B",
             str(self.target / ".attic" / "scripts" / "record_exp.py"),
             "--root", str(self.target), "--kind", "observation",
             "--category", "jc3", "--target", "concurrency",
             "--summary", "jc3-probe", "--outcome", "serialized", "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
            cwd=str(self.target),
        )
        init_results = [p.communicate(timeout=240) for p in procs]
        mut_out, mut_err = mutator.communicate(timeout=240)
        for i, (out, err) in enumerate(init_results):
            self.assertNotIn("Traceback", err, f"init child {i}: {err}")
            payload = json.loads(out) if out.strip() else {}
            self.assertEqual(payload.get("status"), "OK", f"init child {i}: {payload} | {err}")
        self.assertNotIn("Traceback", mut_err, mut_err)
        mut_payload = json.loads(mut_out) if mut_out.strip() else {}
        self.assertEqual(mut_payload.get("status"), "OK", f"mutator: {mut_payload}")
        book = (self.target / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertIn("jc3", book)
        from scripts.inspect_attic import inspect_workspace

        self.assertEqual(inspect_workspace(self.target)["state"], "HEALTHY_ACTIVE")


class TestGitignoreMirrorConsistency(unittest.TestCase):
    """v1.3 Wave C / C1-H1 guardian MINOR-1 option (a) (packet
    h-07caf1612a02; rides C25a as the disclosed 7th file): the
    ``MIGRATION_GITIGNORE_LINES`` mirror in ``inspect_attic`` must equal the
    NON-COMMENT lines of ``templates/gitignore.tmpl`` read from the product
    tree at test time — order included, the mirror mirrors.

    Same-wave contract (the mirror comment at inspect_attic.py carries it
    verbatim): any template edit lands its mirror sync in the SAME wave.
    First joint edit: R7 ``.attic/reports/`` — the mirror was stale (12 vs
    13 non-comment lines) until the one-line sync this pin protects.
    Additions-only pin: no existing pin touched; battery stays 12.
    Module-choice disclosure: the inspect home (test_inspect_and_init.py),
    where the F6 structural-drift pins live."""

    def test_mirror_equals_template_non_comment_lines_in_order(self):
        from scripts.inspect_attic import MIGRATION_GITIGNORE_LINES

        template = REPO_ROOT / "templates" / "gitignore.tmpl"
        self.assertTrue(template.is_file(), f"missing template: {template}")
        expected = tuple(
            line.strip()
            for line in template.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
        self.assertEqual(tuple(MIGRATION_GITIGNORE_LINES), expected)


# ---------------------------------------------------------------------------
# D2/R2 PHASE-2 (adjudicated packet h-c21f0e2eb3b5, H7-A): catalog real-state
# marks surface as inspect issues — the EXISTING issues lane (detection rides
# H1; no new report surface; metrics schema untouched).
# ---------------------------------------------------------------------------

class TestInspectCatalogMarkIssues(unittest.TestCase):
    def test_catalog_marks_surface_as_issues(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            (root / "tools").mkdir(parents=True, exist_ok=True)
            (root / "tools" / "catalog.md").write_text(
                "# Tools Catalog\n\n"
                "| Name | Path | Purpose | Safety | Status |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| ghost-tool | `tools/scripts/ghost_tool.py` | Missing tool | read-only | verified |\n",
                encoding="utf-8",
            )
            res = inspect_workspace(root, harness="codex")
            self.assertTrue(
                any("catalog mark" in issue for issue in res["issues"]), res["issues"]
            )
            self.assertTrue(
                any("ghost_tool.py" in issue for issue in res["issues"]), res["issues"]
            )

    def test_clean_workspace_issues_stay_empty(self):
        """Guard: no catalog → no marks → the issues lane stays clean (the
        L111/L173 discipline)."""
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            res = inspect_workspace(root, harness="codex")
            self.assertEqual(res["issues"], [])


class TestWorkabilityDimension(unittest.TestCase):
    """D3/O1 family (a), adjudicated F1-C (packet h-adea16f97d7b): the
    ORTHOGONAL workability dimension — the 6-state verdict stays
    byte-compatible (no verdict-string ripple); Fact-1 blindness is fixed
    orthogonally (the R2 H2-B architectural precedent)."""

    def test_verdict_stays_and_workability_reports_destruction(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            before = inspect_workspace(root, harness="codex")
            self.assertEqual(before["state"], "HEALTHY_ACTIVE")
            shutil.rmtree(root / ".attic" / "scripts")
            (root / ".attic" / "index.md").unlink()
            after = inspect_workspace(root, harness="codex")
            # The VERDICT stays byte-identical (blindness persists BY DESIGN —
            # workability is orthogonal, not a verdict tier).
            self.assertEqual(after["state"], before["state"])
            self.assertEqual(after["registered_harnesses"], before["registered_harnesses"])
            work = after["workability"]
            self.assertEqual(work["state"], "degraded")
            self.assertIn(".attic/index.md", work["missing"])
            self.assertEqual(work["checks"]["index"]["state"], "missing")
            self.assertIn("repair_attic", str(work["recovery_hint"]))
            self.assertTrue(
                any("workability" in issue for issue in after["issues"]),
                after["issues"],
            )

    def test_modules_check_needs_source_unknown_without_it(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            res = inspect_workspace(root, harness="codex")
            work = res["workability"]
            # No source tree → module completeness UNVERIFIABLE (honest gap),
            # index present, local_run not probed → state unknown.
            self.assertEqual(work["state"], "unknown")
            self.assertEqual(work["checks"]["modules"]["state"], "unknown")
            self.assertEqual(work["checks"]["index"]["state"], "ok")
            self.assertEqual(work["checks"]["local_run"]["state"], "not_probed")
            self.assertEqual(work["missing"], [])
            self.assertIsNone(work["recovery_hint"])

    def test_modules_missing_detected_with_source(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            res = inspect_workspace(root, harness="codex", source_repo=REPO_ROOT)
            work = res["workability"]
            # The fixture deploys only a _common.py stub; the product tree
            # requires the full module set → missing names surface.
            self.assertEqual(work["checks"]["modules"]["state"], "missing")
            self.assertEqual(work["state"], "degraded")
            self.assertIn("inspect_attic.py", work["checks"]["modules"]["missing"])
            self.assertIn("inspect_attic.py", work["missing"])

    # -- v1.4 Bug 5b + Bug 5a (h-453151f67faf) ------------------------------
    # Bug 5b: the CLI --source-repo flowed to workability but NOT to the
    # structural drift inventory (code_vs_source never ran from inspect).
    # Bug 5a: OPERATOR-ADJUDICATED design change («Смена дизайна: state») —
    # the state verdict now REFLECTS verifiably MISSING deployed modules:
    # EXISTING vocabulary PARTIAL_CORRUPTED (exit 1); a NEW state value would
    # be a contract addition (STOP-and-ask per the release). Evidence path
    # (disclosed): the workability MODULES check — the only surface proving
    # absence against a provided source tree; honest-unknown never degrades.

    def test_bug5b_drift_inventory_receives_source_repo(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            res = inspect_workspace(root, harness="codex", source_repo=REPO_ROOT)
            cvs = res["structural_drift"]["code_vs_source"]
            self.assertTrue(cvs["compared"])  # RED: False today (never threaded)
            self.assertIn("recall.py", cvs["drifted"])

    def test_bug5a_state_degrades_on_verifiably_missing_modules(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            res = inspect_workspace(root, harness="codex", source_repo=REPO_ROOT)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")  # RED: HEALTHY_ACTIVE
            self.assertTrue(
                any("missing deployed module" in i for i in res["issues"]),
                res["issues"],
            )
            # The workability dimension itself stays as-is (orthogonal metric
            # preserved — only the STATE verdict now reflects the absence).
            self.assertEqual(res["workability"]["state"], "degraded")

    def test_bug5a_new_harness_degradation_symmetric(self):
        # Design choice (disclosed): the degradation is SYMMETRIC across both
        # healthy states (HEALTHY_NEW_HARNESS degrades identically).
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            res = inspect_workspace(root, harness="zcode", source_repo=REPO_ROOT)
            self.assertEqual(res["state"], "PARTIAL_CORRUPTED")

    def test_bug5a_honest_unknown_and_corrupted_present_unchanged(self):
        # Adversarial (packet §2 Bug 5a): (1) no --source-repo -> the
        # comparison does not run -> state UNCHANGED (honest-unknown never
        # degrades); (2) corrupted-but-PRESENT modules are drift, NOT
        # absence -> state UNCHANGED (drift stays an issue-lane signal).
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            # (1) honest unknown
            res = inspect_workspace(root, harness="codex")
            self.assertEqual(res["state"], "HEALTHY_ACTIVE")
            self.assertEqual(
                res["workability"]["checks"]["modules"]["state"], "unknown"
            )
            # (2) a stub-only SOURCE tree with DIFFERENT bytes: everything
            #     required is present (ok), the deployed copy is drifted.
            tmp_path = Path(tmp)
            source = tmp_path / "source"
            (source / "scripts").mkdir(parents=True)
            (source / "scripts" / "_common.py").write_text(
                "# different bytes\n", encoding="utf-8"
            )
            res2 = inspect_workspace(root, harness="codex", source_repo=source)
            self.assertEqual(res2["state"], "HEALTHY_ACTIVE")
            self.assertEqual(res2["workability"]["checks"]["modules"]["state"], "ok")
            self.assertTrue(res2["structural_drift"]["code_vs_source"]["compared"])
            self.assertIn(
                "_common.py", res2["structural_drift"]["code_vs_source"]["drifted"]
            )

    def test_bug5a_cli_rc_is_1_on_degradation(self):
        # exit-1 discipline: PARTIAL_CORRUPTED maps to rc 1 (existing map).
        from scripts.inspect_attic import main as inspect_main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            out = io.StringIO()
            with redirect_stdout(out):
                rc = inspect_main(
                    ["--target", str(root), "--source-repo", str(REPO_ROOT), "--json"]
                )
            self.assertEqual(rc, 1)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["state"], "PARTIAL_CORRUPTED")

    def test_workable_with_full_module_set(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "source"
            (source / "scripts").mkdir(parents=True)
            (source / "scripts" / "_common.py").write_text("# module\n", encoding="utf-8")
            root = tmp_path / "ws"
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            # Deploy the byte-identical module set the source requires.
            shutil.copyfile(
                source / "scripts" / "_common.py", root / ".attic" / "scripts" / "_common.py"
            )
            res = inspect_workspace(root, harness="codex", source_repo=source)
            work = res["workability"]
            self.assertEqual(work["checks"]["modules"]["state"], "ok")
            self.assertEqual(work["state"], "workable")

    def test_index_only_and_scripts_only_variants(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            (root / ".attic" / "index.md").unlink()
            work = inspect_workspace(root, harness="codex")["workability"]
            self.assertEqual(work["state"], "degraded")
            self.assertEqual(work["missing"], [".attic/index.md"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            shutil.rmtree(root / ".attic" / "scripts")
            work = inspect_workspace(root, harness="codex", source_repo=REPO_ROOT)["workability"]
            self.assertEqual(work["state"], "degraded")
            self.assertEqual(work["checks"]["index"]["state"], "ok")
            self.assertTrue(work["checks"]["modules"]["missing"])

    def test_local_run_opt_in_gate_never_probed_by_default(self):
        from scripts.inspect_attic import inspect_workspace

        evil = (
            "from pathlib import Path\n"
            "Path(__file__).with_name('RAN_MARKER.txt').write_text('ran\\n', encoding='utf-8')\n"
            "import sys\n"
            "sys.exit(0)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_healthy_attic(root, harnesses=["codex"])
            (root / ".attic" / "scripts" / "inspect_attic.py").write_text(evil, encoding="utf-8")
            marker = root / ".attic" / "scripts" / "RAN_MARKER.txt"
            res = inspect_workspace(root, harness="codex")
            self.assertEqual(res["workability"]["checks"]["local_run"]["state"], "not_probed")
            self.assertFalse(marker.exists(), "never-execute doctrine: no flag → NO run, ever")
            res2 = inspect_workspace(root, harness="codex", local_run=True)
            self.assertEqual(res2["workability"]["checks"]["local_run"]["state"], "ok")
            self.assertTrue(marker.exists(), "opt-in flag → the smoke DID run (adversarial proof)")


class TestNonemptyConsent(unittest.TestCase):
    """D3/O1 family (c), adjudicated F3-B+A: state NONE + non-empty unmarked
    target → init REQUIRES explicit consent (shape mirrors the
    --force-foreign/--confirm-write family); refuse + warn without, deliberate
    deploy + log with; marked-foreign and empty targets UNCHANGED; inspect
    adds the read-only note (rc unchanged)."""

    def _nonempty_target(self, tmp: str) -> Path:
        root = Path(tmp) / "ws"
        root.mkdir()
        (root / "important.txt").write_text("user data\n", encoding="utf-8")
        return root

    def test_refuse_without_consent_library_and_cli(self):
        from scripts.init_attic import init_workspace, main

        with tempfile.TemporaryDirectory() as tmp:
            root = self._nonempty_target(tmp)
            snap = _snapshot_tree(root)
            res = init_workspace(root, harness="codex", source_repo=REPO_ROOT)
            self.assertEqual(res["status"], "REFUSED_NONEMPTY_TARGET")
            self.assertEqual(res["rc"], 1)
            self.assertIn("consent", str(res.get("reason", "")).lower())
            self.assertEqual(_snapshot_tree(root), snap)  # zero mutation
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--target", str(root), "--json"])
            self.assertEqual(rc, 1)
            self.assertEqual(
                json.loads(out.getvalue())["status"], "REFUSED_NONEMPTY_TARGET"
            )
            self.assertEqual(_snapshot_tree(root), snap)

    def test_consent_deploys_and_logs(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = self._nonempty_target(tmp)
            res = init_workspace(
                root, harness="codex", source_repo=REPO_ROOT, nonempty_consent=True
            )
            self.assertEqual(res["status"], "OK")
            report = json.loads((root / res["report_path"]).read_text(encoding="utf-8"))
            self.assertTrue(report.get("nonempty_target_confirmed"))
            # The user file survived (deploy never touches foreign content).
            self.assertEqual(
                (root / "important.txt").read_text(encoding="utf-8"), "user data\n"
            )

    def test_dry_run_refused_too(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = self._nonempty_target(tmp)
            res = init_workspace(
                root, harness="codex", dry_run=True, source_repo=REPO_ROOT
            )
            self.assertEqual(res["status"], "REFUSED_NONEMPTY_TARGET")
            self.assertFalse(root.joinpath(".attic").exists())

    def test_marked_foreign_and_empty_targets_unchanged(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            foreign = Path(tmp) / "foreign"
            foreign.mkdir()
            (foreign / "CLAUDE.md").write_text("# claude\n", encoding="utf-8")
            res = init_workspace(foreign, harness="codex", source_repo=REPO_ROOT)
            self.assertEqual(res["status"], "REFUSED_FOREIGN_WORKSPACE")  # untouched
            empty = Path(tmp) / "empty"
            empty.mkdir()
            res2 = init_workspace(empty, harness="codex", source_repo=REPO_ROOT)
            self.assertEqual(res2["status"], "OK")  # empty target: no consent needed

    def test_inspect_note_readonly_rc_unchanged(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = self._nonempty_target(tmp)
            res = inspect_workspace(root)
            self.assertEqual(res["state"], "NONE")  # verdict + rc surface unchanged
            self.assertTrue(
                any("non-empty" in issue and "consent" in issue for issue in res["issues"]),
                res["issues"],
            )
            empty = Path(tmp) / "empty"
            empty.mkdir()
            res2 = inspect_workspace(empty)
            self.assertEqual(res2["state"], "NONE")
            self.assertEqual(res2["issues"], [])


class TestHostProfileManagedBlock(unittest.TestCase):
    """D3/O1 family (d), adjudicated F4-A: HOST-MANAGED block + harness
    sentinel — refresh regenerates ONLY the managed block; everything outside
    is preserved VERBATIM; non-destructive migration for unmarked pages;
    same-day re-run byte-stable; --probe-host alone NEVER registers."""

    def _init_probe(self, root: Path, **kwargs) -> dict:
        from scripts.init_attic import init_workspace

        return init_workspace(
            root, probe_host=True, source_repo=REPO_ROOT, **kwargs
        )

    def test_sentinel_rerun_keeps_harnesses_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = self._init_probe(root, harness="codex")
            self.assertEqual(first["status"], "OK")
            attic_rel = root / ".attic" / "attic.json"
            before = json.loads(attic_rel.read_text(encoding="utf-8"))["harnesses"]
            self.assertEqual(before, ["codex"])
            second = self._init_probe(root)  # NO --harness → sentinel
            self.assertEqual(second["status"], "OK")
            after = json.loads(attic_rel.read_text(encoding="utf-8"))["harnesses"]
            self.assertEqual(after, before)  # generic NEVER sticks

    def test_first_init_without_harness_registers_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = self._init_probe(root)
            self.assertEqual(res["status"], "OK")
            attic = json.loads(
                (root / ".attic" / "attic.json").read_text(encoding="utf-8")
            )
            self.assertEqual(attic["harnesses"], [])  # sentinel: nothing registered

    def test_free_text_and_notes_survive_refresh_verbatim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init_probe(root, harness="codex")
            hp = root / "knowledge" / "environment" / "host-profile.md"
            text = hp.read_text(encoding="utf-8")
            self.assertIn("<!-- HOST-MANAGED:BEGIN -->", text)
            self.assertIn("<!-- HOST-MANAGED:END -->", text)
            outside_marker = "\n<!-- HOST-MANAGED:END -->\n"
            tail = text.split(outside_marker, 1)[1]
            appended = (
                "Free-text operator note (registry proxy on ws-07).\n"
                "\n## Custom Notes\n\n- registry via proxy confirmed\n"
            )
            hp.write_text(text + "\n" + appended, encoding="utf-8")
            self._init_probe(root, harness="codex")  # refresh, explicit harness
            after = hp.read_text(encoding="utf-8")
            self.assertIn("Free-text operator note (registry proxy on ws-07).", after)
            self.assertIn("- registry via proxy confirmed", after)
            # The outside region is preserved VERBATIM (hash identity).
            outside_after = after.split(outside_marker, 1)[1]
            self.assertEqual(
                hashlib.sha256(outside_after.encode("utf-8")).hexdigest(),
                hashlib.sha256(("\n" + appended).encode("utf-8")).hexdigest(),
            )

    def test_migration_unmarked_page_non_destructive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init_probe(root, harness="codex")
            hp = root / "knowledge" / "environment" / "host-profile.md"
            old_body = (
                "\n# Host Environment Profile (legacy layout)\n\n"
                "| Field | Value |\n| --- | --- |\n| OS | user-edited row |\n"
                "\n## Custom Notes\n\n- operator note kept\n"
            )
            legacy = hp.read_text(encoding="utf-8").rstrip("\n") + old_body
            hp.write_text(legacy, encoding="utf-8")
            # Strip markers from the legacy page to simulate a pre-block page.
            legacy_clean = legacy.replace("<!-- HOST-MANAGED:BEGIN -->\n", "").replace(
                "<!-- HOST-MANAGED:END -->\n", ""
            )
            hp.write_text(legacy_clean, encoding="utf-8")
            self._init_probe(root, harness="codex")
            migrated = hp.read_text(encoding="utf-8")
            self.assertIn("<!-- HOST-MANAGED:BEGIN -->", migrated)
            self.assertIn("<!-- HOST-MANAGED:END -->", migrated)
            # EVERY legacy body line survives verbatim in the outside region
            # (adjudicated M1 semantics: the WHOLE current text wraps as
            # outside — the legacy generated lines included; line-level
            # preservation is stronger than a region hash).
            outside = migrated.split("<!-- HOST-MANAGED:END -->\n", 1)[1]
            self.assertIn("| OS | user-edited row |", outside)
            self.assertIn("- operator note kept", outside)
            self.assertIn("# Host Environment Profile (legacy layout)", outside)
            lc_lines = legacy_clean.split("\n")
            fm_close = lc_lines.index("---", 1)
            legacy_body = "\n".join(lc_lines[fm_close + 1 :])
            for line in legacy_body.split("\n"):
                if line.strip():
                    self.assertIn(line, outside)

    def test_same_day_rerun_byte_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init_probe(root, harness="codex")
            hp = root / "knowledge" / "environment" / "host-profile.md"
            self._init_probe(root, harness="codex")
            first = hp.read_text(encoding="utf-8")
            self._init_probe(root, harness="codex")
            second = hp.read_text(encoding="utf-8")
            self.assertEqual(first, second)  # same-day same-host → byte-stable


class TestRepairAttic(unittest.TestCase):
    """D3/O1 family (b), adjudicated F2-A: dedicated NON-OVERWRITING repair —
    rebuild the index via the existing generator, redeploy MISSING .attic/scripts
    modules from the canonical product tree (never executed), project the
    checkpoint/next from the agent book, structured report; user pages and
    existing deployed scripts are hash-identical across a repair run."""

    def _fixture(self, root: Path) -> dict:
        from scripts.init_attic import init_workspace

        res = init_workspace(root, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(res["status"], "OK")
        (root / "knowledge" / "organization").mkdir(parents=True, exist_ok=True)
        (root / "knowledge" / "organization" / "user-notes.md").write_text(
            "# User Notes\n\nOperator-owned page content.\n", encoding="utf-8"
        )
        (root / ".attic" / "scripts" / "build_index.py").write_text(
            "# locally adapted — repair must NOT touch this\n", encoding="utf-8"
        )
        (root / "tasks").mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "agent.md").write_text(
            "# Agent Task Book\n\n"
            "- [ ] [agent @ 2026-12-20 10:00] Recovery task\n"
            "  - goal: restore workability\n"
            "  - next: run the demo\n"
            "- [>] [agent @ 2026-12-20 11:00] In-flight task\n"
            "  - goal: NOT the projection\n"
            "  - next: NOT the projection\n",
            encoding="utf-8",
        )
        # The destruction (Fact-1 shape): index gone, two modules gone.
        (root / ".attic" / "index.md").unlink()
        (root / ".attic" / "scripts" / "recall.py").unlink()
        (root / ".attic" / "scripts" / "inspect_attic.py").unlink()
        return {
            "user_page": (root / "knowledge" / "organization" / "user-notes.md"),
            "adapted": (root / ".attic" / "scripts" / "build_index.py"),
        }

    def test_restores_index_and_missing_modules_nonoverwriting(self):
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages = self._fixture(root)
            before = {
                p: hashlib.sha256(p.read_bytes()).hexdigest() for p in pages.values()
            }
            res = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertEqual(res["status"], "OK")
            self.assertTrue((root / ".attic" / "index.md").is_file())
            for name in ("recall.py", "inspect_attic.py"):
                deployed = root / ".attic" / "scripts" / name
                self.assertTrue(deployed.is_file(), f"not restored: {name}")
                self.assertEqual(
                    hashlib.sha256(deployed.read_bytes()).hexdigest(),
                    hashlib.sha256((REPO_ROOT / "scripts" / name).read_bytes()).hexdigest(),
                )
            # User pages + the adapted deployed script: hash-identical (non-overwrite).
            for p, digest in before.items():
                self.assertEqual(
                    hashlib.sha256(p.read_bytes()).hexdigest(), digest, f"overwrote {p.name}"
                )

    def test_checkpoint_projection_and_report_shape(self):
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            res = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertTrue(str(res["report_path"]).startswith(".attic/reports/repair-"))
            report = json.loads((root / res["report_path"]).read_text(encoding="utf-8"))
            self.assertEqual(report["report_type"], "repair")
            self.assertEqual(report["status"], "OK")
            self.assertEqual(
                report["checkpoint"], {"goal": "restore workability", "next": "run the demo"}
            )

    def test_idempotent_rerun(self):
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            first = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertTrue(first["redeployed"])
            second = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertEqual(second["status"], "OK")
            self.assertEqual(second["redeployed"], [])

    def test_never_executes_redeployed_modules(self):
        from scripts.init_attic import init_workspace
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "source"
            (source / "templates" / "policies").mkdir(parents=True)
            for name in ("AGENTS.md",):
                shutil.copyfile(REPO_ROOT / "templates" / name, source / "templates" / name)
            for name in ("boundaries.md", "access.md"):
                shutil.copyfile(
                    REPO_ROOT / "templates" / "policies" / name,
                    source / "templates" / "policies" / name,
                )
            (source / "scripts").mkdir()
            (source / "scripts" / "evil_missing.py").write_text(
                "from pathlib import Path\n"
                "Path(__file__).with_name('RAN_MARKER.txt').write_text('ran\\n', encoding='utf-8')\n",
                encoding="utf-8",
            )
            root = tmp_path / "ws"
            init_res = init_workspace(root, harness="codex", source_repo=source)
            self.assertEqual(init_res["status"], "OK")
            evil = root / ".attic" / "scripts" / "evil_missing.py"
            self.assertTrue(evil.is_file())
            evil.unlink()  # the module goes missing → repair must REDEPLOY it
            res = repair_workspace(root, source_repo=source)
            self.assertEqual(res["status"], "OK")
            self.assertIn("evil_missing.py", res["redeployed"])
            self.assertTrue(evil.is_file())
            self.assertFalse(
                (root / ".attic" / "scripts" / "RAN_MARKER.txt").exists(),
                "repair NEVER executes redeployed content",
            )

    def test_cli_main_rc_and_json(self):
        from scripts.repair_attic import main as repair_main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = repair_main(
                    ["--target", str(root), "--source", str(REPO_ROOT), "--json"]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "OK")
            self.assertTrue((root / ".attic" / "index.md").is_file())

    # -- Bug 5c (h-31050a5808cf; A4 RE-ADJUDICATION): the .attic/scripts/
    # redeployment path is the file's ONLY Red-Zone write — Write-Policy gated
    # (general scope, the A4 vocabulary); the index rebuild + report write stay
    # UNGATED (restorative/idempotent — operator disposition). The fixture's
    # init deploys the deny-default work.md -> the gate is ACTIVE here. ----

    def test_bug5c_bare_repair_refused_without_confirm(self):
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            recall = root / ".attic" / "scripts" / "recall.py"
            self.assertFalse(recall.is_file(), "the fixture deletes the module")
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
                res = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
            self.assertEqual(res["rc"], 1)
            # the refusal names BOTH authorization paths (A4 invariant)
            self.assertIn("--confirm-write", res["reason"])
            self.assertIn("ATTIC_ALLOW_WRITE", res["reason"])
            # fail-closed: zero mutations — nothing redeployed, no index, no report
            self.assertFalse(recall.is_file())
            self.assertFalse((root / ".attic" / "index.md").exists())
            reports_dir = root / ".attic" / "reports"
            written = (
                list(reports_dir.glob("repair-*.json")) if reports_dir.is_dir() else []
            )
            self.assertEqual(written, [], "refusal must not write a report")

    def test_bug5c_confirm_flag_authorizes_without_env(self):
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
                res = repair_workspace(root, source_repo=REPO_ROOT, confirm=True)
            self.assertEqual(res["status"], "OK", res)
            self.assertTrue((root / ".attic" / "scripts" / "recall.py").is_file())
            # honest visibility: the write-log fragment rides result AND report
            self.assertEqual(res.get("write_authorization"), "flag")
            self.assertEqual(res.get("write_override"), True)
            report = json.loads((root / res["report_path"]).read_text(encoding="utf-8"))
            self.assertEqual(report.get("write_authorization"), "flag")

    def test_bug5c_env_only_authorizes_general_scope(self):
        # Adversarial (packet §2 Bug 5c): general scope is env-valid — the
        # adjudicated A4 vocabulary (flag OR exact-value env).
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
                res = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertEqual(res["status"], "OK", res)
            self.assertEqual(res.get("write_authorization"), "env")

    def test_bug5c_no_missing_modules_gate_not_engaged(self):
        # Adversarial (packet §2): a target with NO missing modules — the gate
        # does not engage; the no-op repair proceeds byte-identical (pins the
        # chosen behavior: the gate scopes the redeployment path only).
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            first = repair_workspace(root, source_repo=REPO_ROOT, confirm=True)
            self.assertTrue(first["redeployed"])
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
                second = repair_workspace(root, source_repo=REPO_ROOT)
            self.assertEqual(second["status"], "OK")
            self.assertEqual(second["redeployed"], [])
            # gate never engaged -> no write-log fragment (byte-identical no-op)
            self.assertNotIn("write_authorization", second)

    def test_bug5c_cli_confirm_write_flag(self):
        from scripts.repair_attic import main as repair_main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}), redirect_stdout(out):
                rc_bare = repair_main(
                    ["--target", str(root), "--source", str(REPO_ROOT), "--json"]
                )
            payload = json.loads(out.getvalue())
            self.assertEqual(rc_bare, 1)
            self.assertEqual(payload["status"], "REFUSED_WRITE_POLICY")
            self.assertFalse((root / ".attic" / "scripts" / "recall.py").is_file())

            out2 = io.StringIO()
            with redirect_stdout(out2):
                rc_flag = repair_main(
                    ["--target", str(root), "--source", str(REPO_ROOT),
                     "--confirm-write", "--json"]
                )
            self.assertEqual(rc_flag, 0)
            self.assertEqual(json.loads(out2.getvalue())["status"], "OK")
            self.assertTrue((root / ".attic" / "scripts" / "recall.py").is_file())


class TestWritePolicyLibraryEnforcementA4(unittest.TestCase):
    """Assignment 4 s4 (library enforcement; h-a4a3426c8e96 / A1 h-5254293b255a).

    The personalization mutators (set_page/compact_section) carry a
    personalization-book Write-Policy gate IN the library — FLAG-ONLY (env
    deliberately insufficient, the user-book discipline). A bare in-process call
    under an ACTIVE deny work.md is REFUSED fail-closed and names
    --personalization; an explicit confirm passes and carries the write-log
    fragment. Rides this existing module — the battery stays 12.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        from scripts.init_attic import init_workspace

        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_set_page_bare_refused_under_deny_names_flag(self) -> None:
        from scripts.pref_ledger import set_page

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = set_page(self.root, page="style", content="- concise\n")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertIn("--personalization", res["reason"])

    def test_set_page_env_insufficient(self) -> None:
        # Adversarial: env NEVER authorizes the personalization book (flag-only).
        from scripts.pref_ledger import set_page

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            res = set_page(self.root, page="style", content="- concise\n")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_compact_section_bare_refused_under_deny(self) -> None:
        from scripts.pref_ledger import compact_section

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = compact_section(self.root)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_authorized_set_page_carries_fragment(self) -> None:
        from scripts.pref_ledger import set_page

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = set_page(self.root, page="style", content="- concise\n", confirm=True)
        self.assertEqual(res["status"], "OK", res)
        self.assertEqual(res.get("write_authorization"), "flag")


if __name__ == "__main__":
    unittest.main()
