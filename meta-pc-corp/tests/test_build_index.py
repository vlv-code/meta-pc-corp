import datetime
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


EXPECTED_TEMPLATES = (
    "AGENTS.md",
    "gitignore.tmpl",
    "policies/boundaries.md",
    "policies/access.md",
    "knowledge/organization/README.md",
    "knowledge/infrastructure/README.md",
    "knowledge/environment/README.md",
    "knowledge/conventions/README.md",
    "tools/catalog.md",
    "experience/solutions.md",
    "experience/failures.md",
    "experience/observations.md",
    "experience/tasks.md",
    "workflows/README.md",
    "inbox/README.md",
    "reports/init_report.json",
    "reports/curate_report.json",
    "reports/tune_report.json",
    "reports/update_report.json",
)

EXPECTED_ATTIC_SKILLS = (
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
)


class TestCanonicalTemplates(unittest.TestCase):
    def test_all_expected_templates_exist(self):
        templates_dir = REPO_ROOT / "templates"
        for rel in EXPECTED_TEMPLATES:
            with self.subTest(template=rel):
                self.assertTrue((templates_dir / rel).is_file(), f"missing template: {rel}")

    def test_boundaries_template_parses_and_classifies_all_zones(self):
        from scripts.check_boundaries import classify_path, parse_boundaries, resolve_red_policy

        spec = parse_boundaries(REPO_ROOT / "templates" / "policies" / "boundaries.md")
        self.assertIsNone(spec.policy_error)
        self.assertEqual(spec.red_policy, "ask")
        self.assertEqual(resolve_red_policy(spec), "ask")

        expected_zones = {
            "inbox/2026-12-17-note.md": "green",
            "workspace/scratch.txt": "green",
            "tools/drafts/probe.py": "green",
            ".attic/index.md": "green",
            ".attic/runtime/state.json": "green",
            "knowledge/organization/units.md": "yellow",
            "experience/solutions.md": "yellow",
            "tools/scripts/check_ldap.py": "yellow",
            "tools/utilities/format_csv.py": "yellow",
            "tools/catalog.md": "yellow",
            "workflows/onboarding.md": "yellow",
            "archive/old_note.md": "yellow",
            ".attic/attic.json": "yellow",
            ".attic/reports/init_report.json": "yellow",
            "AGENTS.md": "red",
            "policies/access.md": "red",
            ".gitignore": "red",
            ".attic/scripts/build_index.py": "red",
            ".attic/skills/init-attic/SKILL.md": "red",
            ".attic/hooks.json": "red",
            ".claude/settings.json": "red",
            ".codex/hooks.json": "red",
            ".cursor/hooks.json": "red",
            ".gemini/settings.json": "red",
            ".github/hooks/meta-pc-corp.json": "red",
            "unmapped/file.txt": "black",
        }
        for rel, zone in expected_zones.items():
            with self.subTest(path=rel):
                self.assertEqual(classify_path(rel, spec), zone)

    def test_access_template_parses_cleanly(self):
        from scripts.check_access import get_access_profile, parse_access_policy

        policy = parse_access_policy(REPO_ROOT / "templates" / "policies" / "access.md")
        self.assertIsNone(policy.parse_error)
        # Approved requirement change (backlog §2, routed 2026-12-18): the
        # wildcard defaults are replaced by the corp-strict fail-closed
        # profile. Pin the template against the engine registry (drift-proof).
        strict = get_access_profile("corp-strict")
        self.assertEqual(policy.allowed_harnesses, strict["allowed_harnesses"])
        self.assertEqual(policy.allowed_models, strict["allowed_models"])
        self.assertEqual(policy.allowed_endpoints, strict["allowed_endpoints"])
        self.assertEqual(policy.git_remote_policy, strict["git_remote_policy"])
        self.assertEqual(policy.allowed_git_remotes, strict["allowed_git_remotes"])
        self.assertEqual(policy.unknown_model_policy, "deny")
        self.assertNotIn("*", policy.allowed_harnesses)
        self.assertNotIn("*", policy.allowed_models)

    def test_report_templates_are_valid_json(self):
        reports_dir = REPO_ROOT / "templates" / "reports"
        for name in ("init_report.json", "curate_report.json", "tune_report.json", "update_report.json"):
            with self.subTest(report=name):
                data = json.loads((reports_dir / name).read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)
                self.assertIn("schema_version", data)

    def test_agents_template_uses_attic_namespace_only(self):
        text = (REPO_ROOT / "templates" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("meta-pc-corp", text)
        self.assertNotIn("meta-project", text.lower())
        for skill in EXPECTED_ATTIC_SKILLS:
            self.assertIn(skill, text)
        self.assertIn("tune_attic.py apply --plan", text)
        self.assertIn("restore --plan", text)
        self.assertIn("update_attic.py check --source <repo> --target . --json", text)
        self.assertIn("tools/drafts/", text)
        self.assertIn("tools/scripts/", text)
        self.assertIn("workflows/<slug>.md", text)

    def test_gitignore_template_contains_required_ignores(self):
        text = (REPO_ROOT / "templates" / "gitignore.tmpl").read_text(encoding="utf-8")
        for entry in (
            "workspace/",
            ".attic/runtime/",
            ".attic/reports/",  # R7 (v1.3 C1/H1): report transients stay unpushed
            ".env",
            ".env.*",
            "*.key",
            "*.pem",
            "*.pfx",
            "*.p12",
            "__pycache__/",
            "*.pyc",
        ):
            self.assertIn(entry, text)


class TestBuildIndex(unittest.TestCase):
    def test_detects_stale_source_recipes_and_counts_inbox_and_drafts(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "knowledge" / "organization").mkdir(parents=True)
            (root / "knowledge" / "organization" / "README.md").write_text(
                "# Organization\n\nDirectory guide.\n",
                encoding="utf-8",
            )
            (root / "knowledge" / "organization" / "departments.md").write_text(
                "---\n"
                "kind: source-recipe\n"
                "source: Directory Service\n"
                "refresh_tool: tools/scripts/list_depts.py\n"
                "read_only: true\n"
                "ttl_days: 14\n"
                "last_verified: 2026-11-01\n"
                "---\n"
                "# Departments\n",
                encoding="utf-8",
            )
            # Missing last_verified + omitted read_only (must default to False)
            (root / "knowledge" / "organization" / "missing_date.md").write_text(
                "---\n"
                "kind: source-recipe\n"
                "source: Inventory\n"
                "ttl_days: 30\n"
                "---\n"
                "# Missing Date\n",
                encoding="utf-8",
            )
            # Invalid last_verified date
            (root / "knowledge" / "organization" / "bad_date.md").write_text(
                "---\n"
                "kind: source-recipe\n"
                "source: Inventory\n"
                "read_only: true\n"
                "ttl_days: 30\n"
                "last_verified: not-a-date\n"
                "---\n"
                "# Bad Date\n",
                encoding="utf-8",
            )
            # Exactly at TTL boundary (14 days): NOT stale
            (root / "knowledge" / "organization" / "fresh.md").write_text(
                "---\n"
                "kind: source-recipe\n"
                "source: Helpdesk\n"
                "ttl_days: 14\n"
                "last_verified: 2026-12-03\n"
                "---\n"
                "# Fresh\n",
                encoding="utf-8",
            )
            (root / "inbox").mkdir()
            (root / "inbox" / "README.md").write_text("# Inbox\n", encoding="utf-8")
            (root / "inbox" / ".gitkeep").write_text("", encoding="utf-8")
            (root / "inbox" / "2026-12-17-dump.md").write_text("raw note\n", encoding="utf-8")
            (root / "tools" / "drafts").mkdir(parents=True)
            (root / "tools" / "drafts" / "pc_stats.py").write_text("# status: draft\nprint(1)\n", encoding="utf-8")
            (root / "tools" / "catalog.md").write_text(
                "# Tools Catalog\n\n| Name | Path | Purpose | Safety | Status |\n|---|---|---|---|---|\n"
                "| list-depts | `tools/scripts/list_depts.py` | List org units | read-only | verified |\n",
                encoding="utf-8",
            )
            (root / "workflows").mkdir()
            (root / "workflows" / "README.md").write_text("# Workflows\n", encoding="utf-8")
            (root / "workflows" / "onboard_workstation.md").write_text("# Onboard\n", encoding="utf-8")
            (root / "experience").mkdir()
            (root / "experience" / "tasks.md").write_text(
                "# Tasks\n\n"
                "- [ ] [PROBE] Check directory timeout\n"
                "- [x] [CLOSED] Done item\n"
                "```markdown\n- [ ] [PROBE] Example inside fence\n```\n",
                encoding="utf-8",
            )
            # D3/O1 (adjudicated F5-A, packet h-adea16f97d7b): open_tasks
            # counts the AGENT book (open + in-flight); the DIAG book keeps
            # feeding open_probes ONLY — J-1 pin update, disclosed.
            (root / "tasks").mkdir(parents=True, exist_ok=True)
            (root / "tasks" / "agent.md").write_text(
                "# Agent Task Book\n\n"
                "- [ ] [agent @ 2026-12-17 09:00] Recovery surface task\n"
                "- [>] [agent @ 2026-12-17 09:30] In-flight verification\n",
                encoding="utf-8",
            )

            state = build_index(root, write=True, today=datetime.date(2026, 12, 17))
            self.assertEqual(state["generated_date"], "2026-12-17")
            self.assertEqual(len(state["knowledge"]), 4)
            stale_paths = [item["path"] for item in state["stale_recipes"]]
            self.assertEqual(
                stale_paths,
                [
                    "knowledge/organization/bad_date.md",
                    "knowledge/organization/departments.md",
                    "knowledge/organization/missing_date.md",
                ],
            )
            by_path = {item["path"]: item for item in state["knowledge"]}
            self.assertTrue(by_path["knowledge/organization/departments.md"]["read_only"])
            self.assertFalse(by_path["knowledge/organization/missing_date.md"]["read_only"])
            self.assertFalse(by_path["knowledge/organization/fresh.md"]["read_only"])
            self.assertFalse(by_path["knowledge/organization/fresh.md"]["stale"])

            self.assertEqual(state["inbox_items"], ["inbox/2026-12-17-dump.md"])
            self.assertEqual(state["draft_scripts"], ["tools/drafts/pc_stats.py"])
            self.assertEqual(state["workflows"], ["workflows/onboard_workstation.md"])
            self.assertEqual(
                state["verified_tools"],
                [
                    {
                        "name": "list-depts",
                        "path": "tools/scripts/list_depts.py",
                        "purpose": "List org units",
                        "status": "verified",
                    }
                ],
            )
            self.assertEqual(state["open_tasks"], 2)
            self.assertEqual(state["open_probes"], 1)

            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("[STALE]", index_md)
            self.assertIn("knowledge/organization/departments.md", index_md)
            # G4 (v1.3 C1/H1, packet h-adb0d5607abe): push-excluded item names are
            # NEVER rendered — suppressed counts replace them (fact-3 closure).
            # The two name-presence assertions that lived here encoded the pre-G4
            # render and contradict the adjudicated contract; they are retired
            # minimally (disclosed judgment call). Collection pins above are
            # UNCHANGED — collect_book_state semantics are untouched (render-only).
            self.assertNotIn("tools/drafts/pc_stats.py", index_md)
            self.assertNotIn("inbox/2026-12-17-dump.md", index_md)
            self.assertIn("- (1 excluded)", index_md)
            self.assertIn("workflows/onboard_workstation.md", index_md)

    def test_4col_catalog_and_empty_workspace_from_templates(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            tmpl = REPO_ROOT / "templates"
            for subdir in ("organization", "infrastructure", "environment", "conventions"):
                d = root / "knowledge" / subdir
                d.mkdir(parents=True)
                (d / "README.md").write_text(
                    (tmpl / "knowledge" / subdir / "README.md").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
            (root / "tools").mkdir()
            (root / "tools" / "catalog.md").write_text(
                (tmpl / "tools" / "catalog.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "experience").mkdir()
            (root / "experience" / "tasks.md").write_text(
                (tmpl / "experience" / "tasks.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "inbox").mkdir()
            (root / "inbox" / "README.md").write_text(
                (tmpl / "inbox" / "README.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "workflows").mkdir()
            (root / "workflows" / "README.md").write_text(
                (tmpl / "workflows" / "README.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            state = collect_book_state(root, today=datetime.date(2026, 12, 17))
            self.assertEqual(state["knowledge"], [])
            self.assertEqual(state["stale_recipes"], [])
            self.assertEqual(state["verified_tools"], [])
            self.assertEqual(state["draft_scripts"], [])
            self.assertEqual(state["inbox_items"], [])
            self.assertEqual(state["workflows"], [])
            self.assertEqual(state["open_tasks"], 0)
            self.assertEqual(state["open_probes"], 0)

            # Verify 4-column catalog format and placeholder row skipping
            (root / "tools" / "catalog.md").write_text(
                "# Catalog\n\n"
                "| Name | Path | Purpose | Status |\n"
                "| --- | --- | --- | --- |\n"
                "| - | - | - | - |\n"
                "| audit-net | `tools/scripts/audit_net.py` | Check routes | verified |\n",
                encoding="utf-8",
            )
            state_4col = collect_book_state(root, today=datetime.date(2026, 12, 17))
            self.assertEqual(
                state_4col["verified_tools"],
                [
                    {
                        "name": "audit-net",
                        "path": "tools/scripts/audit_net.py",
                        "purpose": "Check routes",
                        "status": "verified",
                    }
                ],
            )

    def test_deployed_templates_have_zero_black_files(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        spec = parse_boundaries(REPO_ROOT / "templates" / "policies" / "boundaries.md")
        self.assertIsNone(spec.policy_error)
        deployed_paths = [
            "AGENTS.md",
            ".gitignore",
            "policies/boundaries.md",
            "policies/access.md",
            "knowledge/organization/README.md",
            "knowledge/infrastructure/README.md",
            "knowledge/environment/README.md",
            "knowledge/conventions/README.md",
            "tools/catalog.md",
            "experience/solutions.md",
            "experience/failures.md",
            "experience/observations.md",
            "experience/tasks.md",
            "workflows/README.md",
            "inbox/README.md",
            ".attic/reports/init_report.json",
            ".attic/reports/curate_report.json",
            ".attic/reports/tune_report.json",
            ".attic/reports/update_report.json",
            ".attic/index.md",
        ]
        for rel in deployed_paths:
            with self.subTest(path=rel):
                self.assertNotEqual(classify_path(rel, spec), "black")

    def test_cli_check_and_json_modes(self):
        from scripts.build_index import main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "inbox").mkdir()

            # Missing index -> --check returns 1 without creating index.md
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_missing = main(["--root", str(root), "--check", "--json"])
            self.assertEqual(rc_missing, 1)
            self.assertFalse((root / ".attic" / "index.md").exists())
            payload_missing = json.loads(buf.getvalue())
            self.assertFalse(payload_missing["up_to_date"])

            # Write index -> returns 0
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_write = main(["--root", str(root), "--json"])
            self.assertEqual(rc_write, 0)
            self.assertTrue((root / ".attic" / "index.md").is_file())
            payload_write = json.loads(buf.getvalue())
            self.assertEqual(payload_write["rc"], 0)

            # Immediately run --check -> returns 0
            with redirect_stdout(io.StringIO()):
                rc_clean = main(["--root", str(root), "--check"])
            self.assertEqual(rc_clean, 0)

            # Mutate workspace (add inbox item) -> --check returns 1
            (root / "inbox" / "new_note.md").write_text("hello\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                rc_stale = main(["--root", str(root), "--check"])
            self.assertEqual(rc_stale, 1)

            # Nonexistent root -> returns 2
            with redirect_stderr(io.StringIO()):
                rc_err = main(["--root", str(root / "does-not-exist")])
            self.assertEqual(rc_err, 2)


def _canon_hash(data: bytes) -> str:
    """Independent contract hash: canonical line endings (CRLF/CR -> LF), then SHA-256."""
    import hashlib

    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


class TestToolIntegritySurfacing(unittest.TestCase):
    """Backlog item 6: build_index surfaces card integrity state.

    ``collect_book_state`` gains ``unverified_tools`` (verified-status cards
    whose on-disk canonical sha256 diverges) and ``invalid_tool_cards``
    (schema-malformed cards, reported honestly, never trusted). The rendered
    index grows a ``Tool Integrity`` section only when such state exists, so
    card-free workspaces keep byte-identical indexes.
    """

    def _fixture(self, root: Path, *, card: dict | None = None) -> bytes:
        body = b'"""list zephyrshelf units."""\nprint("zg")\n'
        (root / "tools" / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "scripts" / "list_depts.py").write_bytes(body)
        (root / "tools" / "catalog.md").write_text(
            "# Tools Catalog\n\n"
            "| Name | Path | Purpose | Safety | Status |\n"
            "|---|---|---|---|---|\n"
            "| list-depts | `tools/scripts/list_depts.py` | List zephyrshelf units | read-only | verified |\n",
            encoding="utf-8",
        )
        if card is not None:
            (root / "tools" / "scripts" / "list_depts.meta.json").write_text(
                json.dumps(card) + "\n", encoding="utf-8"
            )
        return body

    def test_card_free_workspace_has_empty_integrity_state(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            state = collect_book_state(root, today=datetime.date(2026, 12, 17))
            self.assertEqual(state["unverified_tools"], [])
            self.assertEqual(state["invalid_tool_cards"], [])
            self.assertEqual(len(state["verified_tools"]), 1)
            self.assertEqual(
                state["verified_tools"][0],
                {
                    "name": "list-depts",
                    "path": "tools/scripts/list_depts.py",
                    "purpose": "List zephyrshelf units",
                    "status": "verified",
                },
            )

    def test_stale_card_surfaces_unverified_modified_in_state_and_index(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = self._fixture(
                root,
                card={
                    "name": "list-depts",
                    "status": "verified",
                    "sha256": _canon_hash(b"an older script version\n"),
                },
            )
            state = build_index(root, write=True, today=datetime.date(2026, 12, 17))
            self.assertEqual(state["verified_tools"][0]["status"], "verified")
            self.assertEqual(
                state["unverified_tools"],
                [
                    {
                        "name": "list-depts",
                        "path": "tools/scripts/list_depts.py",
                        "card_status": "verified",
                        "effective_status": "unverified_modified",
                    }
                ],
            )
            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("unverified_modified", index_md)
            self.assertIn("tools/scripts/list_depts.py", index_md)
            # Sanity: the fixture body hashes to something different.
            self.assertNotEqual(_canon_hash(body), _canon_hash(b"an older script version\n"))

    def test_matching_card_keeps_index_integrity_section_absent(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = self._fixture(root)
            (root / "tools" / "scripts" / "list_depts.meta.json").write_text(
                json.dumps(
                    {"name": "list-depts", "status": "verified", "sha256": _canon_hash(body)}
                )
                + "\n",
                encoding="utf-8",
            )

            build_index(root, write=True, today=datetime.date(2026, 12, 17))
            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertNotIn("unverified_modified", index_md)
            self.assertNotIn("Tool Integrity", index_md)

    def test_invalid_card_is_reported_not_trusted(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(
                root,
                card={"name": "list-depts", "status": "verified", "sha256": "not-hex"},
            )
            state = collect_book_state(root, today=datetime.date(2026, 12, 17))
            self.assertEqual(state["unverified_tools"], [])
            self.assertEqual(len(state["invalid_tool_cards"]), 1)
            self.assertEqual(
                state["invalid_tool_cards"][0]["card"],
                "tools/scripts/list_depts.meta.json",
            )
            self.assertTrue(state["invalid_tool_cards"][0]["error"])


class TestExclusionAwareIndexRender(unittest.TestCase):
    """v1.3 Wave C / C1-H1 G4 (packet h-adb0d5607abe): the rendered index must
    not carry push-excluded item NAMES — suppressed counts (``- (N excluded)``)
    replace them — so a committed ``.attic/index.md`` cannot smuggle excluded
    names past REFUSED_PUSH_SCOPE (auditor fact 3). Collection state is
    unchanged; only the render suppresses. Rebuild discipline: after a
    pull/merge-style workspace change, rebuilding refreshes the counts."""

    def test_excluded_items_render_as_suppressed_counts_not_names(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "inbox").mkdir()
            (root / "tools" / "drafts").mkdir(parents=True)
            (root / "workflows").mkdir()
            (root / "inbox" / "secret-plan.md").write_text("raw note\n", encoding="utf-8")
            (root / "tools" / "drafts" / "wip.py").write_text(
                "# status: draft\nprint(1)\n", encoding="utf-8"
            )
            (root / "workflows" / "onboard.md").write_text("# Onboard\n", encoding="utf-8")

            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            # excluded names absent ...
            self.assertNotIn("inbox/secret-plan.md", index_md)
            self.assertNotIn("tools/drafts/wip.py", index_md)
            # ... suppressed counts present ...
            self.assertIn("- (1 excluded)", index_md)
            # ... allowed items still render by name ...
            self.assertIn("workflows/onboard.md", index_md)
            # collection state unchanged (render-only change)
            state = build_index(root, write=False, today=datetime.date(2026, 12, 20))
            self.assertEqual(state["inbox_items"], ["inbox/secret-plan.md"])
            self.assertEqual(state["draft_scripts"], ["tools/drafts/wip.py"])

    def test_mixed_section_renders_visible_names_plus_suppressed_count(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "workflows").mkdir()
            (root / "workflows" / "allowed.md").write_text("# Allowed\n", encoding="utf-8")
            (root / "inbox").mkdir()
            (root / "inbox" / "hidden.md").write_text("capture\n", encoding="utf-8")
            # a section with visible items coexists with a fully-excluded
            # section rendering only its suppressed count
            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("workflows/allowed.md", index_md)
            self.assertNotIn("inbox/hidden.md", index_md)
            self.assertIn("- (1 excluded)", index_md)

    def test_rebuild_after_workspace_change_reflects_new_state(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "inbox").mkdir()
            (root / "inbox" / "note.md").write_text("n\n", encoding="utf-8")
            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            first = (root / ".attic" / "index.md").read_bytes()
            # pull/merge-style change: another excluded capture lands, then rebuild
            (root / "inbox" / "note2.md").write_text("n2\n", encoding="utf-8")
            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            second = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("- (2 excluded)", second)
            self.assertNotIn("inbox/note.md", second)
            self.assertNotIn("inbox/note2.md", second)
            # rebuild discipline: consecutive builds over an unchanged workspace
            # are byte-identical (deterministic render preserved)
            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            third = (root / ".attic" / "index.md").read_bytes()
            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            self.assertEqual(third, (root / ".attic" / "index.md").read_bytes())
            self.assertNotEqual(first, third)

    def test_empty_sections_render_none_without_exclusion_noise(self):
        from scripts.build_index import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            build_index(root, write=True, today=datetime.date(2026, 12, 20))
            index_md = (root / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("## Inbox", index_md)
            self.assertIn("- (none)", index_md)
            self.assertNotIn("excluded)", index_md)


# ---------------------------------------------------------------------------
# D2/R2 PHASE-2 (adjudicated packet h-c21f0e2eb3b5, H7-A / seeds 2+3 index
# side): per-catalog-row real-state marks — the Verified Tools count NEVER
# drops (honest-visibility policy); the breakdown LABELS deprecated/missing;
# marks live in a NEW additive state key + the existing Tool Integrity lane.
# ---------------------------------------------------------------------------

class TestCatalogRealStateMarks(unittest.TestCase):
    def _write_catalog(self, root: Path, rows: str) -> None:
        (root / "tools").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "catalog.md").write_text(
            "# Tools Catalog\n\n"
            "| Name | Path | Purpose | Safety | Status |\n"
            "| --- | --- | --- | --- | --- |\n" + rows,
            encoding="utf-8",
        )

    def test_missing_annotated_count_never_drops(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "real_tool.py").write_text('"""Real."""\n', encoding="utf-8")
            self._write_catalog(
                root,
                "| real-tool | `tools/scripts/real_tool.py` | Real tool | read-only | verified |\n"
                "| ghost-tool | `tools/scripts/ghost_tool.py` | Missing tool | read-only | verified |\n",
            )
            state = collect_book_state(root, today=datetime.date(2026, 12, 20))
            self.assertEqual(len(state["verified_tools"]), 2)  # count never drops
            self.assertEqual(
                state["catalog_marks"],
                [
                    {
                        "name": "ghost-tool",
                        "path": "tools/scripts/ghost_tool.py",
                        "declared_status": "verified",
                        "real_state": "missing",
                    }
                ],
            )

    def test_empty_corrupt_changed_marks(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "empty_tool.py").write_text("", encoding="utf-8")
            (root / "tools" / "scripts" / "bin_tool.py").write_bytes(b"\x00\x01binary")
            (root / "tools" / "scripts" / "chg_tool.py").write_text('"""Ch."""\n', encoding="utf-8")
            (root / "tools" / "scripts" / "chg_tool.meta.json").write_text(
                json.dumps(
                    {"name": "chg", "status": "verified", "sha256": _canon_hash(b"other bytes\n")}
                )
                + "\n",
                encoding="utf-8",
            )
            self._write_catalog(
                root,
                "| empty-tool | `tools/scripts/empty_tool.py` | Empty | read-only | verified |\n"
                "| bin-tool | `tools/scripts/bin_tool.py` | Binary | read-only | verified |\n"
                "| chg-tool | `tools/scripts/chg_tool.py` | Changed | read-only | verified |\n",
            )
            state = collect_book_state(root, today=datetime.date(2026, 12, 20))
            marks = {m["path"]: m["real_state"] for m in state["catalog_marks"]}
            self.assertEqual(
                marks,
                {
                    "tools/scripts/empty_tool.py": "empty",
                    "tools/scripts/bin_tool.py": "unreadable-corrupt",
                    "tools/scripts/chg_tool.py": "present-changed",
                },
            )
            # the card-layer lane stays as it is (changed ≡ unverified_modified)
            self.assertEqual(len(state["unverified_tools"]), 1)

    def test_matching_and_legacy_cards_carry_no_mark(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = '"""Ok."""\n'
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "ok_tool.py").write_text(body, encoding="utf-8")
            (root / "tools" / "scripts" / "ok_tool.meta.json").write_text(
                json.dumps(
                    {"name": "ok", "status": "verified", "sha256": _canon_hash(body.encode("utf-8"))}
                )
                + "\n",
                encoding="utf-8",
            )
            (root / "tools" / "scripts" / "legacy_tool.py").write_text(body, encoding="utf-8")
            (root / "tools" / "scripts" / "legacy_tool.meta.json").write_text(
                json.dumps({"name": "legacy", "status": "verified"}) + "\n", encoding="utf-8"
            )
            self._write_catalog(
                root,
                "| ok-tool | `tools/scripts/ok_tool.py` | Ok | read-only | verified |\n"
                "| legacy-tool | `tools/scripts/legacy_tool.py` | Legacy | read-only | verified |\n",
            )
            state = collect_book_state(root, today=datetime.date(2026, 12, 20))
            self.assertEqual(state["catalog_marks"], [])  # honest gap — no invented baseline

    def test_breakdown_and_lane_render(self):
        from scripts.build_index import collect_book_state, render_index_markdown

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "old_tool.py").write_text('"""Old."""\n', encoding="utf-8")
            self._write_catalog(
                root,
                "| ghost-tool | `tools/scripts/ghost_tool.py` | Missing | read-only | verified |\n"
                "| old-tool | `tools/scripts/old_tool.py` | Old | read-only | deprecated |\n",
            )
            state = collect_book_state(root, today=datetime.date(2026, 12, 20))
            index_md = render_index_markdown(state)
            self.assertIn("| Verified tools | 2 |", index_md)  # count stays
            self.assertIn("| ... of which missing | 1 |", index_md)  # labeled breakdown
            self.assertIn("| ... of which deprecated | 1 |", index_md)
            self.assertIn("[missing]", index_md)  # Tool Integrity lane mark
            self.assertIn("[deprecated]", index_md)  # declared label untouched

    def test_clean_workspace_marks_empty_and_render_unchanged(self):
        from scripts.build_index import collect_book_state, render_index_markdown

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "ok_tool.py").write_text('"""Ok."""\n', encoding="utf-8")
            self._write_catalog(
                root, "| ok-tool | `tools/scripts/ok_tool.py` | Ok | read-only | verified |\n"
            )
            state = collect_book_state(root, today=datetime.date(2026, 12, 20))
            self.assertEqual(state["catalog_marks"], [])
            index_md = render_index_markdown(state)
            self.assertNotIn("of which", index_md)
            self.assertNotIn("Tool Integrity", index_md)


class TestAgentBookOpenTasks(unittest.TestCase):
    """D3/O1 family (e), adjudicated F5-A (packet h-adea16f97d7b): open_tasks
    counts the AGENT book (open + in-flight) via the sanctioned read_entries;
    the DIAG book keeps open_probes ONLY; the user book NEVER reaches the
    counter (privacy boundary — the adversarial pin lives in
    test_common_and_privacy.TestUserBookPrivacyBoundary)."""

    def _root(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / "experience").mkdir(parents=True)
        return root

    def _write_agent_book(self, root: Path, rows: str) -> None:
        (root / "tasks").mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "agent.md").write_text(
            "# Agent Task Book\n\n" + rows, encoding="utf-8"
        )

    def test_open_plus_in_flight_count(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._write_agent_book(
                root,
                "- [ ] [agent @ 2026-12-20 10:00] Open one\n"
                "- [>] [agent @ 2026-12-20 10:05] In-flight one\n"
                "- [x] [agent @ 2026-12-20 10:06] Done one\n"
                "- [x] [agent @ 2026-12-20 10:07] Done two\n",
            )
            state = collect_book_state(root)
            self.assertEqual(state["open_tasks"], 2)  # open + in-flight
            self.assertEqual(state["open_probes"], 0)

    def test_missing_book_self_seeds_zero(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            state = collect_book_state(root)
            self.assertEqual(state["open_tasks"], 0)
            self.assertFalse((root / "tasks" / "agent.md").exists())  # read never writes

    def test_malformed_book_best_effort_zero(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._write_agent_book(root, "- [ ] [malformed row without bracket]\n")
            state = collect_book_state(root)  # never raises
            self.assertEqual(state["open_tasks"], 0)

    def test_diag_book_feeds_probes_only(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            (root / "experience" / "tasks.md").write_text(
                "- [ ] [PROBE] Hypothesis one\n"
                "- [ ] [FIX] Remediation two\n"
                "- [x] [CLOSED] Done three\n",
                encoding="utf-8",
            )
            state = collect_book_state(root)
            self.assertEqual(state["open_tasks"], 0)  # DIAG rows no longer counted
            self.assertEqual(state["open_probes"], 1)  # [PROBE] only

    def test_user_book_never_counts(self):
        from scripts.build_index import collect_book_state

        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._write_agent_book(
                root, "- [ ] [agent @ 2026-12-20 10:00] Agent task\n"
            )
            (root / "tasks" / "user.md").write_text(
                "# User Task Book\n\n"
                + "".join(
                    f"- [ ] [user @ 2026-12-20 11:0{i}] Personal item {i}\n"
                    for i in range(3)
                ),
                encoding="utf-8",
            )
            state = collect_book_state(root)
            self.assertEqual(state["open_tasks"], 1)  # user rows leak nowhere

    def test_rendered_tasks_section_attributes_each_source(self):
        """v1.4 item 10 (operator adjudication): the rendered "Tasks &
        Probes" section must attribute EACH metric to its own book — the
        canonical tasks source is tasks/agent.md (adjudicated F5-A), the
        probes source is experience/tasks.md. The single ambiguous
        "- Source: `experience/tasks.md`" line misattributed the tasks
        count and is retired."""
        from scripts.build_index import collect_book_state, render_index_markdown

        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._write_agent_book(
                root,
                "- [ ] [agent @ 2026-12-20 10:00] Open one\n"
                "- [ ] [agent @ 2026-12-20 10:01] Open two\n"
                "- [>] [agent @ 2026-12-20 10:02] In-flight one\n",
            )
            (root / "experience" / "tasks.md").write_text(
                "- [ ] [PROBE] Hypothesis one\n", encoding="utf-8"
            )
            state = collect_book_state(root)
            self.assertEqual(state["open_tasks"], 3)
            self.assertEqual(state["open_probes"], 1)
            index_md = render_index_markdown(state)
            self.assertIn("- Open tasks: 3 (`tasks/agent.md`)", index_md)
            self.assertIn("- Open probes: 1 (`experience/tasks.md`)", index_md)
            self.assertNotIn("- Source: `experience/tasks.md`", index_md)


if __name__ == "__main__":
    unittest.main()
