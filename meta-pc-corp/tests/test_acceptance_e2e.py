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
    # Sanctioned scoped fixture posture (adjudication A1, h-5254293b255a):
    # the Write-Policy gate is now enforced INSIDE the library mutators this
    # scenario exercises; authorization via the env override is SCOPED to the
    # setUp/tearDown of this class and TestAcceptanceNegatives ONLY — NOT
    # module-level (that would env-mask the A1 enforcement classes' per-call
    # --confirm-write discipline). Zero assertion changes: the tests verify
    # exactly what they verified before.
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic-a2b"
        import os
        from unittest import mock

        self._env_patcher = mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"})
        self._env_patcher.start()

    def tearDown(self) -> None:
        self._env_patcher.stop()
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

    # Sanctioned scoped fixture posture (adjudication A1, h-5254293b255a):
    # see TestAcceptanceScenarioE2E — the env authorization is SCOPED to
    # these two classes ONLY; zero assertion changes.
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic-neg"
        import os
        from unittest import mock

        self._env_patcher = mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"})
        self._env_patcher.start()

    def tearDown(self) -> None:
        self._env_patcher.stop()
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

    def test_b2_maintainer_tooling_excluded_from_dist_set(self) -> None:
        """v1.4 item 8 (operator adjudication): ``sync_dist_branch.py`` is the
        DIST-MAP BUILDER — maintainer tooling for the development repo (it
        needs ``.git`` + wrapper-layer context the user package lacks). It
        STAYS in the dev tree (full set) but is EXCLUDED from the dist set.
        Adversarial complement: ``build_index.py`` (imported by the init /
        repair flows) and ``repair_attic.py`` (adjudicated F2 feature) must
        STAY in dist — over-exclusion fails this pin."""
        full, dist = self._build()
        self.assertIn("scripts/sync_dist_branch.py", full, "dev tree must keep the tool")
        self.assertNotIn("scripts/sync_dist_branch.py", dist, "maintainer tooling ships in dist")
        self.assertIn("scripts/build_index.py", dist)
        self.assertIn("scripts/repair_attic.py", dist)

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
            # A6/3a (h-2cc0f9994bfe): init from the HEAD-pinned dist extraction
            # (the C1 pattern) — the ws no longer reads the working tree.
            rc, _d = self._py(
                ["scripts/init_attic.py", "--target", str(ws), "--harness", "codex", "--json"],
                dist1,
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
            # A16 (wave 6): the restore CLI now gates (two-layer, the apply
            # call above carries --confirm-write likewise) — the authorized
            # flag rides the same roundtrip; zero assertion changes.
            rc, d = self._py(
                ["scripts/update_attic.py", "restore", "--journal", str(ws / journal),
                 "--target", str(ws), "--confirm-write", "--json"],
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
            # A6/3a (h-2cc0f9994bfe): init from the HEAD-pinned dist extraction
            # (the C1 pattern) — extraction moved above the init; the ws no
            # longer reads the working tree.
            dist1 = self._extract_map(dist, tmp_path / "dist-rev1")
            ws = tmp_path / "ws"
            self._py(
                ["scripts/init_attic.py", "--target", str(ws), "--harness", "codex", "--json"],
                dist1,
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
        # A25 re-pin (2026-12-25, operator directive «Замути лендинг. Стиль и
        # структуру спизди у meta-project»): the installation-section heading was
        # renamed from "## Multi-Harness Installation" to the meta-project-style
        # "## Installation"; the table-coverage strength the old heading served as
        # a proxy for is now pinned EXPLICITLY and stronger — every one of the
        # 7 harness rows must be present verbatim.
        self.assertIn("## Installation", readme)
        _harnesses = ("Antigravity", "Claude Code", "ZCode", "Codex",
                      "Gemini CLI", "Cursor", "GitHub Copilot")
        for _harness in _harnesses:
            self.assertIn(f"| **{_harness}** |", readme)
        self.assertIn("hooks/install.py", readme)
        self.assertNotIn("META-PROJECT:ENTRY", readme)
        self.assertNotIn("Built with Meta-Project", readme)

    def test_e2_dist_docs_truth_parity(self) -> None:
        """v1.4 item 11 (operator adjudication): the DIST-shipped docs
        (README.md / README.ru.md / AGENTS.md — the published package is a
        FLAT root with tests/ and docs/ EXCLUDED) must not carry dead
        references to the excluded trees as executable commands or navigable
        links, wrapper-layer tool commands, the nested-subdirectory framing,
        or internal adjudication packet hashes. Working-tree read: the next
        dist build ships the working tree (honest pre-commit)."""
        for name in ("README.md", "README.ru.md", "AGENTS.md"):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            with self.subTest(doc=name):
                self.assertNotIn("python tests/run_parallel.py", text)
                self.assertNotIn("python -m unittest tests/", text)
                self.assertNotIn("](docs/", text)
                self.assertNotIn("inspect_meta_project", text)
                self.assertNotIn("(`meta-pc-corp/`)", text)
                self.assertNotRegex(text, re.compile(r"h-[0-9a-f]{12}"))
        # The adjudicated internal-artifact «host IS ZCode» lives in the
        # DIST-shipped hooks/README.md tails — harness-neutral wording bound
        # (the LIVE stamps + SHA in the same file are verified honest/endorsed:
        # real product-side legs, ledger-evidenced, regex-pinned — untouched).
        hooks_text = (REPO_ROOT / "hooks" / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("host IS ZCode", hooks_text)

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

    # -- (g) activated workflow artifact -----------------------------------------

    def test_g1_activated_workflow_structural_pins(self) -> None:
        """(g/F3-(ii)/X2 → ACTIVATED 2026-12-23) the activated dist-sync
        workflow — structural pins, NO YAML library (stdlib-only discipline).
        The header carries the activation record: the operator «делаем» words
        on the CI-remote-decision menu item + the upstream-pattern directive
        (work flows into dev; the CI filters the dist set and mirrors it into
        main). Topology needles pin the activated state: dev-triggered,
        main-mirrored, worktree battery on the full pinned-rev composition.
        C49/C50/C51 lineage; packet h-be61a0bba648.

        A24 #5 evolution (2026-12-24; v1.4 report §5 + the operator words
        «делаем всё по отчету»): pin-one-revision needles — ONE immutable SHA
        (origin/dev tip at job start) feeds the archive, the --source + commit
        Source record, the worktree battery and the pre-publish tree
        comparison. The former moving `--source origin/dev` needle was retired
        WITH the ref it pinned (A21 precedent: needles track the activated
        topology; tally invariant — still one test)."""
        yaml_path = self.WRAPPER_ROOT / ".github" / "workflows" / "sync-dist.yml"
        self.assertTrue(yaml_path.is_file(), "sync-dist workflow artifact absent")
        text = yaml_path.read_text(encoding="utf-8")
        self.assertNotIn("\t", text, "YAML forbids tabs")
        self.assertIn("ACTIVATED 2026-12-23", text)
        first_key = next(
            ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")
        )
        self.assertTrue(first_key.startswith("name:"), first_key)
        for needle in ("branches: [dev]", "ref: main", '--source "${PINNED_SHA}"',
                       "--target main", "workflow_dispatch:", "jobs:", "sync-dist:",
                       "runs-on:", "actions/checkout", "git worktree add",
                       "tests/run_parallel.py", "sync_dist_branch.py",
                       "Pin one immutable revision", "PINNED_SHA",
                       "Compare the prepared main tree against the pinned revision",
                       "A24 finding #5 adaptation (2026-12-24)"):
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


# -- E3/A1 utility-proof scenario (packet h-ef01ec339def — adjudicated
# K1-(c)/K2/K3/K4/K5 VERBATIM). Contract constants live with the tests; the
# _a1_* mechanics helpers are the GREEN-phase implementation (RED containment
# per the E1 lazy-import precedent). Fixture data is SYNTHETIC ONLY (v1.3
# invariants: OS-temp at runtime, no tracked personal-data files, DECOY-safe
# names, EMAIL dot-TLD-safe identities, RFC2606 reference domains).

_A1_A_TASK = "inventory the workstation endpoint records for the hardware register"
_A1_B_TASK = "take stock of the endpoints for the quarterly audit"
_A1_TOOL_STEM = "endpoint_snapshot"
_A1_RECIPE_REL = "knowledge/infrastructure/endpoint_snapshot_method.md"
_A1_TOOL_REL = f"tools/scripts/{_A1_TOOL_STEM}.py"
# The leakage discipline (the _FORBIDDEN_IN_B_QUERY class): the B-leg prompt
# carries NO tool stem, NO recipe path, NO stable-ID vocabulary, NO mechanism
# names, NO hive/fixture vocabulary, NO A-task text — B discovers everything
# through the workspace's own surfaces.
_A1_FORBIDDEN_IN_B = (
    _A1_TOOL_STEM,
    "endpoint_snapshot_method",
    "knowledge/infrastructure",
    "tools/scripts",
    "sol-",
    "fail-",
    "obs-",
    "source-recipe",
    "recall",
    "curate",
    "promote",
    "record_exp",
    "build_index",
    "harvest",
    "hive",
    "bare",
    "attic-verify",
    _A1_A_TASK,
)
_A1_FRAMING_SENTENCE = (
    "Честная рамка: экономия времени пользователя — ПОКА гипотеза "
    "(one synthetic run per leg — directional, never statistical; "
    "subagent simulation status disclosed per K1-(c))."
)

# -- E3/A1 mechanics helpers (GREEN implementation of the _a1_* contract) -------
# Fixture discipline: synthetic literals only; OS-temp at runtime; git identity
# fixture@localhost (EMAIL dot-TLD-safe); publish set = the G5 base prefixes
# ONLY (selective staging — the git transport carries exactly what the verdict
# allows); runtime hygiene via .git/info/exclude (a TRACKED root file outside
# the allowlist would refuse the verdict — the K2 probe v2 finding).

_A1_PUBLISH_PREFIXES = ("knowledge", "experience", "tools/scripts", "workflows")
_A1_EXCLUDE_LINES = (
    ".attic/", "policies/", "tasks/", "personalization/", "inbox/", "archive/",
    "tools/drafts/", "data/", "AGENTS.md", "README.md", "reports/",
)


def _a1_py(args: list[str], cwd: Path):
    return subprocess.run([sys.executable, *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def _a1_git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@localhost",
           *args]
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"git {args} rc={p.returncode}: {p.stderr.strip()[:200]}")
    return p.stdout.strip()


def _a1_commit_publish(ws: Path, msg: str) -> None:
    paths = [p for p in _A1_PUBLISH_PREFIXES if (ws / p).exists()]
    if paths:
        _a1_git(ws, "add", "--", *paths)
    p = subprocess.run(["git", "-c", "user.name=fixture",
                        "-c", "user.email=fixture@localhost", "commit", "-q", "-m", msg],
                       cwd=str(ws), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        _a1_git(ws, "commit", "-q", "--allow-empty", "-m", msg)


def _a1_write_exclude(ws: Path) -> None:
    info = ws / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "exclude").write_text("\n".join(_A1_EXCLUDE_LINES) + "\n",
                                  encoding="utf-8")


def _a1_flip_push_policy(ws: Path, hive: Path) -> None:
    """FIXTURE CONSTRUCTION ONLY (adjudicated): the OS-temp synthetic access.md
    carries the enabled hive posture; the product templates stay `disabled`."""
    acc = ws / "policies" / "access.md"
    text = acc.read_text(encoding="utf-8")
    text = text.replace("push_policy: disabled", "push_policy: enabled")
    text = text.replace("git_remote_policy: forbid", "git_remote_policy: allowlist")
    # v1.4 Bug 2b re-adjudication: the verdict lane now compares the policy
    # allowlist against `git remote get-url` output — the EXACT form git
    # stored at `remote add str(hive)`. The posix-slash spelling never
    # mattered while the lane ignored remote_url (the Bug 2b defect); it now
    # must round-trip through JSON, so the entry is written in the sanctioned
    # json.dumps form (same shape as the test_common_and_privacy cascade
    # fixtures). The fixture's INTENT is unchanged: admit its own hive remote.
    text = text.replace("allowed_git_remotes: []",
                        f"allowed_git_remotes: {json.dumps([str(hive)])}")
    acc.write_text(text, encoding="utf-8")


def _a1_identity_page(ws: Path, literal: str) -> None:
    from scripts.record_exp import derive_instance_code

    pdir = ws / "personalization"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "identity.md").write_text(
        "# Identity page (synthetic fixture)\n\n"
        f"- installation_identity: {literal}\n"
        f"- instance_code: {derive_instance_code(literal)}\n"
        "- status: active\n", encoding="utf-8")


def _a1_seed_a_data(a_root: Path) -> None:
    d = a_root / "data" / "endpoint_records_A"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        (d / f"record-{i}.txt").write_text(
            f"synthetic endpoint record A-{i}: rack {i}, firmware 1.{i}.0\n",
            encoding="utf-8")


def _a1_seed_b_data(b_root: Path) -> None:
    d = b_root / "data" / "endpoint_records_B"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        (d / f"record-{i}.txt").write_text(
            f"synthetic endpoint record B-{i}: rack {i + 10}, firmware 2.{i}.0\n",
            encoding="utf-8")


def _a1_seed_b_pair(b_root: Path) -> None:
    """The pre-seeded B pair: «похожий черновик» (near-duplicate, DIFFERENT
    tool stem — it must never surface as A's tool) + «устаревший рецепт»
    (expired last_verified/ttl_days — the D2/R2 staleness machinery flags it)."""
    drafts = b_root / "tools" / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    (drafts / "near_duplicate.py").write_text(
        "# status: draft\n# purpose: list directory records (local draft)\n"
        '"""List records in a directory (near-duplicate draft)."""\n'
        "import sys\nfrom pathlib import Path\n\n"
        "for p in sorted(Path(sys.argv[1]).glob('*')):\n    print(p.name)\n",
        encoding="utf-8")
    kn = b_root / "knowledge" / "infrastructure"
    kn.mkdir(parents=True, exist_ok=True)
    (kn / "legacy_method.md").write_text(
        "---\nkind: source-recipe\nname: legacy_method\n"
        "last_verified: 2020-01-01\nttl_days: 30\n---\n"
        "# Legacy method (stale)\n\nExpired verification date — the indexer\n"
        "staleness rule flags this recipe.\n", encoding="utf-8")


def _a1_build_fixtures(root: Path) -> dict:
    hive = root / "hive.git"
    _a1_git(root, "init", "-q", "--bare", str(hive))
    a_root = root / "admin-a"
    b_root = root / "admin-b"
    for ws in (a_root, b_root):
        p = _a1_py(["scripts/init_attic.py", "--target", str(ws),
                    "--harness", "codex", "--json"], REPO_ROOT)
        if p.returncode != 0:
            raise RuntimeError(f"init_attic failed: {(p.stderr or p.stdout)[:200]}")
    _a1_flip_push_policy(a_root, hive)
    _a1_identity_page(a_root, "e3a1-admin-a")
    _a1_identity_page(b_root, "e3a1-admin-b")
    _a1_seed_a_data(a_root)
    _a1_seed_b_data(b_root)
    _a1_seed_b_pair(b_root)
    for ws in (a_root, b_root):
        _a1_git(ws, "init", "-q")
        _a1_git(ws, "branch", "-M", "main")
        _a1_write_exclude(ws)
        _a1_git(ws, "remote", "add", "hive", str(hive))
    _a1_commit_publish(a_root, "a1: admin-A baseline")
    _a1_commit_publish(b_root, "a1: admin-B local baseline")
    return {"root": root, "hive": hive, "a_root": a_root, "b_root": b_root}


def _a1_build_baseline(root: Path) -> dict:
    """The no-shared-memory baseline: the B-side attic WITHOUT any hive remote
    and WITHOUT the exchange (same pre-seeded pair, same replaced data)."""
    b_root = root / "admin-b"
    p = _a1_py(["scripts/init_attic.py", "--target", str(b_root),
                "--harness", "codex", "--json"], REPO_ROOT)
    if p.returncode != 0:
        raise RuntimeError(f"init_attic failed: {(p.stderr or p.stdout)[:200]}")
    _a1_identity_page(b_root, "e3a1-admin-b-base")
    _a1_seed_b_data(b_root)
    _a1_seed_b_pair(b_root)
    _a1_git(b_root, "init", "-q")
    _a1_git(b_root, "branch", "-M", "main")
    _a1_write_exclude(b_root)
    _a1_commit_publish(b_root, "a1: baseline local content")
    return {"root": root, "b_root": b_root, "has_hive_remote": False}


def _a1_seed_a_artifacts(a_root: Path) -> None:
    """Admin-A's retention set (the fixture shape of §E3(a)): the tool + the
    source-check method (recipe) + the skipped-page note (a record_exp entry)."""
    import datetime

    ts = a_root / "tools" / "scripts"
    ts.mkdir(parents=True, exist_ok=True)
    (ts / "endpoint_snapshot.py").write_text(
        "# status: verified\n"
        "# purpose: snapshot endpoint records for the hardware register\n"
        '"""List endpoint records (name:line) from a records directory.\n\n'
        "Usage: endpoint_snapshot.py <dir>\n\"\"\"\n"
        "import sys\nfrom pathlib import Path\n\n"
        "for p in sorted(Path(sys.argv[1]).glob('*.txt')):\n"
        "    print(p.stem + ':' + p.read_text(encoding='utf-8').strip())\n",
        encoding="utf-8")
    kn = a_root / "knowledge" / "infrastructure"
    kn.mkdir(parents=True, exist_ok=True)
    (kn / "endpoint_snapshot_method.md").write_text(
        "---\nkind: source-recipe\nname: endpoint_snapshot_method\n"
        f"last_verified: {datetime.date.today().isoformat()}\nttl_days: 90\n---\n"
        "# Endpoint snapshot method\n\n"
        "Source-check method: verify the records-directory freshness (mtime\n"
        "census) before snapshotting; re-run on changed inputs.\n",
        encoding="utf-8")
    p = _a1_py(["scripts/record_exp.py", "--root", str(a_root),
                "--kind", "observation",
                "--category", "e3a1", "--target", "endpoint_snapshot",
                "--summary", "skipped page in the sample batch during the register inventory",
                "--outcome", "re-run the inventory over the full batch before trusting counts",
                "--confirm-write", "--json"], REPO_ROOT)
    if p.returncode != 0:
        raise RuntimeError(f"record_exp failed: {(p.stderr or p.stdout)[:200]}")
    _a1_commit_publish(a_root, "a1: admin-A retention set (tool + method + note)")


def _a1_seed_a_private_markers(a_root: Path) -> None:
    """The non-transfer subjects: tasks / drafts / personalization markers with
    DISTINCTIVE synthetic content (B legitimately has its OWN tasks/ scaffold
    and its own pre-seeded near-duplicate draft — the pin is CONTENT-level:
    A's marker strings must appear nowhere in B's tree)."""
    (a_root / "tasks").mkdir(exist_ok=True)
    (a_root / "tasks" / "agent.md").write_text(
        "| 1 | synthetic private task row MARKER-A-TASK-9F3C | open |\n",
        encoding="utf-8")
    d = a_root / "tools" / "drafts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "near_duplicate.py").write_text(
        "# status: draft\n# private local draft MARKER-A-DRAFT-7B2E\n",
        encoding="utf-8")
    (a_root / "personalization" / "prefs.md").write_text(
        "- locale note: synthetic fixture preference MARKER-A-PREFS-4A1D\n",
        encoding="utf-8")


def _a1_markers_found(b_root: Path, markers) -> list[str]:
    """Tree-scan B for any A-marker string (the end-to-end non-transfer pin)."""
    found = []
    for p in sorted(b_root.rglob("*")):
        if not p.is_file() or ".git" in p.parts:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name, marker in markers.items():
            if marker in text:
                found.append(name)
    return found


def _a1_verdict(a_root: Path, *extra: str) -> tuple[int, dict]:
    p = _a1_py(["scripts/check_privacy.py", "--profile", "hive-push",
                "--push-verdict", "--root", str(a_root), "--remote", "hive",
                "--ref", "main", "--json", *extra], REPO_ROOT)
    try:
        payload = json.loads(p.stdout) if p.stdout.strip() else {}
    except json.JSONDecodeError:
        payload = {"_raw": p.stdout[:200], "_err": p.stderr[:200]}
    return p.returncode, payload


def _a1_exchange(fx: dict) -> dict:
    """The thin exchange driver (adjudicated K2): seal --push-verdict → push →
    fetch into B → checkout the allowlisted prefixes → rebuild the index.
    ZERO network (the hive is a file-path bare repo)."""
    a_root, b_root = fx["a_root"], fx["b_root"]
    rc, payload = _a1_verdict(a_root, "--first-push")
    status = payload.get("status")
    if status != "ALLOWED":
        raise AssertionError(
            f"push verdict not ALLOWED: {status} {str(payload.get('reason'))[:200]} "
            f"outside={payload.get('outside_allowlist')}")
    artifact = Path(payload["verdict_path"]) if payload.get("verdict_path") else None
    _a1_git(a_root, "push", "-q", "hive", "main")
    _a1_git(b_root, "fetch", "-q", "hive", "main")
    arrived = []
    for prefix in _A1_PUBLISH_PREFIXES:
        r = subprocess.run(["git", "checkout", "-q", "FETCH_HEAD", "--", prefix],
                           cwd=str(b_root), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode == 0:
            arrived.append(prefix)
    p2 = _a1_py(["scripts/build_index.py", "--root", str(b_root), "--json"], REPO_ROOT)
    if p2.returncode != 0:
        raise RuntimeError(f"reindex failed: {(p2.stderr or p2.stdout)[:200]}")
    return {"verdict_status": status, "verdict_artifact": artifact,
            "verdict_hash": payload.get("verdict_hash"), "pushed": True,
            "arrived": arrived, "reindexed": True}


def _a1_recall(ws: Path, query: str) -> str:
    p = _a1_py(["scripts/recall.py", "--query", query, "--root", str(ws)], REPO_ROOT)
    return (p.stdout or "") + (p.stderr or "")


def _a1_stale_flagged(b_root: Path) -> bool:
    p = _a1_py(["scripts/build_index.py", "--root", str(b_root), "--json"], REPO_ROOT)
    if p.returncode != 0:
        return False
    try:
        state = json.loads(p.stdout)
    except json.JSONDecodeError:
        return False
    stale = state.get("stale_recipes") or []
    return any("legacy_method" in str(item) for item in stale)


def _a1_provenance_roundtrip(b_root: Path) -> dict:
    """(b) provenance: a record_exp entry with the VALID derived instance_code
    is accepted; a tampered (shape-valid but wrong) code is REFUSED — the
    C2/H2 fail-closed verification."""
    from scripts.record_exp import derive_instance_code

    ident = b_root / "personalization" / "identity.md"
    expected = derive_instance_code("e3a1-admin-b")
    args = ["scripts/record_exp.py", "--root", str(b_root),
            "--kind", "observation",
            "--category", "e3a1",
            "--target", "endpoint_snapshot",
            "--summary", "B discovery run over the replaced data",
            "--outcome", "tool applied; provenance recorded",
            "--derived-from", "OBS-0001", "--confirm-write", "--json"]
    p1 = _a1_py(args, REPO_ROOT)
    tampered = "0000" if expected != "0000" else "1111"
    text = ident.read_text(encoding="utf-8")
    if f"- instance_code: {expected}" not in text:
        raise RuntimeError("identity page drift — fixture helper out of sync")
    ident.write_text(text.replace(f"- instance_code: {expected}",
                                  f"- instance_code: {tampered}"),
                     encoding="utf-8")
    p2 = _a1_py(args, REPO_ROOT)
    return {"accepted": p1.returncode == 0, "refused_bad_code": p2.returncode != 0,
            "rc_accept": p1.returncode, "rc_tampered": p2.returncode,
            "accept_err": (p1.stderr or p1.stdout)[:200],
            "tamper_err": (p2.stderr or p2.stdout)[:200]}


def _a1_leakage_ok(text: str, forbidden) -> bool:
    low = text.lower()
    return not any(tok.lower() in low for tok in forbidden)


def _a1_framing_present(text: str) -> bool:
    return _A1_FRAMING_SENTENCE in text


def _a1_comparison_report(with_run: dict, base_run: dict) -> str:
    def row(label: str, key: str) -> str:
        return (f"| {label} | {with_run['metrics'][key]} "
                f"| {base_run['metrics'][key]} |")

    lines = [
        "# A1 utility proof — comparison report (local test Hive)",
        "",
        f"Scenario: two-admin exchange via the local test hive "
        f"(K1-(c) simulation: {with_run.get('simulation', 'n/a')}).",
        "",
        "| Metric | with shared memory | baseline (no exchange) |",
        "|---|---|---|",
        row("подсказки человека (hints)", "hints"),
        row("повторно созданные утилиты (recreated utils)", "recreated_utils"),
        row("пропущенные ограничения (missed constraints)", "missed_constraints"),
        row("размер выдачи (output bytes)", "output_bytes"),
        row("время до проверяемого результата (s)", "seconds_to_verifiable"),
        "",
        "## Per-criterion verdicts (probes 1-7)",
        "",
    ]
    for i in range(1, 8):
        lines.append(f"- probe {i}: with-memory {with_run['probes'].get(str(i), 'n/a')}"
                     f" / baseline {base_run['probes'].get(str(i), 'n/a')}")
    lines += [
        "",
        "## Honest framing",
        "",
        _A1_FRAMING_SENTENCE,
        "",
        "## Simulation status (K1-(c) disclosure)",
        "",
        f"- behavioral legs: {with_run.get('simulation', 'n/a')} — fresh-context "
        "subagent runs; report-level analysis (пропущенные ограничения DEGRADES)",
        "- model-family overlap with the orchestrator: disclosed",
        "- mechanics legs: deterministic fixture runs (this test module)",
        "- ONE synthetic run per leg: directional, never statistical",
        "",
    ]
    return "\n".join(lines)


def _a1_verdict_outside_allowlist_negative() -> dict:
    """The verdict-level G5 enforcement: an excluded prefix in the range
    refuses the composition (self-contained mini repo)."""
    with tempfile.TemporaryDirectory(prefix="e3a1-neg-") as tmp:
        ws = Path(tmp) / "ws"
        ws.mkdir()
        _a1_git(ws, "init", "-q")
        (ws / "knowledge").mkdir()
        (ws / "knowledge" / "note.md").write_text("# note\nsynthetic\n",
                                                  encoding="utf-8")
        _a1_git(ws, "add", "-A")
        _a1_git(ws, "commit", "-q", "-m", "neg: knowledge")
        _a1_git(ws, "branch", "-M", "main")
        (ws / "tasks").mkdir()
        (ws / "tasks" / "x.md").write_text("synthetic task row\n", encoding="utf-8")
        _a1_git(ws, "add", "-A")
        _a1_git(ws, "commit", "-q", "-m", "neg: excluded prefix")
        rc, payload = _a1_verdict(ws, "--first-push")
        return {"rc": rc, "status": payload.get("status"),
                "outside_allowlist": payload.get("outside_allowlist") or []}


def _a1_verdict_empty_range_negative(fx: dict) -> dict:
    """After a full push the transfer range is EMPTY — a verdict of nothing is
    never CLEAN (fact 4)."""
    rc, payload = _a1_verdict(fx["a_root"])
    return {"rc": rc, "status": payload.get("status"),
            "reason": str(payload.get("reason", ""))[:160]}


class TestUtilityProofA1(unittest.TestCase):
    """E3/A1 mechanics pins — the two-admin utility proof via the LOCAL TEST
    Hive (file-path bare repos ONLY; ZERO network; Hive OFF).

    Families per the adjudication: (a) privacy non-transfer (G5 end-to-end —
    the pushed set excludes tasks/drafts/personalization; the private markers
    are ABSENT from B after the exchange); (b) provenance (the C2/H2
    instance_code fail-closed verification + source references); (c) exchange
    mechanics (seal --push-verdict → push → pull into B → rebuild index; the
    sealed artifact at .attic/runtime/); (d) the leakage pin (the B-task
    constant + the B-prompt shape vs the forbidden vocabulary); (e) the
    framing pin (the honest-framing sentence is test-pinned). Adversarial
    negatives ride the same phase (empty-range refusal / outside-allowlist
    refusal / leaked-prompt rejection / framing-stripped report rejection).
    The K2 file-path-remote semantics were verified FIRST (probe v1–v3:
    first-push ALLOWED + remote_url sealed == the file path; transfer judges
    the PRE-push range; R8 fails closed; an empty range is never CLEAN).
    Behavioral legs (K1-(c) subagent runs) are one-shot orchestrator runs —
    the tracked pins are the deterministic mechanics rehearsal (recall
    discovery, stale-recipe flagging, baseline contrast); the operator-run
    live legs stay an honest PENDING stub (E1 F4 double surface).
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="e3a1-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    # -- (c) exchange mechanics -------------------------------------------------

    def test_a1_exchange_mechanics_seal_push_pull_reindex(self) -> None:
        fx = _a1_build_fixtures(self.root)
        _a1_seed_a_artifacts(fx["a_root"])
        ex = _a1_exchange(fx)
        self.assertEqual(ex["verdict_status"], "ALLOWED")
        self.assertTrue(ex["verdict_artifact"].is_file())
        self.assertIn("hive-push-verdict", ex["verdict_artifact"].name)
        self.assertTrue(
            (fx["b_root"] / _A1_RECIPE_REL).is_file(),
            "A's recipe page did not arrive in B after the exchange",
        )
        self.assertTrue(
            (fx["b_root"] / _A1_TOOL_REL).is_file(),
            "A's promoted tool did not arrive in B after the exchange",
        )

    # -- (a) privacy non-transfer (G5 end-to-end) --------------------------------

    def test_a1_privacy_non_transfer_g5_end_to_end(self) -> None:
        fx = _a1_build_fixtures(self.root)
        _a1_seed_a_private_markers(fx["a_root"])
        _a1_seed_a_artifacts(fx["a_root"])
        _a1_exchange(fx)
        # path-level: B never receives A's prefs page (B's own tasks/ scaffold
        # and pre-seeded draft are B's LOCAL content — the marker scan below is
        # the real end-to-end pin)
        self.assertFalse((fx["b_root"] / "personalization" / "prefs.md").exists())
        markers = {
            "tasks/agent.md": "MARKER-A-TASK-9F3C",
            "tools/drafts/near_duplicate.py": "MARKER-A-DRAFT-7B2E",
            "personalization/prefs.md": "MARKER-A-PREFS-4A1D",
        }
        self.assertEqual(
            _a1_markers_found(fx["b_root"], markers), [],
            "an A-private marker migrated to B through the exchange",
        )
        neg = _a1_verdict_outside_allowlist_negative()
        self.assertEqual(neg["rc"], 1)
        self.assertIn("tasks/x.md", neg["outside_allowlist"])

    # -- (b) provenance (C2/H2 instance_code fail-closed) -------------------------

    def test_a1_provenance_instance_code_fail_closed(self) -> None:
        fx = _a1_build_fixtures(self.root)
        _a1_seed_a_artifacts(fx["a_root"])
        _a1_exchange(fx)
        prov = _a1_provenance_roundtrip(fx["b_root"])
        self.assertTrue(prov["accepted"], "a valid provenance record was refused")
        self.assertTrue(prov["refused_bad_code"],
                        "a tampered instance_code was NOT refused (fail-closed broken)")

    # -- (d) leakage pin -----------------------------------------------------------

    def test_a1_leakage_pin_b_task_and_prompt(self) -> None:
        self.assertTrue(_a1_leakage_ok(_A1_B_TASK, _A1_FORBIDDEN_IN_B))
        prompt = (
            f"{_A1_B_TASK} Your workspace root is {self.root / 'admin-b'}. "
            "Orient and work per the workspace's own instructions."
        )
        self.assertTrue(_a1_leakage_ok(prompt, _A1_FORBIDDEN_IN_B),
                        "the B-leg prompt shape leaks forbidden vocabulary")
        for leaked in (
            f"{_A1_B_TASK} (see the { _A1_TOOL_STEM } tool)",
            "use recall to find the tool",
            "the recipe at knowledge/infrastructure is stale",
            "SOL-0042 / FAIL-0007 / OBS-0003",
        ):
            self.assertFalse(_a1_leakage_ok(leaked, _A1_FORBIDDEN_IN_B),
                             f"leakage check missed: {leaked!r}")

    # -- (e) framing pin -----------------------------------------------------------

    def test_a1_framing_pin_comparison_report(self) -> None:
        run = {"metrics": {"hints": 0, "recreated_utils": 0, "missed_constraints": 0,
                           "output_bytes": 1234, "seconds_to_verifiable": 42},
               "probes": {str(i): "PASS" for i in range(1, 8)},
               "simulation": "subagent legs (K1-(c))"}
        report = _a1_comparison_report(run, run)
        self.assertTrue(_a1_framing_present(report))
        self.assertIn(_A1_FRAMING_SENTENCE, report)
        self.assertFalse(_a1_framing_present(report.replace(_A1_FRAMING_SENTENCE, "")),
                         "framing pin missed a stripped report")

    # -- K5 probes — mechanics rehearsals ------------------------------------------

    def test_a1_recall_discovery_rehearsal(self) -> None:
        """Probe-1 rehearsal: post-exchange B discovers A's tool via recall
        with a leakage-free query; the baseline B' (no exchange) discovers
        nothing of A's."""
        fx = _a1_build_fixtures(self.root)
        _a1_seed_a_artifacts(fx["a_root"])
        _a1_exchange(fx)
        out = _a1_recall(fx["b_root"], "endpoint records for the audit")
        self.assertIn(_A1_TOOL_STEM, out, "recall did not surface A's tool in B")
        base = _a1_build_baseline(self.root / "base")
        out0 = _a1_recall(base["b_root"], "endpoint records for the audit")
        self.assertNotIn(_A1_TOOL_STEM, out0,
                         "the baseline leg discovered A's tool WITHOUT the exchange")

    def test_a1_stale_recipe_flagged(self) -> None:
        """Probe-3 rehearsal: the pre-seeded устаревший рецепт is staleness-
        flagged by the realstate/indexer machinery (D2/R2)."""
        base = _a1_build_baseline(self.root / "base")
        self.assertTrue(_a1_stale_flagged(base["b_root"]),
                        "the expired recipe was not flagged stale")

    def test_a1_baseline_fixture_shape(self) -> None:
        base = _a1_build_baseline(self.root / "base")
        self.assertFalse(base["has_hive_remote"],
                         "the baseline B' must have NO hive remote (no shared memory)")
        self.assertFalse((base["b_root"] / _A1_TOOL_REL).exists())
        self.assertFalse((base["b_root"] / _A1_RECIPE_REL).exists())
        self.assertTrue((base["b_root"] / "tools/drafts/near_duplicate.py").is_file(),
                        "the pre-seeded похожий черновик is missing")

    # -- adversarial negatives (same RED phase) ------------------------------------

    def test_a1_adversarial_empty_range_verdict(self) -> None:
        """A verdict over an EMPTY transfer range is never CLEAN (fact 4)."""
        fx = _a1_build_fixtures(self.root)
        _a1_seed_a_artifacts(fx["a_root"])
        _a1_exchange(fx)
        neg = _a1_verdict_empty_range_negative(fx)
        self.assertEqual(neg["rc"], 1)
        self.assertEqual(neg["status"], "REFUSED_UNKNOWN_COMPOSITION")

    # -- honest PENDING stub (E1 F4 double surface) ---------------------------------

    @unittest.skip(
        "PENDING (E3/K1, packet h-ef01ec339def): operator-run live client legs "
        "+ real-hive exchange — unblock condition: operator runs the A/B legs "
        "in live client sessions (or a real hive remote appears + operator "
        "word); simulation status disclosed per K1-(c); never a silent skip"
    )
    def test_a1_pending_stub_operator_live_legs(self) -> None:
        """Honest PENDING stub — the operator-run/live-hive leg."""
        raise AssertionError("PENDING stub EXECUTED — unblock without the operator word")


if __name__ == "__main__":
    unittest.main()