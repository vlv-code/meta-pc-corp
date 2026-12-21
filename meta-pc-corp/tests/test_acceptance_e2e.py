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
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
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


class TestDistSyncAcceptance(unittest.TestCase):
    """E1/D1 Phase-2 (packet h-def9be0a1ba9, operator adjudication VERBATIM):
    sync-dist publication channel — acceptance families (a)–(g).

    Scope/security: OS-temp fixtures only; the --execute mechanics run against
    a TEMP git-repo fixture — the REAL repo is touched read-only (dry-run +
    git archive/rev-parse/status only); NO network; NO push machinery against
    the real repo (the --push path is inert until a remote + operator word);
    NO YAML library (structural pins, stdlib-only discipline).
    """

    WRAPPER_ROOT = Path(__file__).resolve().parents[2]
    SYNC_SCRIPT = REPO_ROOT / "scripts" / "sync_dist_branch.py"

    # -- helpers ---------------------------------------------------------------

    def _git(self, *args: str, cwd: Path, binary: bool = False):
        if binary:
            # encoding/errors would force TEXT mode — the binary path omits them
            # (the X1 raw-parity pin compares git-object bytes).
            return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True)
        return subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )

    def _head(self, repo: Path | None = None) -> str:
        return self._git("rev-parse", "HEAD", cwd=repo or self.WRAPPER_ROOT).stdout.strip()

    def _build(self, rev: str | None = None, repo_root: Path | None = None):
        from scripts.sync_dist_branch import build_archive

        return build_archive(rev or self._head(), repo_root=repo_root or self.WRAPPER_ROOT)

    def _extract_map(self, mapping: dict[str, bytes], dest: Path) -> Path:
        for rel, data in mapping.items():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return dest

    def _py(self, args: list[str], cwd: Path) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, *args], cwd=str(cwd), capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            data = json.loads(proc.stdout) if proc.stdout.strip() else {}
        except json.JSONDecodeError:
            data = {"_raw": proc.stdout[:300], "_stderr": proc.stderr[:300]}
        return proc.returncode, data

    def _cr_member_count(self, tar_bytes: bytes) -> int:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
            return sum(
                1 for m in tf.getmembers()
                if m.isfile() and b"\r" in tf.extractfile(m).read()
            )

    def _make_fixture_repo(self, root: Path) -> str:
        """TEMP repo fixture mirroring the two-layer layout (archive source)."""
        prod = root / "meta-pc-corp"
        (prod / "scripts").mkdir(parents=True)
        (prod / "docs").mkdir()
        (prod / "plugin.json").write_text('{"name": "meta-pc-corp"}\n', encoding="utf-8")
        (prod / "scripts" / "tool.py").write_text("# committed tool\n", encoding="utf-8")
        (prod / "note.md").write_text("# committed note\n", encoding="utf-8")
        (prod / "scratch_ignored.txt").write_text("ignored\n", encoding="utf-8")
        (root / ".gitignore").write_text("scratch_ignored.txt\n", encoding="utf-8")
        self._git("init", "-q", cwd=root)
        self._git("add", "-A", cwd=root)
        self._git("-c", "user.name=fixture", "-c", "user.email=fixture@localhost",
                  "commit", "-q", "-m", "fixture", cwd=root)
        # The external-doc residue is created AFTER the commit — a file on
        # disk that was never committed (the real-repo audit-doc shape).
        (prod / "docs" / "external-audit.md").write_text("# UNTRACKED residue\n", encoding="utf-8")
        return self._head(repo=root)

    def _scoped_status(self) -> str:
        """Repo-status snapshot scoped to the paths the script could touch."""
        proc = self._git("status", "--porcelain", "--", "meta-pc-corp", ".github",
                         cwd=self.WRAPPER_ROOT)
        return proc.stdout

    # -- (a) archive-build leg: LF binding, parity, residues, mechanics ------

    def test_a1_archive_build_lf_binding_and_raw_parity(self) -> None:
        """(a) X1 BINDING: the -c core.autocrlf=false build is CR-free AND
        raw-identical to the git objects (byte-equality pin)."""
        full, dist = self._build()
        self.assertGreater(len(full), 50)
        self.assertEqual(
            [rel for rel, data in full.items() if b"\r" in data], [],
            "LF binding violation: CR bytes in the pinned-rev build",
        )
        self.assertEqual([rel for rel, data in dist.items() if b"\r" in data], [])
        rev = self._head()
        mismatches = [
            rel for rel, data in sorted(full.items())
            if self._git("show", f"{rev}:meta-pc-corp/{rel}",
                         cwd=self.WRAPPER_ROOT, binary=True).stdout != data
        ]
        self.assertEqual(mismatches, [], "raw-parity vs git objects broken")

    def test_a2_plain_archive_counterexample_environment_honest(self) -> None:
        """(a) X1 counterexample — environment-honest, BOTH branches asserted
        (no silent skip): plain `git archive` diverges to CRLF exactly when
        core.autocrlf=true; the LF-flag build is CR-free unconditionally."""
        rev = self._head()
        cfg = self._git("config", "--get", "core.autocrlf", cwd=self.WRAPPER_ROOT).stdout.strip()
        plain_cr = self._cr_member_count(
            subprocess.run(["git", "archive", f"{rev}:meta-pc-corp"],
                           cwd=str(self.WRAPPER_ROOT), capture_output=True).stdout
        )
        full, _dist = self._build(rev)
        lf_cr = sum(1 for data in full.values() if b"\r" in data)
        self.assertEqual(lf_cr, 0)
        if cfg == "true":
            self.assertGreater(
                plain_cr, 0,
                "counterexample: plain archive should diverge (CRLF) on autocrlf=true",
            )
        else:
            self.assertEqual(plain_cr, 0, "plain archive is LF when autocrlf is not true")

    def test_a3_residue_absence_and_worktree_extras_shape(self) -> None:
        """(a) residue-absence pin: untracked/gitignored files NEVER enter the
        archive build (the external-doc shape as the fixture)."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "fixture-repo"
            repo.mkdir()
            rev = self._make_fixture_repo(repo)
            full, _dist = self._build(rev, repo_root=repo)
            self.assertIn("plugin.json", full)
            self.assertIn("scripts/tool.py", full)
            self.assertIn("note.md", full)
            self.assertNotIn("docs/external-audit.md", full)  # untracked
            self.assertNotIn("scratch_ignored.txt", full)     # gitignored
            prod = repo / "meta-pc-corp"
            disk = {p.relative_to(prod).as_posix() for p in prod.rglob("*") if p.is_file()}
            extras = sorted(disk - set(full))
            self.assertEqual(extras, ["docs/external-audit.md", "scratch_ignored.txt"])

    def test_a4_dry_run_default_and_execute_mechanics(self) -> None:
        """(a/F1) dry-run is the DEFAULT against the real repo (read-only
        proof); --execute refuses without the target branch (F1: branch
        creation = operator-word topology); the execute mechanics run on a
        TEMP fixture repo — never the real repo."""
        self.assertTrue(self.SYNC_SCRIPT.is_file(), "sync script absent")
        rev = self._head()
        before = self._scoped_status()
        rc, d = self._py([str(self.SYNC_SCRIPT), "--source", rev, "--json"], REPO_ROOT)
        self.assertEqual(rc, 0, d)
        self.assertEqual(d.get("status"), "OK")
        self.assertIn("dist_set_files", d)
        self.assertEqual(self._scoped_status(), before, "dry-run mutated the real repo")
        # --execute without the dist branch -> honest refusal, zero mutations
        rc, d = self._py(
            [str(self.SYNC_SCRIPT), "--source", rev, "--execute", "--commit", "--json"],
            REPO_ROOT,
        )
        self.assertNotEqual(rc, 0)
        self.assertEqual(d.get("status"), "REFUSED_NO_TARGET_BRANCH")
        self.assertIn("operator word", json.dumps(d))
        self.assertEqual(self._scoped_status(), before)
        # fixture-repo execute mechanics (temp repo ONLY — the fixture carries
        # the REAL product tree so the fail-closed validation passes; an
        # ignored stray proves the precise staging keeps it out of the synced
        # tree). The real repo is NEVER executed against.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "fixture-repo"
            repo.mkdir()
            shutil.copytree(
                REPO_ROOT, repo / "meta-pc-corp",
                ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
            )
            (repo / ".gitignore").write_text("scratch_ignored.txt\n", encoding="utf-8")
            (repo / "scratch_ignored.txt").write_text("ignored stray\n", encoding="utf-8")
            self._git("init", "-q", cwd=repo)
            self._git("add", "-A", cwd=repo)
            self._git("-c", "user.name=fixture", "-c", "user.email=fixture@localhost",
                      "commit", "-q", "-m", "fixture", cwd=repo)
            fixture_rev = self._head(repo=repo)
            self._git("checkout", "-q", "-b", "dist", cwd=repo)
            rc, d = self._py(
                [str(self.SYNC_SCRIPT), "--source", fixture_rev, "--target", "dist",
                 "--execute", "--commit", "--repo-root", str(repo), "--json"],
                REPO_ROOT,
            )
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("status"), "SYNCED")
            _full, dist_set = self._build(fixture_rev, repo_root=repo)
            tracked = sorted(self._git("ls-files", cwd=repo).stdout.splitlines())
            self.assertEqual(tracked, sorted(dist_set))
            msg = self._git("log", "-1", "--format=%B", cwd=repo).stdout
            self.assertIn(fixture_rev, msg, "sync commit must pin the source SHA (F5)")
            # push leg: inert until a remote exists (refuses BEFORE any mutation)
            rc, d = self._py(
                [str(self.SYNC_SCRIPT), "--source", fixture_rev, "--target", "dist",
                 "--execute", "--commit", "--push", "--repo-root", str(repo), "--json"],
                REPO_ROOT,
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(d.get("status"), "REFUSED_NO_REMOTE")
            self.assertIn("operator word", json.dumps(d))
            tracked_after = sorted(self._git("ls-files", cwd=repo).stdout.splitlines())
            self.assertEqual(tracked_after, sorted(dist_set), "push refusal mutated the repo")

    # -- (b) list allow/deny family -------------------------------------------

    def test_b1_dist_set_list_checks_and_exclusion_filter(self) -> None:
        """(b) allow/deny list family — live arithmetic (X5), never hardcoded:
        F2 exclusion, skill census vs the product floor, managed floor, no
        .agents service roles, no traversal, plugin identity at root."""
        full, dist = self._build()
        self.assertFalse(
            [r for r in dist if r.startswith(("docs/", "tests/"))],
            "F2 exclusion leaked into the dist set",
        )
        self.assertTrue(any(r.startswith("docs/") for r in full))
        self.assertTrue(any(r.startswith("tests/") for r in full))
        self.assertLess(len(dist), len(full))
        from scripts.update_attic import EXPECTED_MANAGED_SCRIPTS, EXPECTED_MANAGED_SKILLS

        skills = {
            r.split("/")[1] for r in dist
            if r.startswith("skills/") and r.endswith("SKILL.md")
        }
        self.assertEqual(skills, set(EXPECTED_MANAGED_SKILLS))
        managed = {
            r[len("scripts/"):] for r in dist
            if r.startswith("scripts/") and r.endswith(".py")
        }
        self.assertTrue(
            set(EXPECTED_MANAGED_SCRIPTS) <= managed,
            "managed floor incomplete in the dist set",
        )
        self.assertFalse([r for r in dist if r.startswith(".agents/")])
        self.assertFalse([r for r in dist if r.startswith("/") or ".." in Path(r).parts])
        for name in ("plugin.json", "gemini-extension.json", ".claude-plugin/marketplace.json",
                     ".cursor-plugin/marketplace.json", "hooks/hooks.json"):
            self.assertIn(name, dist)
        pj = json.loads(dist["plugin.json"].decode("utf-8"))
        self.assertEqual(pj.get("name"), "meta-pc-corp")
        self.assertIn("$schema", pj)
        for m in (".claude-plugin/marketplace.json", ".cursor-plugin/marketplace.json"):
            manifest = json.loads(dist[m].decode("utf-8"))
            self.assertEqual(manifest["plugins"][0]["source"], "./")
        self.assertIn("${CLAUDE_PLUGIN_ROOT}", dist["hooks/hooks.json"].decode("utf-8"))

    # -- (c) clean-root legs ----------------------------------------------------

    def test_c1_clean_root_chain_on_dist_set(self) -> None:
        """(c) the clean-root chain on the F2-excluded dist tree (the actual
        published artifact): init -> HEALTHY_ACTIVE, inspect, privacy walk
        CLEAN (live count), hooks install + verify PASS (C30 identity)."""
        _full, dist = self._build()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = self._extract_map(dist, tmp_path / "dist-root")
            ws = tmp_path / "workspace"
            rc, d = self._py(
                ["scripts/init_attic.py", "--target", str(ws), "--harness", "codex", "--json"],
                root,
            )
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("status"), "OK")
            self.assertEqual(d.get("state_after"), "HEALTHY_ACTIVE")
            rc, d = self._py(["scripts/inspect_attic.py", "--target", str(ws), "--json"], root)
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("state"), "HEALTHY_ACTIVE")
            rc, d = self._py(
                ["scripts/check_privacy.py", "--profile", "portable-export",
                 "--audit-tree", "--root", ".", "--json"],
                root,
            )
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("status"), "CLEAN")
            self.assertEqual(d.get("scanned_files"), len(dist), "live count vs dist set")
            rc, d = self._py(
                ["hooks/install.py", "install", "--harness", "codex", "--target", str(ws), "--json"],
                root,
            )
            self.assertEqual(rc, 0, d)
            rc, d = self._py(
                ["hooks/install.py", "verify", "--harness", "codex", "--target", str(ws), "--json"],
                root,
            )
            self.assertEqual(rc, 0, d)
            h = d.get("harnesses", {}).get("codex", {})
            self.assertTrue(h.get("ok"), h)
            self.assertTrue(h.get("checks", {}).get("config"))
            self.assertTrue(h.get("checks", {}).get("identity"))

    # -- (d) update/rollback + refusals ------------------------------------------

    def test_d1_update_from_dist_and_rollback_roundtrip(self) -> None:
        """(d/F5) update-from-dist + rollback via the EXISTING update_attic
        machinery — the dist tree (excluded set) as the update source."""
        _full, dist = self._build()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dist1 = self._extract_map(dist, tmp_path / "dist-rev1")
            ws = tmp_path / "ws"
            rc, _d = self._py(
                ["scripts/init_attic.py", "--target", str(ws), "--harness", "codex", "--json"],
                REPO_ROOT,
            )
            self.assertEqual(rc, 0)
            rc, d = self._py(
                ["scripts/update_attic.py", "check", "--source", str(dist1),
                 "--target", str(ws), "--json"],
                REPO_ROOT,
            )
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("status"), "UP_TO_DATE")
            dist2 = self._extract_map(dist, tmp_path / "dist-rev2")
            marker = "# sync-dist fixture rev2 marker\n"
            recall = dist2 / "scripts" / "recall.py"
            recall.write_text(marker + recall.read_text(encoding="utf-8"), encoding="utf-8")
            rc, d = self._py(
                ["scripts/update_attic.py", "check", "--source", str(dist2),
                 "--target", str(ws), "--json"],
                REPO_ROOT,
            )
            self.assertEqual(d.get("status"), "UPDATE_AVAILABLE")
            rc, d = self._py(
                ["scripts/update_attic.py", "apply", "--source", str(dist2),
                 "--target", str(ws), "--confirm-write", "--json"],
                REPO_ROOT,
            )
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("status"), "UPDATED")
            journal = d.get("journal_path")
            self.assertTrue(journal)
            deployed = ws / ".attic" / "scripts" / "recall.py"
            self.assertTrue(deployed.read_text(encoding="utf-8").startswith(marker))
            rc, d = self._py(
                ["scripts/update_attic.py", "restore", "--journal", str(ws / journal),
                 "--target", str(ws), "--json"],
                REPO_ROOT,
            )
            self.assertEqual(rc, 0, d)
            self.assertEqual(d.get("status"), "RESTORED")
            self.assertFalse(
                deployed.read_text(encoding="utf-8").startswith(marker),
                "rollback did not remove the rev2 marker",
            )

    def test_d2_refusals_corrupted_partial_and_version_drift(self) -> None:
        """(d/F5) refusal shapes: partial/corrupted source -> composition
        refusal; version drift under --check-report -> REFUSED_STALE_CHECK
        with zero mutations; junk source -> source refusal family."""
        _full, dist = self._build()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "ws"
            self._py(
                ["scripts/init_attic.py", "--target", str(ws), "--harness", "codex", "--json"],
                REPO_ROOT,
            )
            partial = self._extract_map(dist, tmp_path / "dist-partial")
            (partial / "scripts" / "recall.py").unlink()
            rc, d = self._py(
                ["scripts/update_attic.py", "apply", "--source", str(partial),
                 "--target", str(ws), "--confirm-write", "--json"],
                REPO_ROOT,
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(d.get("status"), "REFUSED_SOURCE_COMPOSITION")
            # version drift: stale check report vs mutated source -> zero mutations
            dist1 = self._extract_map(dist, tmp_path / "dist-rev1")
            rc, chk = self._py(
                ["scripts/update_attic.py", "check", "--source", str(dist1),
                 "--target", str(ws), "--json"],
                REPO_ROOT,
            )
            self.assertEqual(chk.get("status"), "UP_TO_DATE")
            report = tmp_path / "check-report.json"
            report.write_text(json.dumps(chk), encoding="utf-8")
            drift = self._extract_map(dist, tmp_path / "dist-drift")
            marker = "# drift marker\n"
            r2 = drift / "scripts" / "recall.py"
            r2.write_text(marker + r2.read_text(encoding="utf-8"), encoding="utf-8")
            rc, d = self._py(
                ["scripts/update_attic.py", "apply", "--source", str(drift),
                 "--target", str(ws), "--confirm-write", "--check-report", str(report), "--json"],
                REPO_ROOT,
            )
            self.assertNotEqual(rc, 0)
            self.assertEqual(d.get("status"), "REFUSED_STALE_CHECK")
            deployed = ws / ".attic" / "scripts" / "recall.py"
            self.assertFalse(
                deployed.read_text(encoding="utf-8").startswith(marker),
                "stale-check refusal mutated the workspace",
            )
            # junk source -> source refusal family
            junk = tmp_path / "junk-source"
            junk.mkdir()
            (junk / "plugin.json").write_text('{"name": "meta-pc-corp"}\n', encoding="utf-8")
            rc, d = self._py(
                ["scripts/update_attic.py", "check", "--source", str(junk),
                 "--target", str(ws), "--json"],
                REPO_ROOT,
            )
            self.assertNotEqual(rc, 0)
            self.assertIn(d.get("status"), ("REFUSED_SOURCE", "REFUSED_SOURCE_COMPOSITION"))

    # -- (e) dist README pins ----------------------------------------------------

    def test_e1_dist_readme_pins(self) -> None:
        """(e/F6) dist README pins — presence + installation section + no
        wrapper badge (META-PROJECT:ENTRY never inside the product archive)."""
        _full, dist = self._build()
        self.assertIn("README.md", dist)
        self.assertIn("README.ru.md", dist)
        readme = dist["README.md"].decode("utf-8")
        self.assertIn("## Multi-Harness Installation", readme)
        self.assertIn("hooks/install.py", readme)
        self.assertNotIn("META-PROJECT:ENTRY", readme)
        self.assertNotIn("Built with Meta-Project", readme)

    # -- (f) PENDING stub — double surface ---------------------------------------

    @unittest.skip(
        "PENDING (E1/F4, packet h-def9be0a1ba9): real-address download + live "
        "update scenario — unblock condition: repository remote appears + "
        "operator word (activation); never a silent skip"
    )
    def test_f1_pending_real_address_download_and_live_update(self) -> None:
        """Honest PENDING stub — double surface #1 (the skip reason string)."""
        raise AssertionError("PENDING stub EXECUTED — activation without the operator word")

    def test_f2_pending_doc_line_in_sync_script(self) -> None:
        """(f) double surface #2 — the sync script documents the PENDING leg
        (docstring + module constant), matching the skip reason."""
        import scripts.sync_dist_branch as sync_dist

        doc = sync_dist.__doc__ or ""
        self.assertIn("PENDING", doc)
        self.assertIn("remote", doc)
        self.assertIn("operator word", doc)
        self.assertEqual(
            sync_dist.PENDING_UNBLOCK_CONDITION,
            "repository remote appears + operator word (activation)",
        )

    # -- (g) inert workflow artifact ---------------------------------------------

    def test_g1_inert_workflow_structural_pins(self) -> None:
        """(g/F3-(ii)/X2) the inert workflow artifact — structural pins, NO
        YAML library (stdlib-only discipline); activation condition documented
        in the header."""
        yaml_path = self.WRAPPER_ROOT / ".github" / "workflows" / "sync-dist.yml"
        self.assertTrue(yaml_path.is_file(), "inert workflow artifact absent (F3-(ii))")
        text = yaml_path.read_text(encoding="utf-8")
        self.assertNotIn("\t", text, "YAML forbids tabs")
        self.assertIn("INERT ARTIFACT", text)
        self.assertIn("ACTIVATION CONDITION", text)
        first_key = next(
            ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")
        )
        self.assertTrue(first_key.startswith("name:"), first_key)
        for needle in ("on:", "push:", "workflow_dispatch:", "jobs:", "sync-dist:", "runs-on:",
                       "actions/checkout", "meta-pc-corp/scripts/sync_dist_branch.py"):
            self.assertIn(needle, text)


class TestCompatibilityMatrix(unittest.TestCase):
    """E2 doc-pins — packet h-05ca5c7706c6 (adjudicated H1-a/H3/H4/H5-a VERBATIM).

    Family A (doc-pin): hooks/README.md carries the «Compatibility
    Verification Matrix» — exactly the seven aspect rows (backlog §E2 terms)
    x 7 harness columns + «Проверенные версии» + «Происхождение установки»;
    every verdict cell = LIVE-stamp | PENDING(blocker) | UNVERIFIED — never
    silent; the EXISTING Compatibility Truth Matrix (rows + the L87 Step-14
    note) stays PINNED untouched (zero edits there per the adjudication).
    Family B: the «Strict validation (Antigravity)» subsection with the
    explicit no-deletion statement + the forwarding shape. The no-deletion
    FACT itself is attested by zero-diff checks (dispatcher cross-check +
    guardian), NOT by a product test reading ../ — disclosed design choice:
    no cross-layer reads in product tests.
    PENDING stub: the E1 F4 double surface — honest skip naming the exact
    unblock condition + the doc mirror.
    Adversarial: malformed-cell / missing-row / silent-cell negatives ride
    the same RED phase — doc-facing (the absent section fails them); the
    synthetic validator self-test is a green-from-start pin (E1 precedent,
    disclosed).
    """

    README = REPO_ROOT / "hooks" / "README.md"

    ASPECTS = (
        "обнаружение пакета",
        "установка",
        "регистрация",
        "фактическая работа хуков",
        "запуск навыка",
        "полная задача в клиенте",
        "локальный режим без плагина",
    )
    HARNESSES = (
        "Antigravity",
        "Claude Code",
        "ZCode",
        "Codex",
        "Gemini CLI",
        "GitHub Copilot",
        "Cursor",
    )
    EXTRA_COLS = ("Проверенные версии", "Происхождение установки")
    MATRIX_HEADING = "## Compatibility Verification Matrix"
    UNBLOCK_PHRASE = "claude/antigravity/gemini CLIs + operator word"

    STAMP_RE = re.compile(
        r"^LIVE \d{4}-\d{2}-\d{2} @ [0-9a-f]{7,40} · plugin \d+\.\d+\.\d+"
        r" · client (unverified|[A-Za-z0-9][A-Za-z0-9._-]*)$"
    )
    VERSIONS_RE = re.compile(
        r"^(plugin \d+\.\d+\.\d+ @ [0-9a-f]{7,40} · .+"
        r"|UNVERIFIED|PENDING \(.+\))$"
    )
    PROVENANCE_RE = re.compile(
        r"^(checkout@[0-9a-f]{7,40} · local · \d{4}-\d{2}-\d{2}"
        r"|UNVERIFIED|PENDING \(.+\))$"
    )

    # -- parsing helpers (test-side validators) ---------------------------------

    def _text(self) -> str:
        self.assertTrue(self.README.is_file(), "hooks/README.md absent")
        return self.README.read_text(encoding="utf-8")

    def _section(self, text: str, heading: str) -> str:
        """The heading line .. next H2 heading (H3 subsections stay inside)."""
        lines = text.splitlines()
        matches = [i for i, ln in enumerate(lines) if ln.strip() == heading]
        self.assertTrue(matches, f"section absent: {heading!r}")
        start = matches[0]
        end = len(lines)
        for i in range(start + 1, len(lines)):
            if lines[i].startswith("## "):
                end = i
                break
        return "\n".join(lines[start:end])

    def _table_rows(self, section: str) -> list[list[str]]:
        rows = [
            [c.strip() for c in ln.strip().strip("|").split("|")]
            for ln in section.splitlines()
            if ln.strip().startswith("|")
        ]
        return [r for r in rows if not all(set(c) <= {"-", ":", " "} for c in r)]

    def _cell_verdict_ok(self, cell: str) -> bool:
        if cell == "UNVERIFIED":
            return True
        if cell.startswith("LIVE "):
            return bool(self.STAMP_RE.match(cell))
        if cell.startswith("PENDING (") and cell.endswith(")"):
            return len(cell) > len("PENDING ()")
        return False

    # -- family A (doc-pin) -------------------------------------------------------

    def test_a1_matrix_section_and_header_shape(self) -> None:
        section = self._section(self._text(), self.MATRIX_HEADING)
        rows = self._table_rows(section)
        self.assertTrue(rows, "matrix table absent inside the section")
        self.assertEqual(
            rows[0],
            ["Aspect", *self.HARNESSES, *self.EXTRA_COLS],
            "matrix header shape drift (H1-a: 7 aspects x 7 harnesses + 2 extra)",
        )

    def test_a2_existing_truth_matrix_pinned(self) -> None:
        """Green-from-start invariance pin — the EXISTING matrix + L87 note
        stay untouched (adjudication: ZERO edits to that table/note)."""
        text = self._text()
        self.assertIn("| Harness | Schema | Integration | Live |", text)
        for harness in self.HARNESSES:
            self.assertIn(f"| {harness} | PASS | PASS | PENDING |", text)
        self.assertIn("Live-column status (audit 2026-12-18", text)

    def test_a3_exactly_seven_aspect_rows(self) -> None:
        """Missing-row negative — the label column is EXACTLY the seven
        backlog §E2 terms, in order."""
        section = self._section(self._text(), self.MATRIX_HEADING)
        rows = self._table_rows(section)
        labels = [r[0] for r in rows[1:]]
        self.assertEqual(
            labels, list(self.ASPECTS),
            "aspect rows must be exactly the seven backlog §E2 terms",
        )

    def test_a4_verdict_cells_no_silent(self) -> None:
        """Silent-cell negative — every verdict cell is LIVE-stamp |
        PENDING(blocker) | UNVERIFIED; never empty, never out-of-vocabulary."""
        section = self._section(self._text(), self.MATRIX_HEADING)
        rows = self._table_rows(section)
        for row in rows[1:]:
            self.assertEqual(len(row), 10, f"row width drift: {row[0]!r}")
            for cell in row[1:8]:
                self.assertTrue(
                    self._cell_verdict_ok(cell),
                    f"silent/malformed verdict cell: {cell!r}",
                )

    def test_a5_stamp_and_provenance_regexes(self) -> None:
        """H4 format pins — LIVE cells carry the full stamp; the provenance
        column carries checkout@SHA form; at least one LIVE leg landed."""
        section = self._section(self._text(), self.MATRIX_HEADING)
        rows = self._table_rows(section)
        stamps = []
        for row in rows[1:]:
            for cell in row[1:8]:
                if cell.startswith("LIVE "):
                    self.assertRegex(cell, self.STAMP_RE)
                    stamps.append(cell)
            versions, provenance = row[8], row[9]
            if versions.startswith("plugin "):
                self.assertRegex(versions, self.VERSIONS_RE)
            if provenance.startswith("checkout@"):
                self.assertRegex(provenance, self.PROVENANCE_RE)
        self.assertTrue(stamps, "no LIVE cells — the product-side legs did not land")

    def test_a6_validator_rejects_malformed_cells(self) -> None:
        """Synthetic adversarial self-test (green-from-start pin — the
        validator is test-side infrastructure): the vocabulary rejects
        malformed / silent / out-of-vocabulary cells."""
        ok = self._cell_verdict_ok
        self.assertTrue(ok("LIVE 2026-12-21 @ 223b520 · plugin 1.0.0 · client unverified"))
        self.assertTrue(ok("UNVERIFIED"))
        self.assertTrue(ok("PENDING (no harness CLIs on host)"))
        self.assertFalse(ok(""))
        self.assertFalse(ok("LIVE"))
        self.assertFalse(ok("PENDING"))
        self.assertFalse(ok("PENDING ()"))
        self.assertFalse(ok("DONE (x)"))
        self.assertFalse(ok("LIVE 2026-12-21 @ 223b520 · plugin 1.0.0"))
        self.assertFalse(ok("LIVE 2026-12-21 @ zzz1234 · plugin 1.0.0 · client unverified"))

    # -- family B (Antigravity constraint note) -----------------------------------

    def test_b1_antigravity_note_present(self) -> None:
        text = self._text()
        self.assertIn("### Strict validation (Antigravity)", text)
        self.assertIn("no plugin identity at root", text)
        self.assertIn('source: "./meta-pc-corp"', text)
        self.assertIn("subdirectory installs", text)

    def test_b2_no_deletion_statement(self) -> None:
        text = self._text()
        self.assertIn("No resources are deleted", text)
        self.assertIn("wrapper tree stays fully intact", text)

    # -- H3 tails-resolution subsection -------------------------------------------

    def test_t1_tails_resolution_subsection(self) -> None:
        text = self._text()
        self.assertIn("### v1.1 tails resolution", text)
        for needle in ("Step 10", "Step 6", "closed-by-reference",
                       "weak_spots", "Step 14"):
            self.assertIn(needle, text)

    # -- PENDING stub (E1 F4 double surface) --------------------------------------

    @unittest.skip(
        "PENDING (E2/H2, packet h-05ca5c7706c6): live-validator + live-client "
        "legs — unblock condition: host carries claude/antigravity/gemini CLIs "
        "+ operator word; never a silent skip"
    )
    def test_s1_pending_stub_live_harness_legs(self) -> None:
        """Honest PENDING stub — double surface #1 (the skip reason string)."""
        raise AssertionError("PENDING stub EXECUTED — unblock without the operator word")

    def test_s2_pending_stub_doc_mirror(self) -> None:
        """Double surface #2 — the doc names the same unblock condition."""
        text = self._text()
        self.assertIn(self.UNBLOCK_PHRASE, text)


if __name__ == "__main__":
    unittest.main()