"""Contract tests for the deterministic attic recall tool (scripts/recall.py).

Covers: section structure, stable experience IDs, budget accounting,
determinism, unicode matching, and adversarial inputs (empty query,
zero/huge/negative budget, missing root, malformed files, no-match).
"""
import datetime
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# A42 registry self-sandboxing (H18 INFO-1): every direct invocation gets a
# per-process temp trust registry — the shared user profile is never touched.
import sys as _sys
from pathlib import Path as _Path

_A42_ROOT = _Path(__file__).resolve().parents[1]
if str(_A42_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_A42_ROOT))
from tests._registry_sandbox import install as _reg_install, restore as _reg_restore


def setUpModule():
    """A42: install the per-process registry sandbox BEFORE any test runs."""
    _reg_install()


def tearDownModule():
    """A42: restore the env exactly and remove the sandbox temp dir."""
    _reg_restore()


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


# B1/M1 phase-2 (adjudicated P2): canonical books carry a dedicated LEADING
# ID column; identity comes from that column ONLY (separation rule).
_SOLUTIONS_HEADER = (
    "# Verified Solutions\n\n"
    "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
    "| ID | Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)

_FAILURES_HEADER = (
    "# Failed Approaches & Lessons\n\n"
    "Record dead ends and rejected fixes via `.attic/scripts/record_exp.py --kind failure` "
    "so they are not repeated.\n\n"
    "| ID | Date | Category | Target | Attempted Approach | Why It Failed / Lesson |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)

_OBSERVATIONS_HEADER = (
    "# Observations & Quirks\n\n"
    "Record runtime quirks, undocumented behaviors, and workarounds via "
    "`.attic/scripts/record_exp.py --kind observation`.\n\n"
    "| ID | Date | Category | Path / Component | Issue / Quirk | Workaround / Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)

# Legacy 5-column headers (pre-B1 format) — pinned for the backward-compat
# path: unmigrated books keep derived IDs, flagged as legacy (adjudicated P4).
_LEGACY_SOLUTIONS_HEADER = (
    "# Verified Solutions\n\n"
    "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
    "| Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- |\n"
)

_LEGACY_FAILURES_HEADER = (
    "# Failed Approaches & Lessons\n\n"
    "Record dead ends and rejected fixes via `.attic/scripts/record_exp.py --kind failure` "
    "so they are not repeated.\n\n"
    "| Date | Category | Target | Attempted Approach | Why It Failed / Lesson |\n"
    "| --- | --- | --- | --- | --- |\n"
)

_LEGACY_OBSERVATIONS_HEADER = (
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

    # ID-column books; the SOL-042 mention in the target cell is preserved
    # deliberately — under the separation rule it is searchable TEXT only.
    _write(
        root / "experience" / "solutions.md",
        _SOLUTIONS_HEADER
        + "| SOL-0001 | 2026-12-10 | [runtime] | tools/scripts/list_depts.py | zephyrshelf timeout on large org charts | raise the timeout and retry once |\n"
        + "| SOL-0002 | 2026-12-11 | [network] | SOL-042 quarknet segment | quarknet broadcast loop | split the subnet in two |\n",
    )
    _write(
        root / "experience" / "failures.md",
        _FAILURES_HEADER
        + "| FAIL-0001 | 2026-12-12 | [network] | tools/scripts/audit_net.py | bulk quarknet scan | rate-limited and blocked |\n",
    )
    _write(
        root / "experience" / "observations.md",
        _OBSERVATIONS_HEADER
        + "| OBS-0001 | 2026-12-13 | [runtime] | directory service | zephyrshelf paging is case-sensitive | normalize the query before searching |\n",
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
            self.assertEqual([e["id"] for e in pitfalls], ["OBS-0001"])
            self.assertEqual(pitfalls[0]["path"], "experience/observations.md")
            self.assertEqual(pitfalls[0]["kind"], "observation")

            solutions = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in solutions], ["SOL-0001"])
            self.assertEqual(solutions[0]["kind"], "solution")
            self.assertIn("timeout", solutions[0]["snippet"])

    def test_quarknet_query_finds_failure_and_mention_keeps_own_identity(self):
        """Adjudicated rewrite (was: test_quarknet_query_keeps_explicit_id_and_finds_failure,
        which pinned the DEFECT — a "SOL-042" mention in the target cell conferred
        the SOL-042 identity). Under the separation rule the row keeps its own
        ID-column identity; the mention is searchable text only."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "quarknet", budget=10_000)

            tools = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual([e["id"] for e in tools], ["audit-net"])

            pitfalls = payload["sections"]["KNOWN PITFALLS"]
            self.assertEqual([e["id"] for e in pitfalls], ["FAIL-0001"])

            solutions = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in solutions], ["SOL-0002"])
            self.assertEqual(solutions[0]["id_source"], "column")
            for entry in solutions:
                self.assertNotEqual(entry["id"], "SOL-042")

    def test_explicit_id_in_query_gets_boost(self):
        """Adjudicated rewrite (was: query "sol-042" boosting the mention-derived
        SOL-042 identity — the defect amplified by the query side). The boost now
        keys the real ID-column identity; a bare mention query text-matches the
        row but never confers its identity."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "sol-0002", budget=10_000)
            solutions = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in solutions], ["SOL-0002"])
            self.assertGreaterEqual(solutions[0]["score"], 10)

            mention = recall_workspace(root, "sol-042", budget=10_000)
            mention_sols = mention["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in mention_sols], ["SOL-0002"])
            self.assertNotEqual(mention_sols[0]["id"], "SOL-042")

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


class TestAnswerRenderBudget(unittest.TestCase):
    """v1.4 Bug 3 (h-453151f67faf): the answer-cap budget must measure the
    render the CLI ACTUALLY EMITS (compact-aware — the compact render ADDS
    provenance lines and DROPS the status line/(none) padding, so it is NOT
    uniformly smaller), and a structural floor over budget must surface as an
    HONEST over-limit flag — never a silent excess. The drop/tie ordering was
    probed in Phase-Zero and MATCHES the documented contract (score-first;
    ties drop the last position of the last section) — pinned below as a
    regression guard (the triage suspicion is REFUTED; no ordering fix).
    """

    def _bulk_workspace(self, root: Path, pages: int = 6) -> None:
        for n in range(pages):
            _write(
                root / "knowledge" / "notes" / f"page{n:02d}.md",
                "---\nkind: note\ntitle: Recall probe page {0:02d}\n---\n"
                "# Page {0:02d}\n\n"
                "recallterm hit number {0:02d} with filler words to make the snippet long.\n".format(n),
            )

    def test_compact_inversion_fixture_shape(self):
        # Fixture precondition (pinned loudly): with provenance lines the
        # compact render is BIGGER than the default render — the direction
        # that makes a non-compact-measured budget emit over-limit output.
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            payload = recall_workspace(root, "recallterm", budget=10**9)
            nc = render_recall_text(payload)
            c = render_recall_text(payload, compact=True)
            self.assertGreater(len(c), len(nc))

    def test_budget_measures_the_emitted_compact_render(self):
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            full = recall_workspace(root, "recallterm", budget=10**9)
            budget = len(render_recall_text(full))  # the non-compact length
            payload = recall_workspace(
                root, "recallterm", budget=10**9,
                max_answer_chars=budget, compact=True,
            )
            emitted = render_recall_text(payload, compact=True)
            # The emitted render respects the cap (today: 1201 > 1041 — the
            # loop trimmed the NON-compact render and emitted over budget).
            self.assertLessEqual(len(emitted), budget)
            self.assertFalse(payload["measure"]["over_limit"])

    def test_floor_over_budget_is_flagged_not_silent(self):
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root, pages=3)
            payload = recall_workspace(
                root, "recallterm", budget=10**9, max_answer_chars=10
            )
            emitted = render_recall_text(payload)
            self.assertEqual(sum(len(s) for s in payload["sections"].values()), 0)
            self.assertGreater(len(emitted), 10)  # the floor exceeds the cap
            self.assertTrue(payload["measure"]["over_limit"])  # RED: KeyError
            self.assertEqual(payload["measure"]["text_chars"], len(emitted))

    def test_measure_describes_compact_render_when_compact(self):
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            payload = recall_workspace(root, "recallterm", budget=10**9, compact=True)
            self.assertEqual(
                payload["measure"]["text_chars"],
                len(render_recall_text(payload, compact=True)),
            )

    def test_zero_budget_compact_floor_and_negative_clamp(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root, pages=3)
            zero = recall_workspace(
                root, "recallterm", budget=10**9, max_answer_chars=0, compact=True
            )
            # The compact floor of an empty payload is "" (0 chars) — 0 <= 0
            # is honest, NOT over-limit (the non-compact floor WOULD be).
            self.assertEqual(sum(len(s) for s in zero["sections"].values()), 0)
            self.assertFalse(zero["measure"]["over_limit"])
            with self.assertRaises(ValueError):
                recall_workspace(root, "recallterm", budget=10**9, max_answer_chars=-1)

    def test_worst_entry_ordering_matches_documented_contract(self):
        # Probe-verified (Phase-Zero): score dominates; ties drop the LAST
        # position of the LAST section. Pinned — no defect, no fix.
        from scripts.recall import SECTION_KEYS, _worst_entry

        payload = {
            "sections": {
                SECTION_KEYS[0]: [{"score": 5}, {"score": 1}],
                SECTION_KEYS[1]: [{"score": 5}],
            }
        }
        self.assertEqual(_worst_entry(payload), (SECTION_KEYS[0], 1))
        tie = {"sections": {SECTION_KEYS[0]: [{"score": 5}], SECTION_KEYS[2]: [{"score": 5}]}}
        self.assertEqual(_worst_entry(tie), (SECTION_KEYS[2], 0))

    def test_cli_threads_compact_into_measure(self):
        import json as _json

        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._bulk_workspace(root)
            full = recall_workspace(root, "recallterm", budget=10**9)
            budget = len(render_recall_text(full))  # the non-compact length
            # TEXT mode: stdout IS the emitted compact render — today it
            # exceeds the budget (the loop measured the wrong render).
            rc, out, _err = _run_main(
                ["--query", "recallterm", "--root", str(root), "--compact",
                 "--max-answer-chars", str(budget)]
            )
            self.assertEqual(rc, 0)
            self.assertLessEqual(len(out), budget)  # RED today: 1201 > 1041
            # JSON mode: the measure honestly describes the compact render.
            rc2, out2, _err2 = _run_main(
                ["--query", "recallterm", "--root", str(root), "--compact",
                 "--max-answer-chars", str(budget), "--json"]
            )
            self.assertEqual(rc2, 0)
            payload = _json.loads(out2)
            self.assertEqual(
                payload["measure"]["text_chars"],
                len(render_recall_text(payload, compact=True)),
            )
            self.assertLessEqual(payload["measure"]["text_chars"], budget)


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


class TestStableRecordIds(unittest.TestCase):
    """B1/M1 phase-2 adjudicated design (P1–P5, packets h-c39697782b00 +
    h-29928897a83b): identity comes from the ID column ONLY; legacy books keep
    flagged derived IDs until migrated; archived entries are resolvable by
    explicit ID query via the regenerable runtime index (miss → bounded scan +
    repair); legacy references resolve by INTEGER VALUE (SOL-5 ≡ SOL-0005)."""

    def test_reference_in_failure_is_not_its_identity(self):
        """Auditor seed port: a failure row whose text mentions SOL-0001 must
        not BECOME SOL-0001 — it keeps its own ID-column identity while
        remaining searchable by the mentioned token."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "experience" / "solutions.md",
                _SOLUTIONS_HEADER
                + "| SOL-0001 | 2026-12-10 | [runtime] | list_depts | zephyrshelf timeout | raise timeout and retry |\n",
            )
            _write(
                root / "experience" / "failures.md",
                _FAILURES_HEADER
                + "| FAIL-0001 | 2026-12-11 | [runtime] | retry harness | retried after SOL-0001 fix | still rate-limited |\n",
            )
            payload = recall_workspace(root, "SOL-0001", budget=10_000)
            entries = [e for sec in payload["sections"].values() for e in sec]
            by_kind = {(e["kind"], e["id"]) for e in entries}
            self.assertIn(("solution", "SOL-0001"), by_kind)
            # The mentioning failure row is recalled (text match) but keeps
            # its OWN identity — the mention never confers SOL-0001.
            self.assertIn(("failure", "FAIL-0001"), by_kind)
            self.assertNotIn(("failure", "SOL-0001"), by_kind)
            failure_entries = [e for e in entries if e["kind"] == "failure"]
            self.assertEqual(len(failure_entries), 1)
            self.assertEqual(failure_entries[0]["id"], "FAIL-0001")
            self.assertEqual(failure_entries[0]["id_source"], "column")

    def test_id_source_flags_column_vs_legacy(self):
        """ID-column rows are flagged `column`; unmigrated 5-column books keep
        derived IDs flagged `legacy-mention` / `legacy-position` (adjudicated P4
        legacy survival + flagging until migrate-ids runs)."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "zephyrshelf", budget=10_000)
            for section in ("KNOWN PITFALLS", "PREVIOUS SOLUTIONS"):
                experience_entries = payload["sections"][section]
                self.assertTrue(experience_entries)
                for entry in experience_entries:
                    self.assertEqual(entry["id_source"], "column")

            legacy = Path(tmp) / "legacy"
            _write(
                legacy / "experience" / "failures.md",
                _LEGACY_FAILURES_HEADER
                + "| 2026-12-11 | [network] | audit_net | bulk scan | blocked |\n",
            )
            _write(
                legacy / "experience" / "solutions.md",
                _LEGACY_SOLUTIONS_HEADER
                + "| 2026-12-10 | [network] | SOL-042 quarknet segment | loop | split subnet |\n",
            )
            legacy_pitfalls = recall_workspace(legacy, "bulk", budget=10_000)[
                "sections"
            ]["KNOWN PITFALLS"]
            self.assertEqual([e["id"] for e in legacy_pitfalls], ["FAIL-001"])
            self.assertEqual(legacy_pitfalls[0]["id_source"], "legacy-position")
            legacy_solutions = recall_workspace(legacy, "quarknet", budget=10_000)[
                "sections"
            ]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in legacy_solutions], ["SOL-042"])
            self.assertEqual(legacy_solutions[0]["id_source"], "legacy-mention")

    def test_archived_id_lookup_via_index_and_repair(self):
        """P4: explicit ID query resolves across live AND archive through the
        regenerable .attic/runtime index (no full-archive reads on hit); a lost
        index falls back to a bounded scan and REPAIRS the cache."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic" / "runtime").mkdir(parents=True)
            _write(
                root / "experience" / "solutions.md",
                _SOLUTIONS_HEADER
                + "| SOL-0005 | 2026-12-10 | [runtime] | live row | zephyrshelf live | keep |\n",
            )
            archive_rel = "archive/experience/solutions_202611.md"
            _write(
                root / archive_rel,
                _SOLUTIONS_HEADER
                + "| SOL-0004 | 2026-11-09 | [network] | archived row | quarknet archive | rotated |\n",
            )
            index_path = root / ".attic" / "runtime" / "experience_ids.json"
            index_path.write_text(
                json.dumps(
                    {"schema": 1, "entries": {"SOL-0004": archive_rel, "SOL-0005": "experience/solutions.md"}}
                )
                + "\n",
                encoding="utf-8",
            )

            payload = recall_workspace(root, "SOL-0004", budget=10_000)
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols], ["SOL-0004"])
            self.assertEqual(sols[0]["path"], archive_rel)
            self.assertEqual(sols[0]["id_source"], "column")

            # Legacy-format reference resolves by integer value (SOL-4 ≡ SOL-0004).
            legacy_query = recall_workspace(root, "sol-4", budget=10_000)
            legacy_sols = legacy_query["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in legacy_sols], ["SOL-0004"])

            # Repair: index lost (disposable cache) → bounded scan still finds
            # the archived entry and rebuilds the index.
            index_path.unlink()
            repaired_payload = recall_workspace(root, "SOL-0004", budget=10_000)
            repaired_sols = repaired_payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in repaired_sols], ["SOL-0004"])
            self.assertTrue(index_path.is_file(), "recall must repair the disposable index on miss")
            repaired = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(repaired["entries"].get("SOL-0004"), archive_rel)

    def test_legacy_integer_equivalence_reference(self):
        """Adjudicated P3(2): SOL-5 / sol-05 / SOL-0005 are ONE integer identity
        — recall resolves all forms to the canonical 4-digit ID."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "experience" / "solutions.md",
                _SOLUTIONS_HEADER
                + "| SOL-0005 | 2026-12-10 | [runtime] | live row | zephyrshelf five | keep |\n",
            )
            for query in ("SOL-5", "sol-05", "SOL-0005"):
                payload = recall_workspace(root, query, budget=10_000)
                sols = payload["sections"]["PREVIOUS SOLUTIONS"]
                self.assertEqual([e["id"] for e in sols], ["SOL-0005"], f"query={query}")


# ---------------------------------------------------------------------------
# C2/H2 PHASE-2 (adjudicated packets h-6fab0e423f69 + h-dda7583e5e06): the
# RECALL detection/report extensions (F1/F2/F5-iii). PIN HOME (disclosed):
# composite-ID recognition, trailing-column isolation, and the
# contradictory-claims annotation live HERE; the battery stays 12 modules.
# Synthetic identity fixtures: "A4F0" = sha256("inst-alpha-01")[:4].upper(),
# "1879" = sha256("fixture-install-beta")[:4].upper().
# ---------------------------------------------------------------------------

C2_CODE = "A4F0"
C2_CODE_BETA = "1879"

C2_SOLUTIONS_HEADER9 = (
    "# Verified Solutions\n\n"
    "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
    "| ID | Date | Category | Target | Problem | Verified Solution "
    "| Created By | Subject | Derived From |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
)


class TestC2RecallRecognition(unittest.TestCase):
    """C2 recall surface: the ID-column separation rule extends to composite
    instance IDs; the trailing authorship columns stay OUT of the outcome/
    snippet surface; cross-ID contradictory claims on one subject are
    ANNOTATED with both sources — detection only, never auto-resolved."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        (self.root / "experience").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_book(self, rows: str) -> None:
        _write(self.root / "experience" / "solutions.md", C2_SOLUTIONS_HEADER9 + rows)

    def test_c2_recall_recognizes_composite_id_from_the_id_column(self) -> None:
        from scripts.recall import recall_workspace

        self._write_book(
            f"| {C2_CODE}-SOL-0007 | 2026-12-01 | [net] | ws-01 | Zebra timeout "
            f"| Prefer IPv4 fallback | {C2_CODE}:agent | resolver-timeout | SOL-0001 |\n"
        )
        payload = recall_workspace(self.root, "Zebra", budget=10_000)
        sols = payload["sections"]["PREVIOUS SOLUTIONS"]
        # F1: the composite ID is COLUMN identity — never a legacy-mention
        # degradation of the stamped row.
        self.assertEqual([e["id"] for e in sols], [f"{C2_CODE}-SOL-0007"])
        self.assertEqual(sols[0]["id_source"], "column")

    def test_c2_recall_trailing_metadata_stays_out_of_the_snippet(self) -> None:
        from scripts.recall import recall_workspace

        self._write_book(
            f"| {C2_CODE}-SOL-0007 | 2026-12-01 | [net] | ws-01 | Zebra timeout "
            f"| Prefer IPv4 fallback | {C2_CODE}:agent | resolver-timeout | SOL-0001 |\n"
        )
        payload = recall_workspace(self.root, "fallback", budget=10_000)
        sols = payload["sections"]["PREVIOUS SOLUTIONS"]
        self.assertEqual([e["id"] for e in sols], [f"{C2_CODE}-SOL-0007"])
        snippet = sols[0]["snippet"]
        # F2: the outcome cell is cells[5] ONLY — the trailing authorship
        # columns never pollute the searchable/snippet surface.
        self.assertNotIn(f"{C2_CODE}:agent", snippet)
        self.assertNotIn("resolver-timeout", snippet)
        self.assertNotIn("SOL-0001", snippet)

    def test_c2_recall_annotates_contradictory_subject_claims_both_sources(self) -> None:
        from scripts.recall import recall_workspace

        self._write_book(
            f"| {C2_CODE}-SOL-0001 | 2026-12-01 | [net] | widget-alpha | Zebra timeout "
            f"| Solution A | {C2_CODE}:agent | resolver-timeout |  |\n"
            f"| {C2_CODE_BETA}-SOL-0002 | 2026-12-02 | [net] | widget-alpha | Zebra timeout "
            f"| Solution B | {C2_CODE_BETA}:agent | resolver-timeout |  |\n"
            f"| {C2_CODE}-SOL-0003 | 2026-12-03 | [net] | widget-beta | Mango issue "
            f"| Solution C | {C2_CODE}:agent | other-subject |  |\n"
        )
        payload = recall_workspace(self.root, "Zebra", budget=10_000)
        sols = {e["id"]: e for e in payload["sections"]["PREVIOUS SOLUTIONS"]}
        expected = sorted([f"{C2_CODE}-SOL-0001", f"{C2_CODE_BETA}-SOL-0002"])
        # F5-iii: BOTH sources reported — nothing auto-resolved, both entries live.
        self.assertEqual(sorted(sols), expected)
        for entry in sols.values():
            self.assertEqual(entry["subject_claims"], expected)
        # A unique subject carries NO annotation (no false positives).
        payload2 = recall_workspace(self.root, "Mango", budget=10_000)
        sols2 = {e["id"]: e for e in payload2["sections"]["PREVIOUS SOLUTIONS"]}
        self.assertEqual(list(sols2), [f"{C2_CODE}-SOL-0003"])
        self.assertNotIn("subject_claims", sols2[f"{C2_CODE}-SOL-0003"])


# ---------------------------------------------------------------------------
# D1/R1 PHASE-2 (adjudicated packet h-349a0296b50d — operator ruling
# G1-C/G2-B/G3-D/G4-C/G5-C VERBATIM + coupling bounds): budget reservation +
# exact-ID pre-seed (G2), RU morphology — re-query-on-empty + workspace
# synonym dictionary (G3), optional format knobs + measurement (G4), additive
# JSON-surface provenance (G5). Families (a)-(g) per the release. Guards
# re-assert the accounting/tiny-budget/byte-identity pins and the C2 recall
# contract. Eval-pair corpus: 12 DE-IDENTIFIED synthetic RU pairs + 4 noise
# controls (privacy fixture discipline: generic office vocabulary only — no
# real org names, no personal data; no sensitive-looking literals, so no
# split-concatenation needed).
# ---------------------------------------------------------------------------

R1_FILLER = "placeholder detail text for the draft tool record. "

R1_SOLUTIONS_HDR6 = (
    "# Verified Solutions\n\n"
    "intro line\n\n"
    "| ID | Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)

R1_SOLUTION_ROW = (
    "| SOL-0001 | 2026-12-01 | [net] | ws-01 | Resolver timeout on the IPv6 path "
    "| Pin the resolver to IPv4 via a hosts-file override; verified on ws-01 |\n"
)

# The Fact-1 crowd: every draft snippet is 221 chars, the solution snippet is
# 105 — under budget 4000 the fragments exhaust the leftover (18x221=3978,
# leftover 22 < 105) and today's sequential pack DROPS the only solution.
R1_CROWD_TOTAL = 26  # 25 drafts + 1 solution; all match «resolver»

R1_ARCH_REL = "archive/experience/solutions_202611.md"
R1_ARCH_ROW = (
    "| SOL-0004 | 2026-11-09 | [net] | ws-04 | Resolver lease expiry on the archive path "
    "| Renew the resolver lease via the scheduled hosts-override refresh; verified under "
    "load; rollback window 15 minutes |\n"
)
R1_COMP_REL = "archive/experience/solutions_202610.md"
R1_COMP_ROW = (
    "| A4F0-SOL-0008 | 2026-10-08 | [net] | ws-08 | Resolver lease expiry composite "
    "| Renew via the scheduled hosts-override refresh; verified under load; rollback 15 min |\n"
)

# Captured at HEAD 828075f (pre-R1): today's EXACT text render for
# _workspace_a + «zephyrshelf» @ budget 4000 — the G4 default-off byte-identity
# guard literal (both knobs OFF ⇒ the text surface does not move).
R1_GUARD_TEXT_ZEPHYRSHELF = (
    '[RECALL] status=OK query="zephyrshelf" budget=4000 matches=5 dropped=0\n'
    "== RELEVANT TOOLS ==\n"
    "- [list-depts] tools/scripts/list_depts.py (verified, score=5) "
    "List zephyrshelf units\n"
    "== RELEVANT KNOWLEDGE ==\n"
    "- [knowledge/organization/departments.md] knowledge/organization/departments.md "
    "(note, score=4) Map zephyrshelf units onto departments and cost centers.\n"
    "- [workflows/onboard_workstation.md] workflows/onboard_workstation.md "
    "(workflow, score=1) Provision the quarknet endpoint and register the asset in "
    "zephyrshelf.\n"
    "== KNOWN PITFALLS ==\n"
    "- [OBS-0001] experience/observations.md (observation, score=1) zephyrshelf paging "
    "is case-sensitive \u2192 normalize the query before searching\n"
    "== PREVIOUS SOLUTIONS ==\n"
    "- [SOL-0001] experience/solutions.md (solution, score=1) zephyrshelf timeout on "
    "large org charts \u2192 raise the timeout and retry once\n"
)

# Captured at HEAD 828075f: the exact solution snippet (C2 outcome isolation —
# summary → outcome ONLY; G5 must not touch it).
R1_SOLUTION_SNIPPET = (
    "Resolver timeout on the IPv6 path \u2192 Pin the resolver to IPv4 via a hosts-file "
    "override; verified on ws-01"
)

# RU morphology fixture (de-identified generic vocabulary, from the phase-1
# recon reproduction): the inflected triple «структура подразделений» (1 hit),
# «покажи структуру подразделения» (0 today), «подраздел» (1 hit).
R1_ORG_NOTES = (
    "# Справочник структуры\n\n"
    "Заметка: структура подразделений отдела — координирует отдел А; "
    "вопрос к руководителю направления.\n"
)

# Workspace synonym dictionary page (synthetic operator-curated content; the
# page lives under personalization/ — per-workspace, never product-shipped).
R1_SYNONYM_PAGE = (
    "# Синонимы — локальная страница оператора (синтетика)\n"
    "согласование = утверждение, аппробация\n"
)
R1_CONSENT_NOTES = "# Заметки\n\nСогласование правил ведёт реестр.\n"

# Evaluation protocol (adjudicated G3): 12 de-identified RU query pairs —
# (canonical, inflected/variant). The variant side is the zero-hit morphology
# shape the auditor reported; post-R1 every pair must resolve (re-query or
# dictionary). 4 noise controls must stay at zero matches (false-positive
# measurement BEFORE adoption).
R1_EVAL_PAIRS = (
    ("структура", "структуру"),
    ("изменение", "изменения"),
    ("заявка", "заявки"),
    ("доступ", "доступу"),
    ("подразделение", "подразделения"),
    ("отчёт", "отчёты"),
    ("резерв", "резервной"),
    ("уведомление", "уведомления"),
    ("журнал", "журнале"),
    ("расписание", "расписанию"),
    ("администратор", "администратора"),
    ("согласование", "утверждение"),  # the dictionary pair
)
R1_EVAL_NOISE = (
    "квантовый паровоз",
    "флюгер перрон",
    "кактус гитара",
    "облепиха вензель",
)
R1_EVAL_CORPUS = {
    "knowledge/org-notes.md": R1_ORG_NOTES,
    "knowledge/registry.md": "# Реестр\n\nУчёт изменений в реестре ведёт дежурный администратор.\n",
    "knowledge/requests.md": "# Заявки\n\nСогласование правил ведёт реестр заявок.\n",
    "knowledge/access.md": "# Доступ\n\nДоступ к реестру выдаёт администратор.\n",
    "knowledge/reports.md": "# Отчёты\n\nОтчёты по резерву формируются ежемесячно.\n",
    "knowledge/backup.md": "# Резервные копии\n\nРезервная копия реестра хранится отдельно.\n",
    "knowledge/staff.md": "# Штат\n\nШтатное расписание утверждает отдел-кадров.\n",
    "knowledge/notifications.md": "# Уведомления\n\nУведомления о журнале приходят автоматически.\n",
}


def _r1_crowd(root: Path, drafts: int = 25) -> None:
    """Fact-1 fixture promoted from the phase-1 recon driver: one solution row +
    N drafts whose docstrings yield 221-char snippets; «resolver» matches all."""
    _write(root / "experience" / "solutions.md", R1_SOLUTIONS_HDR6 + R1_SOLUTION_ROW)
    for i in range(1, drafts + 1):
        doc = (
            f"Draft probe {i:02d} — resolver cache sync working notes. "
            + R1_FILLER * 3
            + " closing remarks."
        )
        _write(
            root / "tools" / "drafts" / f"probe_{i:02d}.py",
            f'"""{doc.strip()}"""\nprint("probe {i}")\n',
        )


def _r1_archived(root: Path, rel: str, row: str, index_entries: dict | None) -> None:
    """Archive fixture + optional runtime-index entries (P4 lookup paths)."""
    (root / "archive" / "experience").mkdir(parents=True, exist_ok=True)
    _write(root / rel, R1_SOLUTIONS_HDR6 + row)
    if index_entries is not None:
        _write(
            root / ".attic" / "runtime" / "experience_ids.json",
            json.dumps({"schema": 1, "entries": index_entries}) + "\n",
        )


def _r1_eval_workspace(root: Path) -> None:
    """Evaluation-protocol fixture: synthetic de-identified RU corpus + the
    operator dictionary page (synthetic synonyms only)."""
    for rel, text in R1_EVAL_CORPUS.items():
        _write(root / rel, text)
    _write(root / "personalization" / "synonyms.md", R1_SYNONYM_PAGE)


class TestR1Reservation(unittest.TestCase):
    """Family (a): G2 best-first round-robin reservation — the auditor's test
    seed + the accounting/tiny-budget guards + the deterministic total
    tie-break order (status rank, last_verified — today's signals only)."""

    def test_drafts_do_not_crowd_out_the_only_previous_solution(self):
        """The test seed named by the auditor: under the Fact-1 crowd the
        reservation pass packs each non-empty section's BEST entry before
        today's greedy — the only solution SURVIVES; the accounting identity
        (sum ≤ budget ∧ dropped = total − emitted) survives the reservation."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            payload = recall_workspace(root, "resolver", budget=4000)
            sections = payload["sections"]
            self.assertEqual(list(sections.keys()), SECTION_KEYS)  # section ORDER untouched
            self.assertEqual(
                [e["id"] for e in sections["PREVIOUS SOLUTIONS"]], ["SOL-0001"]
            )
            emitted = sum(len(s) for s in sections.values())
            self.assertGreater(emitted, 1)
            total_snips = sum(len(e["snippet"]) for s in sections.values() for e in s)
            self.assertLessEqual(total_snips, 4000)
            self.assertEqual(payload["dropped_by_budget"], R1_CROWD_TOTAL - emitted)
            self.assertIn(
                "tools/drafts/probe_01.py",
                [e["path"] for e in sections["RELEVANT TOOLS"]],
            )

    def test_accounting_identity_holds_under_tighter_budget(self):
        """L367 guard re-asserted on the crowd fixture at a tighter budget:
        composition changes, accounting doesn't."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            payload = recall_workspace(root, "resolver", budget=1000)
            emitted = sum(len(s) for s in payload["sections"].values())
            total_snips = sum(len(e["snippet"]) for s in payload["sections"].values() for e in s)
            self.assertLessEqual(total_snips, 1000)
            self.assertGreaterEqual(emitted, 1)
            self.assertEqual(payload["dropped_by_budget"], R1_CROWD_TOTAL - emitted)

    def test_reservation_rank_status_tiebreak_verified_outranks_draft(self):
        """G2 total tie-break: equal scores → the card effective_status rank
        decides the section's best (verified > unregistered/draft). Today's
        path-lex order packs the DRAFT first (aaa_draft < zzz_verified)."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = '"""Zephyrwidget probe."""\n'
            _write(root / "tools" / "drafts" / "aaa_draft.py", body)
            _write(root / "tools" / "scripts" / "zzz_verified.py", body)
            _write(
                root / "tools" / "scripts" / "zzz_verified.meta.json",
                json.dumps(
                    {"name": "zg-verified", "status": "verified", "sha256": _canon_hash(body.encode("utf-8"))}
                )
                + "\n",
            )
            # Equal scores by construction (identical texts; the card carries no
            # purpose/tags so the merged body keeps exactly one match hit).
            huge = recall_workspace(root, "zephyrwidget", budget=10**6)
            tools = {e["path"]: e for e in huge["sections"]["RELEVANT TOOLS"]}
            self.assertEqual(
                set(tools), {"tools/drafts/aaa_draft.py", "tools/scripts/zzz_verified.py"}
            )
            self.assertEqual(tools["tools/drafts/aaa_draft.py"]["score"],
                             tools["tools/scripts/zzz_verified.py"]["score"])
            L = len(tools["tools/scripts/zzz_verified.py"]["snippet"])
            payload = recall_workspace(root, "zephyrwidget", budget=L)
            self.assertEqual(
                [e["path"] for e in payload["sections"]["RELEVANT TOOLS"]],
                ["tools/scripts/zzz_verified.py"],
            )

    def test_reservation_rank_last_verified_tiebreak_newer_wins(self):
        """G2 total tie-break: knowledge last_verified ↓ (where parseable)
        decides the section's best. Today's path-lex packs the OLDER page
        (aaa_old); R1 packs the NEWER one (zzz_new) under budget == one
        identical snippet."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "knowledge" / "aaa_old.md",
                "---\nkind: note\nlast_verified: 2026-01-01\n---\n# Registry\n\nRegistry sync alpha.\n",
            )
            _write(
                root / "knowledge" / "zzz_new.md",
                "---\nkind: note\nlast_verified: 2026-12-01\n---\n# Registry\n\nRegistry sync beta note.\n",
            )
            huge = recall_workspace(root, "registry", budget=10**6)
            entries = huge["sections"]["RELEVANT KNOWLEDGE"]
            self.assertEqual(
                sorted(e["path"] for e in entries),
                ["knowledge/aaa_old.md", "knowledge/zzz_new.md"],
            )
            by_path = {e["path"]: e for e in entries}
            L_old = len(by_path["knowledge/aaa_old.md"]["snippet"])
            L_new = len(by_path["knowledge/zzz_new.md"]["snippet"])
            self.assertEqual(L_old, L_new)  # fixture contract: identical snippets
            # Budget == ONE snippet: today's path-lex packs the OLDER page;
            # R1's last_verified rank (newer first) packs the NEWER one.
            payload = recall_workspace(root, "registry", budget=L_new)
            self.assertEqual(
                [e["path"] for e in payload["sections"]["RELEVANT KNOWLEDGE"]],
                ["knowledge/zzz_new.md"],
            )

    def test_reservation_determinism_crowded_fixture(self):
        """L564 guard extended: repeated runs byte-identical with the
        reservation tie-breaks active (CLI JSON)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            rc1, out1, _ = _run_main(["--query", "resolver", "--root", str(root), "--json"])
            rc2, out2, _ = _run_main(["--query", "resolver", "--root", str(root), "--json"])
            self.assertEqual((rc1, out1), (rc2, out2))
            self.assertEqual(rc1, 0)


class TestR1IdFirst(unittest.TestCase):
    """Family (b): exact-ID-first structural guarantee — P4 archive-ID hits
    PRE-SEED the pack (never reservation-competed); the C2 composite key path
    and the INFO-2 bounded scan stay untouched."""

    def test_exact_id_lookup_survives_crowd_and_tiny_budget(self):
        """At budget == one fragment snippet (221), today packs the fragment;
        the pre-seeded archived ID entry (158) survives FIRST. At the full
        budget the crowd no longer hides any section."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            _r1_archived(
                root, R1_ARCH_REL, R1_ARCH_ROW, {"SOL-0004": R1_ARCH_REL}
            )
            big = recall_workspace(root, "SOL-0004 resolver", budget=10**6)
            big_ids = {e["id"] for s in big["sections"].values() for e in s}
            self.assertIn("SOL-0004", big_ids)
            self.assertIn("SOL-0001", big_ids)
            L_frag = len(big["sections"]["RELEVANT TOOLS"][0]["snippet"])
            self.assertEqual(L_frag, 221)  # fixture contract (capture-verified)

            payload = recall_workspace(root, "SOL-0004 resolver", budget=L_frag)
            emitted = [e["id"] for s in payload["sections"].values() for e in s]
            self.assertEqual(emitted, ["SOL-0004"])  # pre-seed wins the first slot
            self.assertEqual(payload["dropped_by_budget"], 26)  # 27 total − 1 emitted

    def test_composite_id_preseed_via_untouched_bounded_scan(self):
        """C2 composite keys + INFO-2 DEFER: a composite archived ID with NO
        index entry resolves via the bounded scan (today's path, unchanged) and
        pre-seeds under the crowd — the scan path is load-bearing, not rewritten."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            _r1_archived(root, R1_COMP_REL, R1_COMP_ROW, None)  # NO index at all
            big = recall_workspace(root, "A4F0-SOL-0008 resolver", budget=10**6)
            sols = {e["id"]: e for e in big["sections"]["PREVIOUS SOLUTIONS"]}
            self.assertIn("A4F0-SOL-0008", sols)
            self.assertEqual(sols["A4F0-SOL-0008"]["id_source"], "column")
            L_frag = len(big["sections"]["RELEVANT TOOLS"][0]["snippet"])
            payload = recall_workspace(root, "A4F0-SOL-0008 resolver", budget=L_frag)
            emitted = [e["id"] for s in payload["sections"].values() for e in s]
            self.assertEqual(emitted, ["A4F0-SOL-0008"])

    def test_c2_guards_green_under_reservation(self):
        """Family (g): the C2 recall contract holds with reservation active —
        composite ID identity + authorship isolation on the stamped crowd row."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "experience" / "solutions.md",
                C2_SOLUTIONS_HEADER9
                + f"| {C2_CODE}-SOL-0001 | 2026-12-01 | [net] | ws-01 | Resolver timeout "
                + f"on the IPv6 path | Pin the resolver to IPv4 fallback | {C2_CODE}:agent "
                + "| resolver-timeout | SOL-0001 |\n",
            )
            for i in range(1, 26):
                doc = (
                    f"Draft probe {i:02d} — resolver cache sync working notes. "
                    + R1_FILLER * 3
                    + " closing remarks."
                )
                _write(root / "tools" / "drafts" / f"probe_{i:02d}.py",
                       f'"""{doc.strip()}"""\nprint("probe {i}")\n')
            payload = recall_workspace(root, "resolver", budget=4000)
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols], [f"{C2_CODE}-SOL-0001"])
            self.assertEqual(sols[0]["id_source"], "column")
            snippet = sols[0]["snippet"]
            self.assertNotIn(f"{C2_CODE}:agent", snippet)
            self.assertNotIn("resolver-timeout", snippet)
            self.assertNotIn("SOL-0001", snippet)  # derived_from column isolated too


class TestR1Morphology(unittest.TestCase):
    """Family (c): G3-D — re-query-on-empty (zero precision loss on non-empty,
    honest payload logging, deterministic prefixes ≥4) + the workspace synonym
    dictionary (graceful absent/corrupt, never product-shipped)."""

    def _ru_root(self, tmp: str) -> Path:
        root = Path(tmp)
        _write(root / "knowledge" / "org-notes.md", R1_ORG_NOTES)
        return root

    def test_ru_inflected_triple_resolves_via_logged_requery(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = self._ru_root(tmp)
            p1 = recall_workspace(root, "структура подразделений", budget=4000)
            self.assertTrue(sum(len(s) for s in p1["sections"].values()))
            self.assertNotIn("requery", p1)  # non-empty NEVER re-queries

            p2 = recall_workspace(root, "покажи структуру подразделения", budget=4000)
            self.assertTrue(
                sum(len(s) for s in p2["sections"].values()),
                "the inflected triple must resolve via the empty-result re-query",
            )
            rq = p2["requery"]
            self.assertEqual(p2["query"], "покажи структуру подразделения")  # honest
            self.assertIsInstance(rq["variant_tokens"], list)
            self.assertTrue(rq["variant_tokens"])
            self.assertGreaterEqual(rq["matches_after"], 1)
            # the bounded prefix floor: every variant is 4+ characters
            self.assertTrue(all(len(t) >= 4 for t in rq["variant_tokens"]))

            p3 = recall_workspace(root, "подраздел", budget=4000)
            self.assertTrue(sum(len(s) for s in p3["sections"].values()))
            self.assertNotIn("requery", p3)

    def test_requery_fires_only_on_empty_and_logs_zero_honestly(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = self._ru_root(tmp)
            payload = recall_workspace(root, "квантовый паровоз", budget=4000)
            for entries in payload["sections"].values():
                self.assertEqual(entries, [])
            self.assertIn("requery", payload)
            self.assertEqual(payload["requery"]["matches_after"], 0)

            # tokens too short to shorten (2-4 chars): no variants exist →
            # the retry is pointless → no re-query log (nothing to expand).
            short = recall_workspace(root, "жук", budget=4000)
            self.assertNotIn("requery", short)

    def test_requery_determinism(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._ru_root(tmp)
            rc1, out1, _ = _run_main(
                ["--query", "покажи структуру подразделения", "--root", str(root), "--json"]
            )
            rc2, out2, _ = _run_main(
                ["--query", "покажи структуру подразделения", "--root", str(root), "--json"]
            )
            self.assertEqual((rc1, out1), (rc2, out2))
            self.assertEqual(rc1, 0)

    def test_synonym_dictionary_expands_matches_and_logs(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "knowledge" / "notes.md", R1_CONSENT_NOTES)
            _write(root / "personalization" / "synonyms.md", R1_SYNONYM_PAGE)
            payload = recall_workspace(root, "утверждение", budget=4000)
            knowledge = payload["sections"]["RELEVANT KNOWLEDGE"]
            self.assertEqual([e["path"] for e in knowledge], ["knowledge/notes.md"])
            self.assertEqual(
                payload["dictionary"]["expansions"],
                {"утверждение": ["согласование", "аппробация"]},
            )
            self.assertNotIn("requery", payload)  # dictionary made it non-empty

    def test_dictionary_absent_or_corrupt_graceful(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            # absent: zero behavior change (today's bytes) — no dictionary key.
            root = self._ru_root(tmp)
            payload = recall_workspace(root, "структура", budget=4000)
            self.assertNotIn("dictionary", payload)
            self.assertTrue(sum(len(s) for s in payload["sections"].values()))

            # corrupt (undecodable): graceful skip, honest note, never a crash.
            _write(root / "personalization" / "synonyms.md", R1_SYNONYM_PAGE)
            (root / "personalization" / "synonyms.md").write_bytes(b"\xff\xfe\x00\x01 junk")
            payload2 = recall_workspace(root, "структура", budget=4000)
            self.assertEqual(payload2["status"], "OK")
            self.assertEqual(payload2["dictionary"], {"page": "personalization/synonyms.md", "skipped": "unreadable"})
            self.assertTrue(sum(len(s) for s in payload2["sections"].values()))

            # malformed lines (no separator): ignored gracefully.
            _write(root / "personalization" / "synonyms.md", "garbage line without separator\n=\n")
            payload3 = recall_workspace(root, "структура", budget=4000)
            self.assertEqual(payload3["status"], "OK")
            self.assertEqual(payload3["dictionary"]["expansions"], {})


class TestR1EvalProtocol(unittest.TestCase):
    """Adjudicated G3 evaluation protocol: the 12 de-identified RU pairs must
    all resolve post-R1; the 4 noise controls stay at zero (false-match + noise
    measured BEFORE adoption); the rendered-size delta stays bounded."""

    def test_eval_pairs_resolve_and_noise_stays_zero(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_eval_workspace(root)
            unresolved = []
            for canonical, variant in R1_EVAL_PAIRS:
                for query in (canonical, variant):
                    payload = recall_workspace(root, query, budget=4000)
                    total = sum(len(s) for s in payload["sections"].values())
                    if total == 0:
                        unresolved.append(query)
            self.assertEqual(unresolved, [], f"pairs must resolve post-R1: {unresolved}")

            false_positives = []
            for query in R1_EVAL_NOISE:
                payload = recall_workspace(root, query, budget=4000)
                total = sum(len(s) for s in payload["sections"].values())
                if total != 0:
                    false_positives.append(query)
            self.assertEqual(false_positives, [], f"noise controls must stay zero: {false_positives}")

    def test_eval_protocol_rendered_size_delta_bounded(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_eval_workspace(root)
            base = recall_workspace(root, "структура", budget=4000)
            variant = recall_workspace(root, "структуру", budget=4000)
            delta = (
                len(json.dumps(variant, ensure_ascii=False, indent=2))
                - len(json.dumps(base, ensure_ascii=False, indent=2))
            )
            self.assertIn("requery", variant)  # the delta source: honest logging
            self.assertLess(delta, 4000)


class TestR1FormatKnobs(unittest.TestCase):
    """Family (d): G4-C — both knobs default OFF (today's bytes identical:
    text guard literal + entry-field guard), --max-answer-chars drops entries
    WITH a count (never silent cuts), --compact one-line entries, measurement
    fields truthful."""

    def test_default_off_text_bytes_identical(self):
        """G4 guard: both knobs OFF → the TEXT render is byte-identical to the
        capture at HEAD 828075f."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc, out, _ = _run_main(["--query", "zephyrshelf", "--root", str(root)])
            self.assertEqual(rc, 0)
            self.assertEqual(out, R1_GUARD_TEXT_ZEPHYRSHELF)

    def test_default_off_entry_fields_identical(self):
        """JSON guard: every today-key of a pinned entry keeps its today-value
        (the additive R1 keys — provenance/measure/answer_dropped — are the
        adjudicated additions; field-level pins stay safe)."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "zephyrshelf", budget=4000)
            tools = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual(len(tools), 1)
            entry = tools[0]
            self.assertEqual(
                {k: entry[k] for k in ("id", "path", "title", "score", "snippet", "kind", "status")},
                {
                    "id": "list-depts",
                    "path": "tools/scripts/list_depts.py",
                    "title": "List zephyrshelf units",
                    "score": 5,
                    "snippet": "List zephyrshelf units",
                    "kind": "tool",
                    "status": "verified",
                },
            )
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual(
                {k: sols[0][k] for k in ("id", "path", "title", "score", "snippet", "kind", "id_source")},
                {
                    "id": "SOL-0001",
                    "path": "experience/solutions.md",
                    "title": "runtime",
                    "score": 1,
                    "snippet": "zephyrshelf timeout on large org charts \u2192 raise the timeout and retry once",
                    "kind": "solution",
                    "id_source": "column",
                },
            )

    def test_max_answer_chars_drops_with_count_never_cuts(self):
        from scripts.recall import recall_workspace
        from scripts.recall import render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            huge = recall_workspace(root, "resolver", budget=4000)
            whole_snippets = {
                e["snippet"] for s in huge["sections"].values() for e in s
            }
            capped = recall_workspace(root, "resolver", budget=4000, max_answer_chars=600)
            rendered = render_recall_text(capped)
            self.assertLessEqual(len(rendered), 600)
            self.assertGreater(capped["answer_dropped"], 0)
            emitted = [e for s in capped["sections"].values() for e in s]
            for e in emitted:
                self.assertIn(e["snippet"], whole_snippets)  # whole or absent — never cut
                self.assertLessEqual(len(e["snippet"]), 240)
            # accounting survives the cap: packed + budget-dropped + cap-dropped
            # == total matching candidates.
            self.assertEqual(
                capped["dropped_by_budget"]
                + capped["answer_dropped"]
                + len(emitted),
                R1_CROWD_TOTAL,
            )

    def test_compact_renders_one_line_entries_with_id_and_path(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc, out, _ = _run_main(
                ["--query", "zephyrshelf", "--root", str(root), "--compact"]
            )
            self.assertEqual(rc, 0)
            self.assertNotIn("[RECALL]", out)  # minimal structural headers
            self.assertNotIn("(none)", out)
            payload = recall_workspace(root, "zephyrshelf", budget=4000)
            expected = sum(len(s) for s in payload["sections"].values())
            entry_lines = [ln for ln in out.split("\n") if ln.startswith("- [")]
            self.assertEqual(len(entry_lines), expected)
            for line in entry_lines:
                self.assertIn("]", line)
                self.assertIn("/", line)  # path retained
            for header in SECTION_KEYS:
                self.assertIn(f"== {header} ==", out)

    def test_measurement_fields_truthful(self):
        from scripts.recall import recall_workspace
        from scripts.recall import render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            payload = recall_workspace(root, "zephyrshelf", budget=4000)
            measure = payload["measure"]
            self.assertEqual(measure["text_chars"], len(render_recall_text(payload)))
            core = {k: v for k, v in payload.items() if k != "measure"}
            self.assertEqual(
                measure["json_chars"], len(json.dumps(core, ensure_ascii=False, indent=2))
            )
            expected_entries = [
                {"id": e["id"], "path": e["path"], "title": e["title"]}
                for section in payload["sections"].values()
                for e in section
            ]
            self.assertEqual(measure["entries"], expected_entries)

    def test_max_answer_chars_validation(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            with self.assertRaises(ValueError):
                recall_workspace(root, "zephyrshelf", budget=4000, max_answer_chars=-1)
            with self.assertRaises(ValueError):
                recall_workspace(root, "zephyrshelf", budget=4000, max_answer_chars=True)
            rc, _out, err = _run_main(
                ["--query", "zephyrshelf", "--root", str(root), "--max-answer-chars", "-5"]
            )
            self.assertEqual(rc, 2)
            self.assertIn("[RECALL-ERROR]", err)
            with self.assertRaises(SystemExit) as ctx:
                _run_main(["--query", "x", "--root", str(root), "--max-answer-chars", "abc"])
            self.assertEqual(ctx.exception.code, 2)
            # huge cap: nothing dropped.
            payload = recall_workspace(root, "zephyrshelf", budget=4000, max_answer_chars=10**6)
            self.assertEqual(payload["answer_dropped"], 0)


class TestR1Provenance(unittest.TestCase):
    """Family (e): G5-C — additive `provenance` keys on the JSON surface only,
    projected from EXISTING fields; the text snippet stays untouched (C2
    outcome isolation); provenance lines render ONLY in the opt-in compact."""

    def test_experience_provenance_projected_json_only(self):
        from scripts.recall import recall_workspace
        from scripts.recall import render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            payload = recall_workspace(root, "resolver", budget=4000)
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols], ["SOL-0001"])
            entry = sols[0]
            self.assertEqual(
                entry["provenance"],
                {
                    "source": "ws-01",
                    "known_error": "Resolver timeout on the IPv6 path",
                    "limits": "Pin the resolver to IPv4 via a hosts-file override; verified on ws-01",
                },
            )
            self.assertNotIn("alternatives", entry["provenance"])  # never invented
            # C2 outcome isolation verbatim: the snippet is untouched.
            self.assertEqual(entry["snippet"], R1_SOLUTION_SNIPPET)
            # provenance lines NEVER render in the default text mode.
            self.assertNotIn("prov:", render_recall_text(payload))

    def test_tool_and_knowledge_provenance(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = '"""Zephyrwidget probe."""\n'
            _write(root / "tools" / "scripts" / "zg_tool.py", body)
            _write(
                root / "tools" / "scripts" / "zg_tool.meta.json",
                json.dumps(
                    {
                        "name": "zg-tool",
                        "status": "verified",
                        "purpose": "Report zephyrwidget stats",
                        "tags": ["widgets"],
                        "sha256": _canon_hash(body.encode("utf-8")),
                    }
                )
                + "\n",
            )
            _write(
                root / "knowledge" / "notes.md",
                "---\nkind: note\nlast_verified: 2026-12-01\n---\n# Zephyrwidget\n\nZephyrwidget notes.\n",
            )
            payload = recall_workspace(root, "zephyrwidget", budget=4000)
            tool = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(
                tool["provenance"],
                {
                    "source": "tools/scripts/zg_tool.py",
                    "purpose": "Report zephyrwidget stats",
                    "status": "verified",
                    "tags": "widgets",
                },
            )
            knowledge = payload["sections"]["RELEVANT KNOWLEDGE"][0]
            self.assertEqual(
                knowledge["provenance"],
                {
                    "source": "knowledge/notes.md",
                    "title": "Zephyrwidget",
                    "last_verified": "2026-12-01",
                },
            )

    def test_compact_renders_provenance_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            rc, out, _ = _run_main(
                ["--query", "resolver", "--root", str(root), "--compact"]
            )
            self.assertEqual(rc, 0)
            self.assertIn("prov: source=ws-01", out)
            self.assertIn("known_error=Resolver timeout on the IPv6 path", out)
            self.assertIn("limits=Pin the resolver", out)


class TestR1Adversarial(unittest.TestCase):
    """Family (f): adversarial pins — budget semantics unchanged (zero/huge/
    negative), empty-query fail-closed is EMPTY INPUT (the re-query covers
    empty RESULTS, not empty INPUT), all-dropped graceful, zero-cap floor,
    determinism under dictionary + expansion combined."""

    def test_zero_budget_suppresses_content_without_requery(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            payload = recall_workspace(root, "resolver", budget=0)
            for entries in payload["sections"].values():
                self.assertEqual(entries, [])
            self.assertEqual(payload["dropped_by_budget"], R1_CROWD_TOTAL)
            self.assertNotIn("requery", payload)  # matches EXISTED — budget suppressed them
            self.assertEqual(payload["answer_dropped"], 0)

    def test_empty_query_fail_closed_unchanged(self):
        """The G3 re-query covers empty RESULTS, not empty INPUT — the
        fail-closed ValueError/rc-2 contract is untouched."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                recall_workspace(root, "", budget=4000)
            with self.assertRaises(ValueError):
                recall_workspace(root, "   ", budget=4000)
            rc, _out, err = _run_main(["--query", ""])
            self.assertEqual(rc, 2)
            self.assertIn("[RECALL-ERROR]", err)

    def test_all_dropped_under_tiny_budget_graceful(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            payload = recall_workspace(root, "resolver", budget=10)
            for entries in payload["sections"].values():
                self.assertEqual(entries, [])
            self.assertEqual(payload["dropped_by_budget"], R1_CROWD_TOTAL)
            self.assertNotIn("requery", payload)  # matches existed — all budget-dropped

    def test_zero_cap_drops_all_entries_header_only(self):
        from scripts.recall import recall_workspace
        from scripts.recall import render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_crowd(root)
            base = recall_workspace(root, "resolver", budget=4000)
            packed = sum(len(s) for s in base["sections"].values())
            capped = recall_workspace(root, "resolver", budget=4000, max_answer_chars=0)
            self.assertEqual(capped["answer_dropped"], packed)
            for entries in capped["sections"].values():
                self.assertEqual(entries, [])
            rendered = render_recall_text(capped)
            self.assertNotIn("- [", rendered)  # the structural floor is never cut
            self.assertIn("[RECALL]", rendered)

    def test_determinism_dictionary_plus_expansion_combined(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _r1_eval_workspace(root)
            argv = ["--query", "покажи структуру подразделения", "--root", str(root), "--json"]
            rc1, out1, _ = _run_main(argv)
            rc2, out2, _ = _run_main(argv)
            self.assertEqual((rc1, out1), (rc2, out2))
            self.assertEqual(rc1, 0)
            payload = json.loads(out1)
            self.assertIn("dictionary", payload)  # page exists → honest record
            self.assertEqual(payload["dictionary"]["expansions"], {})


# ---------------------------------------------------------------------------
# D2/R2 PHASE-2 (adjudicated packet h-c21f0e2eb3b5): H5-B additive
# annotations — real_state (tools: missing/corrupt/changed/empty) + freshness
# (recipes & experience books: stale/ttl/last_verified) on the JSON surface;
# render-side decoration OUTSIDE the snippet value (C2 isolation verbatim);
# as_of + the explicit today param; H6-C2 suffix-probe composite fast-path.
# ---------------------------------------------------------------------------

R2_CATALOG_HDR = (
    "# Tools Catalog\n\n"
    "| Name | Path | Purpose | Safety | Status |\n"
    "| --- | --- | --- | --- | --- |\n"
)

R2_SOLUTIONS_HDR6 = (
    "# Verified Solutions\n\n"
    "intro line\n\n"
    "| ID | Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)


class TestR2Annotations(unittest.TestCase):
    def _catalog_root(self, root: Path, rows: str) -> Path:
        (root / "tools").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "catalog.md").write_text(R2_CATALOG_HDR + rows, encoding="utf-8")
        return root

    def test_missing_catalog_tool_annotated(self):
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = self._catalog_root(
                Path(tmp),
                "| ghost-tool | `tools/scripts/ghost_tool.py` | Missing ghost tool | read-only | verified |\n",
            )
            payload = recall_workspace(root, "ghost", today=datetime.date(2026, 12, 20))
            self.assertEqual(payload["as_of"], "2026-12-20")
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["id"], "ghost-tool")
            self.assertEqual(entry["real_state"], "missing")
            text = render_recall_text(payload)
            self.assertIn("[MISSING]", text)
            self.assertTrue(
                any(
                    ln.startswith("- [ghost-tool]")
                    and "[MISSING]" in ln
                    and entry["snippet"] in ln
                    for ln in text.split("\n")
                ),
                "decoration renders OUTSIDE the snippet value",
            )

    def test_empty_tool_annotated(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "empty_probe.py").write_text("", encoding="utf-8")
            payload = recall_workspace(root, "empty_probe", today=datetime.date(2026, 12, 20))
            entries = payload["sections"]["RELEVANT TOOLS"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["real_state"], "empty")

    def test_changed_card_annotated_status_unchanged(self):
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = '"""Zephyrwidget tool."""\n'
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "zg_tool.py").write_text(body, encoding="utf-8")
            (root / "tools" / "scripts" / "zg_tool.meta.json").write_text(
                json.dumps(
                    {"name": "zg-tool", "status": "verified", "sha256": "ab" * 32}
                )
                + "\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "zephyrwidget", today=datetime.date(2026, 12, 20))
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertEqual(entry["real_state"], "present-changed")
            self.assertEqual(entry["status"], "unverified_modified")  # card layer untouched

    def test_healthy_carded_tool_carries_no_annotation(self):
        """confirmed-usable composition (H2-B): no real_state verdict + declared
        verified = the healthy path — NO annotation noise (guard)."""
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = '"""Zephyrwidget tool."""\n'
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "zg_tool.py").write_text(body, encoding="utf-8")
            import hashlib

            digest = hashlib.sha256(
                body.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
            ).hexdigest()
            (root / "tools" / "scripts" / "zg_tool.meta.json").write_text(
                json.dumps({"name": "zg-tool", "status": "verified", "sha256": digest}) + "\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "zephyrwidget", today=datetime.date(2026, 12, 20))
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertNotIn("real_state", entry)
            self.assertNotIn("[CHANGED]", render_recall_text(payload))

    def test_legacy_card_honest_gap_no_verdict(self):
        """risk #8: a legacy card (no sha256) invents NO baseline — declared
        stands, no real_state verdict (honest gap)."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "scripts").mkdir(parents=True)
            (root / "tools" / "scripts" / "legacy_tool.py").write_text(
                '"""Zephyrwidget legacy."""\n', encoding="utf-8"
            )
            (root / "tools" / "scripts" / "legacy_tool.meta.json").write_text(
                json.dumps({"name": "legacy-tool", "status": "verified"}) + "\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "zephyrwidget", today=datetime.date(2026, 12, 20))
            entry = payload["sections"]["RELEVANT TOOLS"][0]
            self.assertNotIn("real_state", entry)
            self.assertEqual(entry["status"], "verified")

    def test_recipe_freshness_stale_and_fresh(self):
        from scripts.recall import recall_workspace, render_recall_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "knowledge").mkdir(parents=True)
            (root / "knowledge" / "old_recipe.md").write_text(
                "---\nkind: source-recipe\nttl_days: 30\nlast_verified: 2020-01-01\n---\n"
                "# Recipe Alpha\n\nRegistry sync alpha note.\n",
                encoding="utf-8",
            )
            (root / "knowledge" / "fresh_recipe.md").write_text(
                "---\nkind: source-recipe\nttl_days: 30\nlast_verified: 2026-12-20\n---\n"
                "# Recipe Beta\n\nRegistry sync beta note.\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "registry", today=datetime.date(2026, 12, 20))
            by_path = {
                e["path"]: e for e in payload["sections"]["RELEVANT KNOWLEDGE"]
            }
            old = by_path["knowledge/old_recipe.md"]
            self.assertEqual(
                old["freshness"],
                {"stale": True, "ttl_days": 30, "last_verified": "2020-01-01"},
            )
            fresh = by_path["knowledge/fresh_recipe.md"]
            self.assertEqual(
                fresh["freshness"],
                {"stale": False, "ttl_days": 30, "last_verified": "2026-12-20"},
            )
            text = render_recall_text(payload)
            stale_lines = [
                ln for ln in text.split("\n")
                if ln.startswith("- [knowledge/old_recipe.md]")
            ]
            self.assertTrue(stale_lines and "[STALE]" in stale_lines[0])
            fresh_lines = [
                ln for ln in text.split("\n")
                if ln.startswith("- [knowledge/fresh_recipe.md]")
            ]
            self.assertTrue(fresh_lines and "[STALE]" not in fresh_lines[0])

    def test_experience_book_frontmatter_freshness(self):
        from scripts.recall import recall_workspace

        row = ("| SOL-0001 | 2026-12-01 | [net] | ws-01 | Resolver timeout "
               "| Pin the resolver to IPv4 |\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / "experience" / "solutions.md").write_text(
                "---\nlast_verified: 2020-01-01\nttl_days: 7\n---\n"
                + R2_SOLUTIONS_HDR6 + row,
                encoding="utf-8",
            )
            payload = recall_workspace(root, "resolver", today=datetime.date(2026, 12, 20))
            entry = payload["sections"]["PREVIOUS SOLUTIONS"][0]
            self.assertEqual(
                entry["freshness"],
                {"stale": True, "ttl_days": 7, "last_verified": "2020-01-01"},
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / "experience" / "solutions.md").write_text(
                R2_SOLUTIONS_HDR6 + row, encoding="utf-8"
            )
            payload = recall_workspace(root, "resolver", today=datetime.date(2026, 12, 20))
            entry = payload["sections"]["PREVIOUS SOLUTIONS"][0]
            self.assertNotIn("freshness", entry)  # no fm → zero change

    def test_as_of_default_and_determinism(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _workspace_a(root)
            rc1, out1, _ = _run_main(["--query", "zephyrshelf", "--root", str(root), "--json"])
            rc2, out2, _ = _run_main(["--query", "zephyrshelf", "--root", str(root), "--json"])
            self.assertEqual((rc1, out1), (rc2, out2))
            payload = json.loads(out1)
            self.assertEqual(payload["as_of"], datetime.date.today().isoformat())

    def test_suffix_probe_composite_fast_path(self):
        """H6-C2: a composite ID resolves through the index suffix-probe.

        C5 re-adjudication (ruling h-1ee0ed5b0da3 option (i), condition (d)):
        the archive name is production-canonical now (`solutions_<stamp>.md`
        — the family every production writer emits, compact_memory.py L208);
        the old synthetic `rotated_*` name asserted the PRE-C5 direction the
        sanctioned C5 validation intentionally inverts (non-canonical entries
        are dropped — see the exclusion pin below). DISCLOSED LOSS (condition
        (c)): canonical names are scan-visible, so the bounded-scan fallback
        could also resolve this shape — the scan-blind isolation was a
        synthetic-fixture property C5 retires by design; the probe fast path
        still executes on the index hit. All resolution/provenance assertions
        preserved (condition (b))."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / "archive" / "experience").mkdir(parents=True)
            (root / ".attic" / "runtime").mkdir(parents=True)
            (root / "experience" / "solutions.md").write_text(R2_SOLUTIONS_HDR6, encoding="utf-8")
            rel = "archive/experience/solutions_202601.md"  # canonical, allowlisted
            (root / rel).write_text(
                R2_SOLUTIONS_HDR6
                + "| A4F0-SOL-0009 | 2026-01-09 | [net] | ws-09 | Resolver lease "
                  "| Renew the lease |\n",
                encoding="utf-8",
            )
            (root / ".attic" / "runtime" / "experience_ids.json").write_text(
                json.dumps({"schema": 1, "entries": {"A4F0-SOL-0009": rel}}) + "\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "A4F0-SOL-0009", budget=10_000)
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols], ["A4F0-SOL-0009"])
            self.assertEqual(sols[0]["id_source"], "column")

    def test_suffix_probe_ambiguous_serial_tries_all_matches(self):
        """Two composite keys share one serial: the probe tries every sorted
        suffix match; the row lives in the SECOND file — resolution holds.

        C5 re-adjudication (ruling h-1ee0ed5b0da3 option (i)): both archive
        names are production-canonical `solutions_<stamp>.md` now (the old
        synthetic `empty_*`/`full_*` names asserted the pre-C5 direction —
        see the exclusion pin below). The distinguishing assertion (the row
        lives in the SECOND sorted match) is preserved unchanged."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / "archive" / "experience").mkdir(parents=True)
            (root / ".attic" / "runtime").mkdir(parents=True)
            (root / "experience" / "solutions.md").write_text(R2_SOLUTIONS_HDR6, encoding="utf-8")
            rel_a = "archive/experience/solutions_202601.md"
            rel_b = "archive/experience/solutions_202602.md"
            (root / rel_a).write_text(R2_SOLUTIONS_HDR6, encoding="utf-8")
            (root / rel_b).write_text(
                R2_SOLUTIONS_HDR6
                + "| BBBB-SOL-0010 | 2026-01-10 | [net] | ws-10 | Resolver issue "
                  "| Resolver fix |\n",
                encoding="utf-8",
            )
            (root / ".attic" / "runtime" / "experience_ids.json").write_text(
                json.dumps(
                    {"schema": 1, "entries": {"AAAA-SOL-0010": rel_a, "BBBB-SOL-0010": rel_b}}
                )
                + "\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "SOL-0010", budget=10_000)
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols], ["BBBB-SOL-0010"])
            self.assertEqual(sols[0]["path"], rel_b)

    def test_c5_noncanonical_archive_entry_dropped_does_not_drive_recall(self):
        """C5 exclusion pin — ruling h-1ee0ed5b0da3 condition (e) (net
        coverage gain; the existing C5 family does NOT cover this branch —
        its drops are traversal / tasks-dir / non-str / abs-outside /
        personalization / archive-SUBDIR, disclosed per the ruling). The
        inverted-direction counterpart of the two re-adjudicated H6-C2 pins:
        a syntactically VALID but NON-CANONICAL archive name (the old fixture
        shape) is DROPPED by `_load_index` and must NOT drive recall — the
        suffix probe misses gracefully, no crash, the bounded scan is
        unaffected (its `{stem}_*.md` globs never saw the file). The
        canonical control entry in the SAME attic still resolves: the drop
        is name-specific, not blanket. RED accounting: pre-C5 (HEAD f4fe08b)
        this entry DID drive recall — the old pins' green state at that HEAD
        is the RED evidence; battery run 1 captured the inversion
        (a12-battery-run1.txt)."""
        from scripts.record_exp import _load_index
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / "archive" / "experience").mkdir(parents=True)
            (root / ".attic" / "runtime").mkdir(parents=True)
            (root / "experience" / "solutions.md").write_text(R2_SOLUTIONS_HDR6, encoding="utf-8")
            noncanonical = "archive/experience/rotated_202601.md"
            canonical = "archive/experience/solutions_202602.md"
            (root / noncanonical).write_text(
                R2_SOLUTIONS_HDR6
                + "| AAAA-SOL-0011 | 2026-01-11 | [net] | ws-11 | Dropped entry "
                  "| Never surfaces post-C5 |\n",
                encoding="utf-8",
            )
            (root / canonical).write_text(
                R2_SOLUTIONS_HDR6
                + "| BBBB-SOL-0012 | 2026-01-12 | [net] | ws-12 | Canonical control "
                  "| Resolves post-C5 |\n",
                encoding="utf-8",
            )
            (root / ".attic" / "runtime" / "experience_ids.json").write_text(
                json.dumps(
                    {"schema": 1, "entries": {
                        "AAAA-SOL-0011": noncanonical,
                        "BBBB-SOL-0012": canonical,
                    }}
                )
                + "\n",
                encoding="utf-8",
            )
            # unit half: the loader drops the non-canonical entry
            loaded = _load_index(root)
            self.assertNotIn("AAAA-SOL-0011", loaded)
            self.assertEqual(loaded.get("BBBB-SOL-0012"), canonical)
            # recall half: the dropped entry does not drive recall — graceful miss
            payload = recall_workspace(root, "AAAA-SOL-0011", budget=10_000)
            sols = payload["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols], [])
            # control: the canonical entry in the same attic still resolves
            payload2 = recall_workspace(root, "BBBB-SOL-0012", budget=10_000)
            sols2 = payload2["sections"]["PREVIOUS SOLUTIONS"]
            self.assertEqual([e["id"] for e in sols2], ["BBBB-SOL-0012"])

    def test_c2_outcome_isolation_with_annotations(self):
        """Family (i): the C2 contract holds alongside the R2 annotations —
        composite identity + authorship isolation + provenance; experience
        entries never carry tool real_state."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / "experience" / "solutions.md").write_text(
                C2_SOLUTIONS_HEADER9
                + f"| {C2_CODE}-SOL-0007 | 2026-12-01 | [net] | ws-01 | Zebra timeout "
                + f"| Prefer IPv4 fallback | {C2_CODE}:agent | resolver-timeout | SOL-0001 |\n",
                encoding="utf-8",
            )
            payload = recall_workspace(root, "Zebra", today=datetime.date(2026, 12, 20))
            entry = payload["sections"]["PREVIOUS SOLUTIONS"][0]
            self.assertEqual(entry["id"], f"{C2_CODE}-SOL-0007")
            self.assertEqual(entry["id_source"], "column")
            self.assertNotIn(f"{C2_CODE}:agent", entry["snippet"])
            self.assertNotIn("resolver-timeout", entry["snippet"])
            self.assertNotIn("real_state", entry)
            self.assertIn("provenance", entry)


class TestExplicitIdAcrossInstances(unittest.TestCase):
    """A24 fold — v1.4 auditor finding #3 (HANDOFF.ru.md §3; operator word
    «делаем всё по отчету» 2026-12-24; citation rides the wave RESULT): the
    (installation, type, serial) TRIPLE survives query parsing, archive
    selection and ranking. The auditor defects: a query for the FULL
    composite ID returned the WRONG author's entry first (serial-only
    equivalence carried the same weight), and after compaction rotated the
    target row to the archive, a live entry with the same (TYPE, serial) from
    ANOTHER instance suppressed the archive lookup entirely. Folded from the
    external harness review_checks.py (meaning preserved; the auditor file
    stays untouched, outside the repo)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()

    def _book(self, label: str, identity: str) -> Path:
        from scripts.init_attic import init_workspace
        from scripts.record_exp import build_identity_scaffold, derive_instance_code

        root = self.base / label
        self.assertEqual(init_workspace(root, harness="codex")["status"], "OK")
        page = root / "personalization" / "identity.md"
        page.parent.mkdir(exist_ok=True, parents=True)
        text = build_identity_scaffold()
        text = text.replace(
            "- installation_identity:", "- installation_identity: " + identity
        )
        text = text.replace(
            "- instance_code:", "- instance_code: " + derive_instance_code(identity)
        )
        page.write_text(text, encoding="utf-8")
        return root

    def _add(self, root: Path, label: str) -> dict:
        from scripts.record_exp import record_entry

        data = record_entry(
            root, kind="solution", category="work", target="asset",
            summary="fixture " + label, outcome="fixture solved", confirm=True,
        )
        self.assertEqual(data["status"], "OK", data)
        return data

    def test_explicit_id_across_instances(self) -> None:
        """Auditor fold #3: the exact full-ID match returns FIRST at every
        stage — live, rotated (compaction moved the target row to the
        archive between queries), and repeat. Two instances issued
        CODE-SOL-0001 each; a serial-only equivalence must never outweigh the
        full ID, and a foreign live row with the same serial must never
        suppress the archive lookup of the exact record."""
        from scripts.compact_memory import compact_experience
        from scripts.recall import recall_workspace

        a = self._book("A", "fixture-A")
        b = self._book("B", "fixture-B")
        first = self._add(a, "first")
        second = self._add(b, "second")
        self.assertNotEqual(first["id"], second["id"])
        self.assertTrue(
            all(r["id"].endswith("-SOL-0001") for r in (first, second)),
            (first["id"], second["id"]),
        )
        for i in range(29):
            self._add(a, "filler " + str(i))
        # Model the already-merged book: BOTH source rows issued by
        # record_entry (harness: «Слияние строк смоделировано из двух
        # реальных результатов record_entry»).
        live = a / "experience/solutions.md"
        with live.open("a", encoding="utf-8") as fh:
            fh.write(second["row"].rstrip() + "\n")
        for stage in ("live", "rotated", "repeat"):
            if stage == "rotated":
                result = compact_experience(a, dry_run=False, confirm=True)
                self.assertEqual(result["status"], "COMPACTED")
                contents = live.read_text(encoding="utf-8")
                self.assertNotIn(first["id"], contents)
                self.assertIn(second["id"], contents)
                self.assertTrue(
                    any(
                        first["id"] in p.read_text(encoding="utf-8")
                        for p in (a / "archive/experience").glob("solutions_*.md")
                    )
                )
            for item in (first, second):
                q = item["id"]
                with self.subTest(stage=stage, query=q):
                    results = recall_workspace(a, q)["sections"]["PREVIOUS SOLUTIONS"]
                    self.assertTrue(results, "no results")
                    self.assertEqual(
                        results[0]["id"], q,
                        "full ID must return the exact entry first",
                    )

    def test_short_id_compatibility_and_author_ambiguity(self) -> None:
        """Same-phase adversarial (report §3 checkbox 2): the short SOL-1
        form stays compatible with the serial equivalence — and when two
        instances carry the SAME serial, both entries surface (the different
        authors/ids make the ambiguity visible; never a silent dedupe)."""
        from scripts.recall import recall_workspace

        a = self._book("A", "fixture-A")
        self._add(a, "first")
        b = self._book("B", "fixture-B")
        second = self._add(b, "second")
        live = a / "experience/solutions.md"
        with live.open("a", encoding="utf-8") as fh:
            fh.write(second["row"].rstrip() + "\n")
        results = recall_workspace(a, "SOL-1")["sections"]["PREVIOUS SOLUTIONS"]
        ids = [e["id"] for e in results]
        self.assertEqual(len(ids), len(set(ids)), ids)
        self.assertIn(second["id"], ids, ids)

    def test_duplicate_full_id_conflict_message(self) -> None:
        """Same-phase adversarial (report §3 checkbox 2): two DIFFERENT rows
        sharing ONE full composite ID in the same book = tamper/merge signal —
        recall surfaces a conflict instead of picking silently."""
        from scripts.recall import recall_workspace

        root = Path(self._tmp.name).resolve() / "conflict"
        (root / "experience").mkdir(parents=True)
        (root / "experience" / "solutions.md").write_text(
            C2_SOLUTIONS_HEADER9
            + "| EEEE-SOL-0007 | 2026-12-01 | [net] | ws-01 | First problem "
            + "| First solution | EEEE:agent | resolver-a | |\n"
            + "| EEEE-SOL-0007 | 2026-12-02 | [net] | ws-02 | Second problem "
            + "| Second solution | FFFF:agent | resolver-b | |\n",
            encoding="utf-8",
        )
        results = recall_workspace(root, "EEEE-SOL-0007")["sections"]["PREVIOUS SOLUTIONS"]
        self.assertGreaterEqual(len(results), 2, results)
        self.assertTrue(
            any(e.get("conflict") for e in results),
            "duplicate full ID must carry a conflict marker",
        )


if __name__ == "__main__":
    unittest.main()