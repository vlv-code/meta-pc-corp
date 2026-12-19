import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# v1.2 §B (s2, packet h-8b237f35730a): fixtures in this module run as
# AUTHORIZED sessions (the deployed work.md template is deny-default) so the
# pre-s2 mutator behavior they pin stays unchanged; the Write-Policy gates
# themselves are pinned by TestWritePolicyGate in test_boundaries_and_access.
os.environ["ATTIC_ALLOW_WRITE"] = "1"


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
                "- [ ] Open task\n- [ ] [PROBE] Open probe\n- [x] Done task\n",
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
            self.assertEqual(res["status"], "OK")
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


if __name__ == "__main__":
    unittest.main()
