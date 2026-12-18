"""Contract tests for the deterministic attic recall tool (scripts/recall.py).

Covers: section structure, stable experience IDs, budget accounting,
determinism, unicode matching, and adversarial inputs (empty query,
zero/huge/negative budget, missing root, malformed files, no-match).
"""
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

SECTION_KEYS = [
    "RELEVANT TOOLS",
    "RELEVANT KNOWLEDGE",
    "KNOWN PITFALLS",
    "PREVIOUS SOLUTIONS",
]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run_main(argv):
    """Run recall.main(argv), returning (rc, stdout, stderr)."""
    from scripts.recall import main

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = main(argv)
    return rc, out.getvalue(), err.getvalue()


_SOLUTIONS_HEADER = (
    "# Verified Solutions\n\n"
    "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
    "| Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- |\n"
)

_FAILURES_HEADER = (
    "# Failed Approaches & Lessons\n\n"
    "Record dead ends and rejected fixes via `.attic/scripts/record_exp.py --kind failure` "
    "so they are not repeated.\n\n"
    "| Date | Category | Target | Attempted Approach | Why It Failed / Lesson |\n"
    "| --- | --- | --- | --- | --- |\n"
)

_OBSERVATIONS_HEADER = (
    "# Observations & Quirks\n\n"
    "Record runtime quirks, undocumented behaviors, and workarounds via "
    "`.attic/scripts/record_exp.py --kind observation`.\n\n"
    "| Date | Category | Path / Component | Issue / Quirk | Workaround / Solution |\n"
    "| --- | --- | --- | --- | --- |\n"
)


def _workspace_a(root: Path) -> None:
    """Representative deployed attic workspace with deterministic fixtures."""
    _write(root / ".attic" / "attic.json", json.dumps({"schema_version": 1, "harnesses": ["test"]}) + "\n")
    # NOTE: .attic/index.md intentionally absent — recall must not depend on it.

    _write(
        root / "tools" / "catalog.md",
        "# Verified Tools Catalog\n\n"
        "| Name | Path | Purpose | Safety | Status |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| list-depts | `tools/scripts/list_depts.py` | List zephyrshelf units | read-only | verified |\n"
        "| audit-net | `tools/scripts/audit_net.py` | Check quarknet routes | read-only | verified |\n",
    )
    _write(
        root / "tools" / "scripts" / "list_depts.py",
        '"""List zephyrshelf units from the directory service."""\nprint("ok")\n',
    )
    _write(
        root / "tools" / "scripts" / "audit_net.py",
        '"""Check quarknet routes for loops."""\nprint("ok")\n',
    )
    _write(
        root / "tools" / "scripts" / "README.md",
        "# Tools\n\nDirectory guide mentioning zephyrshelf and quarknet.\n",
    )
    _write(root / "tools" / "drafts" / "pc_stats.py", "# status: draft\ndef main():\n    pass\n")
    (root / "tools" / "utilities").mkdir(parents=True, exist_ok=True)

    _write(
        root / "knowledge" / "organization" / "README.md",
        "# Organization\n\nDirectory guide mentioning zephyrshelf.\n",
    )
    _write(
        root / "knowledge" / "organization" / "departments.md",
        "---\nkind: note\ntitle: Zephyrshelf Departments\n---\n"
        "# Departments\n\nMap zephyrshelf units onto departments and cost centers.\n",
    )

    _write(
        root / "workflows" / "onboard_workstation.md",
        "# Onboard Workstation\n\nProvision the quarknet endpoint and register the asset in zephyrshelf.\n",
    )

    _write(
        root / "experience" / "solutions.md",
        _SOLUTIONS_HEADER
        + "| 2026-12-10 | [runtime] | tools/scripts/list_depts.py | zephyrshelf timeout on large org charts | raise the timeout and retry once |\n"
        + "| 2026-12-11 | [network] | SOL-042 quarknet segment | quarknet broadcast loop | split the subnet in two |\n",
    )
    _write(
        root / "experience" / "failures.md",
        _FAILURES_HEADER
        + "| 2026-12-12 | [network] | tools/scripts/audit_net.py | bulk quarknet scan | rate-limited and blocked |\n",
    )
    _write(
        root / "experience" / "observations.md",
        _OBSERVATIONS_HEADER
        + "| 2026-12-13 | [runtime] | directory service | zephyrshelf paging is case-sensitive | normalize the query before searching |\n",
    )


class TestRecallSectionsAndIds(unittest.TestCase):
    def test_zephyrshelf_query_hits_all_four_sections(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "zephyrshelf", budget=10_000)

            self.assertEqual(payload["status"], "OK")
            self.assertEqual(list(payload["sections"].keys()), SECTION_KEYS)

            tools = payload["sections"]["RELEVANT TOOLS"]
            tool_paths = [entry["path"] for entry in tools]
            self.assertEqual(tool_paths.count("tools/scripts/list_depts.py"), 1)
            list_depts = next(e for e in tools if e["path"] == "tools/scripts/list_depts.py")
            self.assertEqual(list_depts["id"], "list-depts")
            self.assertEqual(list_depts["status"], "verified")
            self.assertGreater(list_depts["score"], 0)
            self.assertIn("zephyrshelf", list_depts["snippet"].lower())

            knowledge = payload["sections"]["RELEVANT KNOWLEDGE"]
            k_paths = [e["path"] for e in knowledge]
            self.assertIn("knowledge/organization/departments.md", k_paths)
            self.assertIn("workflows/onboard_workstation.md", k_paths)
            dept = next(e for e in knowledge if e["path"] == "knowledge/organization/departments.md")
            self.assertEqual(dept["kind"], "note")
            self.assertEqual(dept["title"], "Zephyrshelf Departments")
            wf = next(e for e in knowledge if e["path"] == "workflows/onboard_workstation.md")
            self.assertEqual(wf["kind"], "workflow")

            pitfalls = payload["sections"]["KNOWN PITFALLS"]
            self.assertEqual([e["id"] for e in pitfalls], ["OBS-001"])
            self.assertEqual(pitfalls[0]["path"], "experience/observations.md")
            self.assertEqual(pitfalls[0]["kind"], "observation")

            solutions = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in solutions], ["SOL-001"])
            self.assertEqual(solutions[0]["kind"], "solution")
            self.assertIn("timeout", solutions[0]["snippet"])

    def test_quarknet_query_keeps_explicit_id_and_finds_failure(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "quarknet", budget=10_000)

            tools = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual([e["id"] for e in tools], ["audit-net"])

            pitfalls = payload["sections"]["KNOWN PITFALLS"]
            self.assertEqual([e["id"] for e in pitfalls], ["FAIL-001"])

            solutions = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in solutions], ["SOL-042"])

    def test_explicit_id_in_query_gets_boost(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "sol-042", budget=10_000)
            solutions = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in solutions], ["SOL-042"])
            self.assertGreaterEqual(solutions[0]["score"], 10)

    def test_directory_readmes_fenced_rows_and_headers_are_never_recalled(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "zephyrshelf", budget=100_000)
            for entries in payload["sections"].values():
                for entry in entries:
                    self.assertFalse(
                        entry["path"].endswith("README.md"),
                        f"directory README leaked into recall: {entry['path']}",
                    )

            # Table header cells (Date/Category/...) must not surface as entries.
            header_payload = recall_workspace(root, "Date", budget=100_000)
            for section in header_payload["sections"].values():
                self.assertEqual(section, [], "table header row leaked into recall")

            # Fenced fake table rows must be ignored.
            fenced = (
                _OBSERVATIONS_HEADER
                + "```markdown\n"
                + "| 2026-12-14 | [fake] | ghostrow target | ghostrow inside fence | ghostrow workaround |\n"
                + "```\n"
            )
            _write(root / "experience" / "observations.md", fenced)
            ghost = recall_workspace(root, "ghostrow", budget=10_000)
            for entries in ghost["sections"].values():
                self.assertEqual(entries, [])

    def test_drafts_are_recalled_with_draft_status(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "stats", budget=10_000)
            tools = payload["sections"]["RELEVANT TOOLS"]
            draft = next(e for e in tools if e["path"] == "tools/drafts/pc_stats.py")
            self.assertEqual(draft["status"], "draft")
            self.assertEqual(draft["id"], "pc_stats")


class TestMetaCards(unittest.TestCase):
    def test_valid_meta_card_supplies_purpose_status_and_tags(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "tools" / "scripts" / "widget_tool.py",
                "def main():\n    pass\n",
            )
            _write(
                root / "tools" / "scripts" / "widget_tool.meta.json",
                json.dumps(
                    {
                        "name": "widget-tool",
                        "status": "verified",
                        "purpose": "Report zephyrwidget stats",
                        "tags": ["widgets"],
                    }
                )
                + "\n",
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            tools = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual(len(tools), 1)
            entry = tools[0]
            self.assertEqual(entry["path"], "tools/scripts/widget_tool.py")
            self.assertEqual(entry["id"], "widget-tool")
            self.assertEqual(entry["status"], "verified")
            self.assertIn("zephyrwidget", entry["snippet"].lower())

    def test_malformed_meta_card_is_skipped_but_tool_still_recalled(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "tools" / "scripts" / "broken_tool.py",
                '"""Works fine with zephyrwidget data."""\n',
            )
            _write(root / "tools" / "scripts" / "broken_tool.meta.json", "{{{ not json")
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            tools = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual([e["path"] for e in tools], ["tools/scripts/broken_tool.py"])
            self.assertIn("tools/scripts/broken_tool.meta.json", payload["skipped_files"])


class TestBudget(unittest.TestCase):
    def _bulk_workspace(self, root: Path, pages: int = 40) -> None:
        for n in range(pages):
            _write(
                root / "knowledge" / "notes" / f"page{n:02d}.md",
                "---\nkind: note\ntitle: Recall probe page {0:02d}\n---\n"
                "# Page {0:02d}\n\n"
                "recallterm hit number {0:02d} with filler words to make the snippet long.\n".format(n),
            )

    def test_zero_budget_emits_no_entry_content(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            payload = recall_workspace(root, "recallterm", budget=0)
            total = sum(len(e["snippet"]) for s in payload["sections"].values() for e in s)
            self.assertEqual(total, 0)
            for entries in payload["sections"].values():
                self.assertEqual(entries, [])
            self.assertGreater(payload["dropped_by_budget"], 0)

    def test_huge_budget_emits_all_matches(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            payload = recall_workspace(root, "recallterm", budget=10**9)
            emitted = [e for s in payload["sections"].values() for e in s]
            self.assertEqual(len(emitted), 40)
            self.assertEqual(payload["dropped_by_budget"], 0)
            self.assertEqual(emitted[0]["path"], "knowledge/notes/page00.md")

    def test_budget_caps_total_snippet_chars_and_packs_in_section_order(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            payload = recall_workspace(root, "recallterm", budget=300)
            emitted = [e for s in payload["sections"].values() for e in s]
            total = sum(len(e["snippet"]) for e in emitted)
            self.assertLessEqual(total, 300)
            self.assertGreaterEqual(len(emitted), 1)
            self.assertLess(len(emitted), 40)
            self.assertEqual(payload["dropped_by_budget"], 40 - len(emitted))

    def test_small_budget_fills_first_section_only(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            # Only the RELEVANT TOOLS entry ("List zephyrshelf units", 22 chars) fits in 25.
            payload = recall_workspace(root, "zephyrshelf", budget=25)
            tools = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual([e["path"] for e in tools], ["tools/scripts/list_depts.py"])
            for section in ("RELEVANT KNOWLEDGE", "KNOWN PITFALLS", "PREVIOUS SOLUTIONS"):
                self.assertEqual(payload["sections"][section], [])
            self.assertGreater(payload["dropped_by_budget"], 0)

    def test_snippet_is_capped_at_240_chars(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            long_line = "recallterm " + ("filler " * 100)
            _write(
                root / "knowledge" / "notes" / "long.md",
                "---\nkind: note\n---\n# Long\n\n" + long_line + "\n",
            )
            payload = recall_workspace(root, "recallterm", budget=10_000)
            entries = payload["sections"]["RELEVANT KNOWLEDGE"]
            self.assertEqual(len(entries), 1)
            self.assertLessEqual(len(entries[0]["snippet"]), 240)

    def test_negative_budget_rejected_by_api_and_cli(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                recall_workspace(root, "anything", budget=-1)
            rc, _out, err = _run_main(["--query", "anything", "--root", str(root), "--budget", "-5"])
            self.assertEqual(rc, 2)
            self.assertIn("[RECALL-ERROR]", err)

    def test_non_integer_budget_exits_with_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(SystemExit) as ctx:
                _run_main(["--query", "anything", "--root", str(root), "--budget", "abc"])
            self.assertEqual(ctx.exception.code, 2)


class TestAdversarialInputs(unittest.TestCase):
    def test_missing_query_exits_with_usage_error(self):
        with self.assertRaises(SystemExit) as ctx:
            _run_main([])
        self.assertEqual(ctx.exception.code, 2)

    def test_empty_and_whitespace_queries_are_fail_closed(self):
        rc, _out, err = _run_main(["--query", ""])
        self.assertEqual(rc, 2)
        self.assertIn("[RECALL-ERROR]", err)

        rc, _out, err = _run_main(["--query", "   "])
        self.assertEqual(rc, 2)
        self.assertIn("[RECALL-ERROR]", err)

        rc, out, _err = _run_main(["--query", "", "--json"])
        self.assertEqual(rc, 2)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "ERROR")
        self.assertEqual(payload["rc"], 2)

    def test_missing_root_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            rc, _out, err = _run_main(["--query", "x", "--root", str(missing)])
            self.assertEqual(rc, 2)
            self.assertIn("[RECALL-ERROR]", err)

    def test_empty_workspace_yields_empty_sections_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rc, out, _err = _run_main(["--query", "anything", "--root", str(root), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "OK")
            self.assertEqual(list(payload["sections"].keys()), SECTION_KEYS)
            for entries in payload["sections"].values():
                self.assertEqual(entries, [])
            self.assertEqual(payload["skipped_files"], [])

    def test_no_match_query_returns_empty_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc, out, _err = _run_main(["--query", "zzqxwy", "--root", str(root), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "OK")
            for entries in payload["sections"].values():
                self.assertEqual(entries, [])
            self.assertEqual(payload["dropped_by_budget"], 0)

    def test_malformed_files_never_crash_and_are_reported_as_skipped(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "tools" / "scripts" / "broken_tool.py", '"""Works fine with zephyrwidget."""\n')
            _write(root / "tools" / "scripts" / "broken_tool.meta.json", "{{{ not json")
            (root / "knowledge" / "organization").mkdir(parents=True, exist_ok=True)
            (root / "knowledge" / "organization" / "corrupt.md").write_bytes(b"\xff\xfe\x00\x01binary junk")
            _write(
                root / "knowledge" / "organization" / "good.md",
                "---\nkind: note\ntitle: Good Zephyrgarden Page\n---\n# Good\n\nZephyrgarden notes.\n",
            )
            (root / ".attic").mkdir(parents=True, exist_ok=True)
            (root / ".attic" / "index.md").write_bytes(b"\x00\x01garbage index")
            _write(root / "tools" / "catalog.md", "| ??? | not-a-tool\nrandom text\n")

            payload = recall_workspace(root, "zephyrgarden", budget=10_000)
            knowledge = payload["sections"]["RELEVANT KNOWLEDGE"]
            self.assertEqual([e["path"] for e in knowledge], ["knowledge/organization/good.md"])
            self.assertEqual(
                payload["skipped_files"],
                ["knowledge/organization/corrupt.md", "tools/scripts/broken_tool.meta.json"],
            )
            widget = recall_workspace(root, "zephyrwidget", budget=10_000)
            self.assertEqual(
                [e["path"] for e in widget["sections"]["RELEVANT TOOLS"]],
                ["tools/scripts/broken_tool.py"],
            )

    def test_unicode_queries_match_casefolded_and_cjk_content(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "knowledge" / "organization" / "hr.md",
                "---\nkind: note\ntitle: Отдел кадров\n---\n# HR\n\nПолитики отдела и учёта.\n",
            )
            _write(
                root / "knowledge" / "environment" / "printer.md",
                "---\nkind: note\ntitle: 打印机维护\n---\n# Printer\n\n处理打印队列故障。\n",
            )
            ru = recall_workspace(root, "ОТДЕЛ", budget=10_000)
            ru_paths = [e["path"] for e in ru["sections"]["RELEVANT KNOWLEDGE"]]
            self.assertIn("knowledge/organization/hr.md", ru_paths)

            zh = recall_workspace(root, "打印", budget=10_000)
            zh_paths = [e["path"] for e in zh["sections"]["RELEVANT KNOWLEDGE"]]
            self.assertIn("knowledge/environment/printer.md", zh_paths)


class TestCliConventions(unittest.TestCase):
    def test_json_payload_shape_and_rc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc, out, _err = _run_main(["--query", "zephyrshelf", "--root", str(root), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "OK")
            self.assertEqual(payload["rc"], 0)
            self.assertEqual(payload["query"], "zephyrshelf")
            self.assertEqual(payload["budget"], 4000)
            self.assertEqual(Path(payload["root"]).resolve(), root.resolve())
            self.assertEqual(list(payload["sections"].keys()), SECTION_KEYS)
            self.assertIn("dropped_by_budget", payload)
            self.assertIn("skipped_files", payload)

    def test_text_mode_prints_all_section_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc, out, _err = _run_main(["--query", "zephyrshelf", "--root", str(root)])
            self.assertEqual(rc, 0)
            for header in SECTION_KEYS:
                self.assertIn(header, out)
            self.assertIn("list-depts", out)

            rc2, out2, _err2 = _run_main(["--query", "zzqxwy", "--root", str(root)])
            self.assertEqual(rc2, 0)
            self.assertIn("(none)", out2)

    def test_repeated_runs_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc1, out1, _ = _run_main(["--query", "zephyrshelf", "--root", str(root), "--json"])
            rc2, out2, _ = _run_main(["--query", "zephyrshelf", "--root", str(root), "--json"])
            self.assertEqual((rc1, out1), (rc2, out2))
            self.assertEqual(rc1, 0)

    def test_root_option_respected_over_cwd_detection(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            filled = Path(tmp) / "attic"
            filled.mkdir()
            _workspace_a(filled)
            payload = recall_workspace(filled, "zephyrshelf", budget=10_000)
            self.assertEqual(Path(payload["root"]).resolve(), filled.resolve())
            total = sum(len(s) for s in payload["sections"].values())
            self.assertGreater(total, 0)


def _canon_hash(data: bytes) -> str:
    """Independent contract hash: canonical line endings (CRLF/CR -> LF), then SHA-256."""
    import hashlib

    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


class TestToolCardIntegrity(unittest.TestCase):
    """Backlog item 6: lifecycle cards with SHA-256 integrity invalidation.

    Contract: a card whose ``sha256`` diverges from the on-disk canonical
    script hash downgrades a declared ``verified`` status to
    ``unverified_modified`` in recall; ``deprecated`` is surfaced as-is;
    schema-malformed cards fail closed (reported in ``skipped_files``,
    never trusted, never crashing the recall).
    """

    def _tool_with_card(self, root: Path, *, script_bytes: bytes, card: dict):
        script_rel = "tools/scripts/zg_tool.py"
        (root / "tools" / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "scripts" / "zg_tool.py").write_bytes(script_bytes)
        (root / "tools" / "scripts" / "zg_tool.meta.json").write_text(
            json.dumps(card) + "\n", encoding="utf-8"
        )
        return script_rel

    def test_stale_sha256_downgrades_verified_to_unverified_modified(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = b'"""Zephyrwidget tool."""\nprint("zg")\n'
            self._tool_with_card(
                root,
                script_bytes=body,
                card={
                    "name": "zg-tool",
                    "status": "verified",
                    "sha256": _canon_hash(b"an older version of the script\n"),
                },
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["status"], "unverified_modified")

    def test_matching_sha256_keeps_verified(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = b'"""Zephyrwidget tool."""\nprint("zg")\n'
            self._tool_with_card(
                root,
                script_bytes=body,
                card={"name": "zg-tool", "status": "verified", "sha256": _canon_hash(body)},
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["status"], "verified")

    def test_sha256_is_crlf_lf_stable(self):
        from scripts._toolcards import canonical_sha256

        with tempfile.TemporaryDirectory() as tmp:
            lf = Path(tmp) / "lf.py"
            crlf = Path(tmp) / "crlf.py"
            lf.write_bytes(b"print('a')\nprint('b')\n")
            crlf.write_bytes(b"print('a')\r\nprint('b')\r\n")
            self.assertEqual(canonical_sha256(lf), canonical_sha256(crlf))
            self.assertEqual(canonical_sha256(lf), _canon_hash(b"print('a')\nprint('b')\n"))

        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = b'"""Zephyrwidget tool."""\r\nprint("zg")\r\n'
            self._tool_with_card(
                root,
                script_bytes=body,
                # Card hashed from the LF-normalized bytes of the same script.
                card={
                    "name": "zg-tool",
                    "status": "verified",
                    "sha256": _canon_hash(b'"""Zephyrwidget tool."""\nprint("zg")\n'),
                },
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["status"], "verified")

    def test_deprecated_status_is_surfaced_as_declared(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = b'"""Zephyrwidget tool."""\n'
            self._tool_with_card(
                root,
                script_bytes=body,
                card={"name": "zg-tool", "status": "deprecated", "sha256": _canon_hash(body)},
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["status"], "deprecated")

    def test_card_overrides_stale_catalog_verified_status(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "tools" / "catalog.md",
                "# Verified Tools Catalog\n\n"
                "| Name | Path | Purpose | Safety | Status |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| zg-tool | `tools/scripts/zg_tool.py` | Zephyrwidget stats | read-only | verified |\n",
            )
            body = b'"""Zephyrwidget tool."""\n'
            self._tool_with_card(
                root,
                script_bytes=body,
                card={
                    "name": "zg-tool",
                    "status": "verified",
                    "sha256": _canon_hash(b"different bytes\n"),
                },
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entries = [e for e in payload["sections"]["RELEVANT TOOLS"] if e["id"] == "zg-tool"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["status"], "unverified_modified")

    def test_verified_card_without_script_on_disk_is_unverified_modified(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "tools" / "catalog.md",
                "# Verified Tools Catalog\n\n"
                "| Name | Path | Purpose | Safety | Status |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| zg-tool | `tools/scripts/zg_tool.py` | Zephyrwidget stats | read-only | verified |\n",
            )
            (root / "tools" / "scripts").mkdir(parents=True, exist_ok=True)
            (root / "tools" / "scripts" / "zg_tool.meta.json").write_text(
                json.dumps({"name": "zg-tool", "status": "verified", "sha256": "ab" * 32}) + "\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entries = [e for e in payload["sections"]["RELEVANT TOOLS"] if e["id"] == "zg-tool"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["status"], "unverified_modified")

    def test_schema_malformed_cards_fail_closed_into_skipped_files(self):
        from scripts.recall import recall_workspace

        cases = {
            "bad_status_tool": {"name": "x", "status": "banana"},
            "bad_hash_tool": {"name": "x", "status": "verified", "sha256": "XYZ"},
            "missing_status_tool": {"name": "x", "version": "1.0.0"},
            "not_object_tool": [1, 2, 3],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for stem, card in cases.items():
                script = root / "tools" / "scripts" / f"{stem}.py"
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_text(f'"""Zephyrwidget fallback {stem}."""\n', encoding="utf-8")
                card_file = root / "tools" / "scripts" / f"{stem}.meta.json"
                if isinstance(card, list):
                    card_file.write_text(json.dumps(card), encoding="utf-8")
                else:
                    card_file.write_text(json.dumps(card), encoding="utf-8")
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            self.assertEqual(payload["skipped_files"], sorted(
                f"tools/scripts/{stem}.meta.json" for stem in cases
            ))
            entries = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual(len(entries), len(cases))
            for entry in entries:
                # Fail closed: no card-declared status is ever trusted.
                self.assertEqual(entry["status"], "unregistered")

    def test_legacy_card_without_sha256_keeps_declared_status(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = b'"""Zephyrwidget legacy card."""\n'
            self._tool_with_card(
                root,
                script_bytes=body,
                card={"name": "zg-tool", "status": "verified", "purpose": "legacy no-hash card"},
            )
            payload = recall_workspace(root, "zephyrwidget", budget=10_000)
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["status"], "verified")


if __name__ == "__main__":
    unittest.main()