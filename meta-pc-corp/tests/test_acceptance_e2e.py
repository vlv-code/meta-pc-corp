"""Cross-agent acceptance scenario — Agent A hands over to Agent B (backlog §8).

Delivered ADDITIVELY per the operator ruling 2026-12-18 (escalation
``h-06ff1f97054a`` / adjudication ``h-777dd8c090fb``): the Red-zone
lifecycle e2e in ``tests/test_integrity.py`` is retained untouched as the
plumbing-mechanics pin; this module is the full 10-step acceptance
contract, and backlog §8's "replace" is satisfied in substance.

Simulated personas, in-process: ``claude-code`` (Agent A) and ``codex``
(Agent B) are persona labels only — both phases drive the REAL product
surfaces (``init_attic``, ``record_exp``, ``curate_inbox.promote``,
``recall``) and no external harness CLI is ever required.

Context isolation is real: ``_agent_a_phase`` and ``_agent_b_phase`` are
separate functions; B receives ONLY the persisted attic root — every B-side
fact comes from disk state or from ``recall.py`` output, never from an
A-phase in-memory shortcut. B's tool reuse goes through the path B DISCOVERED
via recall (no name-guessing).

The 10-step map (phase → step → what is pinned):

A-phase — Agent A (persona ``claude-code``), task: "inventory the workstation records":
  1. A initializes the attic            → init_workspace OK, harness registered.
  2. A solves the inventory task        → draft tool run over A's records: rc 0, lists A's records.
  3. A leaves a script + source-recipe  → draft script persisted; recipe page with
                                          ``kind: source-recipe`` frontmatter in knowledge/.
  4. A leaves observations/failures     → record_entry failure + observation rows, stable
                                          IDs FAIL-0001 / OBS-0001.
  5. A promotes + tests the tool        → promote_draft PROMOTED; lifecycle card exists
                                          (Step 16 surface) with sha256 == canonical hash
                                          of the promoted bytes; promoted tool runs rc 0.
  6. A exits                            → phase boundary: B's signature takes only the root.

B-phase — Agent B (persona ``codex``), differently worded task:
  "take stock of the endpoint hardware for the quarterly audit":
  7. B starts with empty context + receives the differently worded task
                                        → the query carries NO identifier leakage from
                                          A's artifacts (no tool stem, no stable IDs,
                                          no recipe title/path — pinned by constant check).
  8. B discovers tool + recipe + pitfall via recall
                                        → RELEVANT TOOLS: exactly the promoted tool,
                                          status ``verified`` (card chain), id from the card;
                                          RELEVANT KNOWLEDGE: the recipe with its H1 title;
                                          KNOWN PITFALLS: FAIL-0001 + OBS-0001 (stable-ID regex);
                                          PREVIOUS SOLUTIONS: honestly EMPTY (A left none).
  9. B reuses them                      → B seeds its OWN record set and runs the
                                          discovered tool over it: rc 0, output contains
                                          B's records and NOT A's records.
  10. B records the new outcome         → record_entry solution OK; re-recall surfaces
                                          SOL-0001 (stable ID) carrying the new outcome.

Adversarial negatives (same phase, per the TDD obligation):
  N1 zero-overlap query → all sections honestly empty (nothing fabricated);
  N2 budget truncation → snippet total ≤ budget, ``dropped_by_budget`` ≥ 1;
  N3 absent A-artifacts (bare root) → B discovers nothing (no false positives);
  N4 recipe-eligibility → a directory README.md is never surfaced as a recipe
     even when its text is query-vocabulary-rich.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_A_TASK = "inventory the workstation records"
_B_TASK = "take stock of the endpoint hardware for the quarterly audit"

# Identifier-leakage contract for B's differently worded task (step 7):
# domain vocabulary may overlap (recall is substring-based — without overlap
# there is no discovery), but NO identifier of A's artifacts may appear.
_FORBIDDEN_IN_B_QUERY = (
    "list_assets",
    "hardware_recipe",
    "sol-",
    "fail-",
    "obs-",
    "source-recipe",
    "hardware inventory recipe",
    "rec-alpha",
    "ep-01",
    "inventory tool",
)

_RECIPE_REL = "knowledge/infrastructure/hardware_recipe.md"
_TOOL_REL = "tools/scripts/list_assets.py"
_STABLE_ID_RE = re.compile(r"^(SOL|FAIL|OBS)-\d{4}$")

_TOOL_SOURCE = (
    "# status: draft\n"
    "# purpose: List workstation hardware inventory\n"
    '"""List workstation hardware inventory records from the asset directory.\n'
    "\n"
    "Usage: list_assets.py <dir>  -> prints one \"<name>:<bytes>\" line per record.\n"
    '"""\n'
    "import sys\n"
    "from pathlib import Path\n"
    "\n"
    "\n"
    "def main() -> int:\n"
    '    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")\n'
    '    lines = sorted(f"{p.name}:{p.stat().st_size}" for p in root.iterdir() if p.is_file())\n'
    '    print("\\n".join(lines))\n'
    "    return 0\n"
    "\n"
    "\n"
    'if __name__ == "__main__":\n'
    "    raise SystemExit(main())\n"
)

_RECIPE_TEXT = (
    "---\n"
    "kind: source-recipe\n"
    "source: Helpdesk\n"
    "ttl_days: 30\n"
    "last_verified: 2026-12-18\n"
    "---\n"
    "\n"
    "# Hardware Inventory Recipe\n"
    "\n"
    "Take stock of endpoint hardware records and keep the listing reproducible:\n"
    "run the inventory tool over the record directory, then reconcile the output\n"
    "against the audit list. Page large directories to stay under rate limits.\n"
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _canon_hash(data: bytes) -> str:
    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


def _seed_records(directory: Path, names: tuple[str, ...]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_text("record line\n", encoding="utf-8")


def _run_tool(script: Path, data_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), str(data_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def _agent_a_phase(root: Path) -> None:
    """Steps 1-6: Agent A (persona ``claude-code``) works and hands over.

    A's task is `_A_TASK`. Everything A leaves behind must be discoverable
    by B through persisted state alone — A keeps no shared memory channel.
    """
    # Step 1 — A initializes the attic under its harness persona.
    from scripts.init_attic import init_workspace

    res = init_workspace(root, harness="claude-code")
    assert res["status"] == "OK", res

    # Step 2 — A solves its inventory task with a draft tool over its own records.
    _seed_records(root / "data" / "assets", ("rec-alpha.txt", "rec-beta.txt", "rec-gamma.txt"))
    draft_rel = "tools/drafts/list_assets.py"
    _write(root / draft_rel, _TOOL_SOURCE)
    proc_a = _run_tool(root / draft_rel, root / "data" / "assets")
    assert proc_a.returncode == 0, proc_a.stderr
    assert "rec-alpha.txt" in proc_a.stdout, proc_a.stdout

    # Step 3 — A leaves the source-recipe knowledge page.
    _write(root / _RECIPE_REL, _RECIPE_TEXT)

    # Step 4 — A leaves the failure (pitfall) and observation entries.
    from scripts.record_exp import record_entry

    rec_fail = record_entry(
        root,
        kind="failure",
        category="runtime",
        target=draft_rel,
        summary="bulk hardware scan hit rate limits on large directories",
        outcome="scan in pages and retry once",
        date_str="2026-12-18",
    )
    assert rec_fail["status"] == "OK", rec_fail
    rec_obs = record_entry(
        root,
        kind="observation",
        category="runtime",
        target="asset records",
        summary="endpoint record keys are case-sensitive",
        outcome="normalize keys before matching",
        date_str="2026-12-18",
    )
    assert rec_obs["status"] == "OK", rec_obs

    # Step 5 — A promotes the tool and tests the PROMOTED artifact.
    from scripts.curate_inbox import promote_draft

    promoted = promote_draft(
        root,
        draft_rel,
        target_name="list_assets.py",
        purpose="List workstation hardware inventory",
        safety="read-only",
    )
    assert promoted["status"] == "PROMOTED", promoted
    assert promoted["card"] == "tools/scripts/list_assets.meta.json", promoted

    # The lifecycle card (Step 16 surface) carries the canonical hash of the
    # exact promoted bytes and a verified status.
    import json

    card_path = root / "tools" / "scripts" / "list_assets.meta.json"
    assert card_path.is_file()
    card = json.loads(card_path.read_text(encoding="utf-8"))
    dest_bytes = (root / _TOOL_REL).read_bytes()
    assert card["status"] == "verified", card
    assert card["sha256"] == _canon_hash(dest_bytes), card

    proc_promoted = _run_tool(root / _TOOL_REL, root / "data" / "assets")
    assert proc_promoted.returncode == 0, proc_promoted.stderr
    assert proc_promoted.stdout == proc_a.stdout

    # Step 6 — A exits: the phase returns; only the persisted root carries on.


def _agent_b_phase(root: Path) -> dict[str, object]:
    """Steps 7-10: Agent B (persona ``codex``) starts from EMPTY context.

    Isolation contract: this function receives ONLY the persisted attic
    root. Every fact B acts on comes from disk or from ``recall.py`` output
    — in particular, the tool B reuses is the one B DISCOVERED (its path is
    taken from the recall entry, never hardcoded).
    """
    # Step 7 — B receives its differently worded task (module constant
    # `_B_TASK`; the leakage contract is pinned by the test method below).
    from scripts.recall import recall_workspace

    discovery = recall_workspace(root, _B_TASK, budget=4000)
    tools = discovery["sections"]["RELEVANT TOOLS"]
    knowledge = discovery["sections"]["RELEVANT KNOWLEDGE"]
    pitfalls = discovery["sections"]["KNOWN PITFALLS"]
    solutions = discovery["sections"]["PREVIOUS SOLUTIONS"]

    # Step 8 — discovery: exactly one tool (the promoted one, verified via
    # its lifecycle card), the recipe in knowledge, both pitfall entries,
    # and an honestly EMPTY previous-solutions section (A left none).
    assert [entry["path"] for entry in tools] == [_TOOL_REL], tools
    assert tools[0]["status"] == "verified", tools[0]
    assert tools[0]["id"] == "list_assets", tools[0]
    assert [entry["path"] for entry in knowledge] == [_RECIPE_REL], knowledge
    pitfall_ids = sorted(entry["id"] for entry in pitfalls)
    assert pitfall_ids == ["FAIL-0001", "OBS-0001"], pitfall_ids
    assert all(_STABLE_ID_RE.match(pid) for pid in pitfall_ids)
    assert solutions == [], solutions

    # Step 9 — B reuses the discovered tool over B's OWN record set.
    tool_entry = next(entry for entry in tools if entry["path"] == _TOOL_REL)
    _seed_records(root / "data" / "b_endpoints", ("ep-01.txt", "ep-02.txt"))
    proc_b = _run_tool(root / tool_entry["path"], root / "data" / "b_endpoints")
    assert proc_b.returncode == 0, proc_b.stderr
    assert "ep-01.txt" in proc_b.stdout, proc_b.stdout
    # Reuse is real reuse: A's records are NOT in B's run output.
    assert "rec-alpha" not in proc_b.stdout, proc_b.stdout

    # Step 10 — B records the new outcome; it becomes discoverable prior art.
    from scripts.record_exp import record_entry

    recorded = record_entry(
        root,
        kind="solution",
        category="inventory",
        target=tool_entry["path"],
        summary="reused the inventory tool for endpoint hardware stocktaking",
        outcome="audit list produced in one pass, paged-scan pitfall avoided",
        date_str="2026-12-18",
    )
    assert recorded["status"] == "OK", recorded

    after = recall_workspace(root, _B_TASK, budget=4000)
    sols = after["sections"]["PREVIOUS SOLUTIONS"]
    sol_ids = [entry["id"] for entry in sols]
    assert sol_ids == ["SOL-0001"], sol_ids
    assert all(_STABLE_ID_RE.match(sid) for sid in sol_ids)
    assert "endpoint hardware" in sols[0]["snippet"].lower(), sols[0]

    return {
        "discovery": discovery,
        "tool_entry": tool_entry,
        "tool_stdout": proc_b.stdout,
        "solutions_after": sols,
        "recorded": recorded,
    }


class TestAcceptanceScenarioE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic-a2b"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_ten_step_scenario(self) -> None:
        # Steps 1-6 assert their own contracts inside `_agent_a_phase`;
        # steps 7-10 assert inside `_agent_b_phase`. This method runs the
        # scenario end to end and re-pins the hand-critical facts.
        _agent_a_phase(self.root)
        result = _agent_b_phase(self.root)

        discovery = result["discovery"]
        self.assertEqual(discovery["status"], "OK")
        self.assertEqual(
            [entry["path"] for entry in discovery["sections"]["RELEVANT TOOLS"]],
            [_TOOL_REL],
        )
        self.assertEqual(discovery["sections"]["RELEVANT KNOWLEDGE"][0]["title"],
                         "Hardware Inventory Recipe")
        self.assertEqual(
            sorted(entry["id"] for entry in discovery["sections"]["KNOWN PITFALLS"]),
            ["FAIL-0001", "OBS-0001"],
        )
        self.assertEqual(discovery["sections"]["PREVIOUS SOLUTIONS"], [])
        # Step 9 evidence: B's run lists B's records only.
        self.assertIn("ep-02.txt", result["tool_stdout"])
        self.assertNotIn("rec-alpha", result["tool_stdout"])
        # Step 10 evidence: the new outcome is prior art with a stable ID.
        self.assertEqual(result["recorded"]["status"], "OK")
        self.assertEqual(
            [entry["id"] for entry in result["solutions_after"]], ["SOL-0001"]
        )

    def test_step7_b_query_carries_no_identifier_leakage(self) -> None:
        low = _B_TASK.lower()
        for token in _FORBIDDEN_IN_B_QUERY:
            self.assertNotIn(token, low, f"B query leaks identifier: {token!r}")
        # The query is genuinely differently worded from A's task...
        self.assertNotIn(_A_TASK, low)
        # ...yet shares the domain vocabulary recall needs to discover.
        self.assertIn("hardware", low)
        self.assertIn("endpoint", low)


class TestAcceptanceNegatives(unittest.TestCase):
    """Honest-negative contract: recall never fabricates (steps 8/10 negatives)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic-neg"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_n1_zero_overlap_query_returns_honest_empty_sections(self) -> None:
        from scripts.recall import recall_workspace

        _agent_a_phase(self.root)
        payload = recall_workspace(self.root, "zzqxwy", budget=4000)
        self.assertEqual(payload["status"], "OK")
        for entries in payload["sections"].values():
            self.assertEqual(entries, [])
        self.assertEqual(payload["dropped_by_budget"], 0)

    def test_n2_budget_truncation_is_honored(self) -> None:
        from scripts.recall import recall_workspace

        _agent_a_phase(self.root)
        payload = recall_workspace(self.root, _B_TASK, budget=30)
        total = sum(
            len(entry["snippet"])
            for entries in payload["sections"].values()
            for entry in entries
        )
        self.assertLessEqual(total, 30)
        self.assertGreaterEqual(payload["dropped_by_budget"], 1)

    def test_n3_absent_artifacts_yield_no_false_positives(self) -> None:
        from scripts.recall import recall_workspace

        bare = Path(self._tmp.name) / "bare"
        bare.mkdir()
        payload = recall_workspace(bare, _B_TASK, budget=4000)
        self.assertEqual(payload["status"], "OK")
        for entries in payload["sections"].values():
            self.assertEqual(entries, [], "recall fabricated a match on an empty workspace")

    def test_n4_directory_readme_is_not_recipe_eligible(self) -> None:
        from scripts.recall import recall_workspace

        _agent_a_phase(self.root)
        # A query-vocabulary-rich README must NOT be surfaced as knowledge.
        _write(
            self.root / "knowledge" / "infrastructure" / "README.md",
            "# Infrastructure Guide\n\nTake stock of endpoint hardware records here.\n",
        )
        payload = recall_workspace(self.root, _B_TASK, budget=4000)
        knowledge_paths = [
            entry["path"] for entry in payload["sections"]["RELEVANT KNOWLEDGE"]
        ]
        self.assertIn(_RECIPE_REL, knowledge_paths)
        self.assertNotIn("knowledge/infrastructure/README.md", knowledge_paths)

    def test_n5_removed_artifact_leaves_no_false_substitute(self) -> None:
        # The sharp bite of the discovery chain: with A's recipe REMOVED from
        # the persisted state, B's discovery must honestly return an empty
        # knowledge section — never a fabricated or substitute candidate.
        from scripts.recall import recall_workspace

        _agent_a_phase(self.root)
        (self.root / _RECIPE_REL).unlink()
        payload = recall_workspace(self.root, _B_TASK, budget=4000)
        self.assertEqual(payload["sections"]["RELEVANT KNOWLEDGE"], [])
        # The surviving artifacts are still honestly discovered (the loss is
        # localized, not a blanket failure).
        self.assertEqual(
            [entry["path"] for entry in payload["sections"]["RELEVANT TOOLS"]],
            [_TOOL_REL],
        )


if __name__ == "__main__":
    unittest.main()