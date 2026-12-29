"""Task-ledger contract tests — v1.2 §C (s3, packet h-7e21fd1e899b + ruling h-b8da44be2c7b).

NEW module: the battery grows 11 -> 12 (the wave's only module growth, honest
per spec §7). Contract surfaces (spec §3.1-§3.9 + backlog item 3):

- two books (``tasks/agent.md`` mandatory-tracking, ``tasks/user.md``
  explicit-instruction-only) + ``tasks/archive/``;
- ``scripts/task_ledger.py`` CLI: add / list / update / close / compact with
  row + checkpoint validation on EVERY write, honest refusal naming the
  offending line (never silent repair), write-time corp-attic privacy gate
  via the EXISTING engine, ``@workspace_lock`` on mutators;
- the s2 Write-Policy seam wired for real: agent book pre-sanctioned and
  logged; user book FLAG-ONLY (env override deliberately insufficient — the
  s2 ``test_s3_seam_scopes`` pin must hold for the real CLI);
- compaction: newest N=20 closed rows stay live, overflow appends to
  ``tasks/archive/<YYYY-MM>.md`` (never destructive); open/in-flight never
  archive;
- init scaffolds the books + gitignore exclusions; the SANCTIONED boundaries
  mapping (ruling h-b8da44be2c7b) classifies ``tasks/**`` Yellow and keeps
  the boundary audit clean; recall/index ignore the books (working state).

Fixture discipline: the PRIVATE_PII fixture is SPLIT at its detection
adjacency so this test source never contains a contiguous matchable form
(product gate scans the tracked tree — same convention as s1/s2).
"""

import datetime
import hashlib
import io
import json
import os
import re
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


def setUpModule():
    """A42: install the per-process registry sandbox BEFORE any test runs."""
    _reg_install()


def tearDownModule():
    """A42: restore the env exactly and remove the sandbox temp dir."""
    _reg_restore()


if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BOOK_SEED = (
    "# Task Book (fixture)\n"
    "\n"
    "Fixture book for ledger tests.\n"
    "\n"
    "## Tasks\n"
)

_TS_SHAPE_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def _snapshot_tree(root: Path) -> dict[str, tuple[str, object]]:
    """Capture relative paths and CONTENT fingerprints to assert zero writes.

    Files are fingerprinted by (size, sha256); directories by bare path
    markers (creation/deletion visible, mtime ignored). The mandated
    ``@workspace_lock`` cycles ``.attic/runtime/attic.lock`` inside every
    mutator call — including refused ones — so an mtime-based fingerprint
    would flag that transient lock runtime as a "mutation". Content
    immutability is the contract under test.
    """
    if not root.exists():
        return {}
    snap: dict[str, tuple[str, object]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for d in dirnames:
            p = Path(dirpath) / d
            snap[p.relative_to(root).as_posix() + "/"] = ("dir",)
        for f in sorted(filenames):
            p = Path(dirpath) / f
            data = p.read_bytes()
            snap[p.relative_to(root).as_posix()] = (
                "file",
                len(data),
                hashlib.sha256(data).hexdigest()[:16],
            )
    return snap


def _book_line(status_char: str, title: str, actor: str = "tester") -> str:
    return f"- [{status_char}] [{actor} @ 2026-12-19 10:00] {title}"


FLIGHT_BLOCK = (
    _book_line(">", "flight-1")
    + "\n"
    "  - goal: ship the ledger\n"
    "  - decided: option A\n"
    "  - done: seeds wired\n"
    "  - open: compaction test\n"
    "  - next: run battery (dev-lead)\n"
)


class LedgerTestBase(unittest.TestCase):
    """Shared fixture plumbing."""

    def _attic(self, *, init: bool = True) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="ledger-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        if init:
            res = init_workspace(root, harness="codex")
            self.assertEqual(res["status"], "OK", res)
        else:
            root.mkdir(parents=True)
        return root

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        from scripts.task_ledger import main

        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(argv)
        except SystemExit as exc:  # argparse errors surface as exit codes
            rc = exc.code if isinstance(exc.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    @staticmethod
    def _json(out: str) -> dict:
        return json.loads(out)

    def _seed_book(self, root: Path, book: str, body: str) -> Path:
        path = root / "tasks" / f"{book}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(BOOK_SEED + "\n" + body, encoding="utf-8")
        return path

    @staticmethod
    def _archive_month() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")


class TestTaskLedgerRoundTrip(LedgerTestBase):
    """spec §3.4: add / list / update / close round-trip + checkpoint preservation."""

    def test_add_list_round_trip(self):
        root = self._attic()
        for title in ("wire the ledger", "pin the seam", "ship s3"):
            rc, out, err = self._run(
                ["add", "--root", str(root), "--title", title, "--json"]
            )
            self.assertEqual(rc, 0, out + err)
            payload = self._json(out)
            self.assertEqual(payload["status"], "OK")
        rc, out, err = self._run(["list", "--root", str(root), "--json"])
        self.assertEqual(rc, 0, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["book"], "agent")
        titles = [row["title"] for row in payload["rows"]]
        self.assertEqual(titles, ["wire the ledger", "pin the seam", "ship s3"])
        for row in payload["rows"]:
            self.assertEqual(row["status"], "open")
            self.assertTrue(_TS_SHAPE_RE.search(row["actor"] + " " + row.get("timestamp", "")),
                            f"actor+timestamp shape: {row}")
        self.assertEqual(payload["counts"]["open"], 3)

    def test_update_checkpoint_and_close_round_trip(self):
        root = self._attic()
        rc, out, _ = self._run(
            ["add", "--root", str(root), "--title", "checkpointed", "--json"]
        )
        self.assertEqual(rc, 0, out)
        rc, out, err = self._run(
            [
                "update", "--root", str(root), "--title", "checkpointed",
                "--status", "in-flight",
                "--goal", "g1", "--decided", "d1", "--done", "x1",
                "--open", "o1", "--next", "n1 (dev-lead)",
                "--json",
            ]
        )
        self.assertEqual(rc, 0, out + err)
        rc, out, _ = self._run(["list", "--root", str(root), "--json"])
        rows = self._json(out)["rows"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "in-flight")
        self.assertEqual(
            row["checkpoint"],
            {"goal": "g1", "decided": "d1", "done": "x1", "open": "o1", "next": "n1 (dev-lead)"},
        )
        rc, out, err = self._run(
            ["close", "--root", str(root), "--title", "checkpointed",
             "--resolution", "landed", "--json"]
        )
        self.assertEqual(rc, 0, out + err)
        rc, out, _ = self._run(["list", "--root", str(root), "--json"])
        rows = self._json(out)["rows"]
        self.assertEqual(rows[0]["status"], "done")
        # The checkpoint block is preserved (history) and the row header is
        # immutable (actor/timestamp of creation).
        self.assertEqual(
            rows[0]["checkpoint"],
            {"goal": "g1", "decided": "d1", "done": "x1", "open": "o1", "next": "n1 (dev-lead)"},
        )

    def test_list_filters_by_status(self):
        root = self._attic()
        self._run(["add", "--root", str(root), "--title", "keep-open", "--json"])
        self._run(["add", "--root", str(root), "--title", "to-close", "--json"])
        self._run(["add", "--root", str(root), "--title", "to-flight", "--json"])
        self._run(
            ["update", "--root", str(root), "--title", "to-flight",
             "--status", "in-flight", "--json"]
        )
        self._run(["close", "--root", str(root), "--title", "to-close", "--json"])
        for status, expect in (
            ("open", ["keep-open"]),
            ("in-flight", ["to-flight"]),
            ("done", ["to-close"]),
        ):
            with self.subTest(status=status):
                rc, out, err = self._run(
                    ["list", "--root", str(root), "--status", status, "--json"]
                )
                self.assertEqual(rc, 0, out + err)
                payload = self._json(out)
                self.assertEqual([r["title"] for r in payload["rows"]], expect)


class TestTaskLedgerValidation(LedgerTestBase):
    """spec §3.4: validating writes — malformed refusal (never silent repair),
    fence-awareness, checkpoint vocabulary, title targeting."""

    def test_malformed_row_refused_never_silently_repaired(self):
        root = self._attic()
        broken = _book_line("~", "broken-status")
        path = self._seed_book(root, "agent", broken + "\n")
        before = _snapshot_tree(root)
        rc, out, err = self._run(
            ["add", "--root", str(root), "--title", "new-row", "--json"]
        )
        self.assertEqual(rc, 1, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "MALFORMED_BOOK")
        # Honest refusal NAMES the offending line; the book is never repaired.
        self.assertIn("line", payload["reason"].lower())
        line_no = path.read_text(encoding="utf-8").splitlines().index(broken) + 1
        self.assertIn(str(line_no), payload["reason"])
        self.assertEqual(before, _snapshot_tree(root), "malformed book: zero mutations")

    def test_injected_fence_rows_ignored(self):
        root = self._attic()
        body = (
            _book_line(" ", "real-row")
            + "\n\n```text\n"
            + _book_line("~", "fenced-broken")
            + "\n"
            + _book_line("x", "fenced-closed")
            + "\n```\n"
        )
        path = self._seed_book(root, "agent", body)
        rc, out, err = self._run(
            ["add", "--root", str(root), "--title", "after-fence", "--json"]
        )
        self.assertEqual(rc, 0, out + err)
        text = path.read_text(encoding="utf-8")
        self.assertIn("fenced-broken", text)  # fence content untouched
        self.assertIn("real-row", text)
        self.assertIn("after-fence", text)
        rc2, out2, _ = self._run(["list", "--root", str(root), "--json"])
        titles = [r["title"] for r in self._json(out2)["rows"]]
        self.assertEqual(titles, ["real-row", "after-fence"])

    def test_unknown_checkpoint_key_refused(self):
        root = self._attic()
        body = _book_line(" ", "row-one") + "\n  - bogus-key: value\n"
        self._seed_book(root, "agent", body)
        rc, out, err = self._run(
            ["add", "--root", str(root), "--title", "x", "--json"]
        )
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(self._json(out)["status"], "MALFORMED_BOOK")

    def test_update_unknown_and_ambiguous_titles_are_usage_errors(self):
        root = self._attic()
        rc, out, err = self._run(
            ["update", "--root", str(root), "--title", "nope", "--status", "done", "--json"]
        )
        self.assertEqual(rc, 2, out + err)
        self._run(["add", "--root", str(root), "--title", "dup", "--json"])
        self._run(["add", "--root", str(root), "--title", "dup", "--json"])
        rc2, out2, err2 = self._run(
            ["update", "--root", str(root), "--title", "dup", "--json"]
        )
        self.assertEqual(rc2, 2, out2 + err2)  # ambiguous: 0 is a usage error
        rc3, out3, _ = self._run(
            ["close", "--root", str(root), "--title", "dup", "--json"]
        )
        self.assertEqual(rc3, 2, out3)


class TestTaskLedgerSeamWiring(LedgerTestBase):
    """s2 seam wired for real (deliverable 5): agent book pre-sanctioned +
    logged; user book FLAG-ONLY (env insufficient); log presence on
    sanctioned writes. The s2 test_s3_seam_scopes pin holds for the CLI."""

    def test_agent_book_pre_sanctioned_and_logged(self):
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                ["add", "--root", str(root), "--title", "mandatory-tracking", "--json"]
            )
        self.assertEqual(rc, 0, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["write_policy"], "deny")
        self.assertTrue(payload["write_override"])
        self.assertEqual(payload["write_authorization"], "pre-sanctioned")

    def test_user_book_refused_without_flag(self):
        root = self._attic()
        user_path = root / "tasks" / "user.md"
        before = user_path.read_bytes() if user_path.is_file() else None
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                ["add", "--root", str(root), "--book", "user", "--title", "sneak", "--json"]
            )
        self.assertEqual(rc, 1, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "REFUSED_WRITE_POLICY")
        self.assertIn("--user-book", payload["reason"])
        after = user_path.read_bytes() if user_path.is_file() else None
        self.assertEqual(before, after, "refusal must perform zero mutations")

    def test_user_book_env_override_insufficient_for_real_cli(self):
        # The s2 pin (test_s3_seam_scopes): env NEVER authorizes user-book
        # writes — now verified through the real CLI.
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            rc, out, err = self._run(
                ["add", "--root", str(root), "--book", "user", "--title", "env-attempt", "--json"]
            )
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(self._json(out)["status"], "REFUSED_WRITE_POLICY")

    def test_user_book_sanctioned_with_flag_and_logged(self):
        root = self._attic()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                [
                    "add", "--root", str(root), "--book", "user", "--user-book",
                    "--title", "explicit-instruction", "--json",
                ]
            )
        self.assertEqual(rc, 0, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["write_policy"], "deny")
        self.assertTrue(payload["write_override"])
        self.assertEqual(payload["write_authorization"], "flag")
        rc2, out2, _ = self._run(["list", "--root", str(root), "--book", "user", "--json"])
        titles = [r["title"] for r in self._json(out2)["rows"]]
        self.assertIn("explicit-instruction", titles)

    def test_user_book_flag_implies_user_book_and_conflicts_explicitly(self):
        root = self._attic()
        # Bare --user-book implies the user book (single-flag convenience).
        rc, out, err = self._run(
            ["add", "--root", str(root), "--user-book", "--title", "implied", "--json"]
        )
        self.assertEqual(rc, 0, out + err)
        rc2, out2, _ = self._run(["list", "--root", str(root), "--book", "user", "--json"])
        self.assertIn("implied", [r["title"] for r in self._json(out2)["rows"]])
        # Explicit conflict fails closed as a usage error.
        rc3, out3, err3 = self._run(
            ["add", "--root", str(root), "--book", "agent", "--user-book", "--title", "x", "--json"]
        )
        self.assertEqual(rc3, 2, out3 + err3)


class TestTaskLedgerCompaction(LedgerTestBase):
    """spec §3.5 (annotation 3 analog): newest-20-closed stay live, overflow
    appends to tasks/archive/<YYYY-MM>.md, open/in-flight NEVER archive."""

    def _seed_25_closed(self, root: Path) -> None:
        lines = [_book_line("x", f"closed-{i:02d}") for i in range(25)]
        lines += [_book_line(" ", "open-a"), _book_line(" ", "open-b")]
        lines += [FLIGHT_BLOCK.rstrip("\n")]
        self._seed_book(root, "agent", "\n".join(lines) + "\n")

    def test_compaction_boundaries(self):
        root = self._attic()
        self._seed_25_closed(root)
        rc, out, err = self._run(["compact", "--root", str(root), "--json"])
        self.assertEqual(rc, 0, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["kept_closed"], 20)
        self.assertEqual(payload["archived"], 5)
        archive_rel = payload["archive_path"]
        self.assertTrue(archive_rel.startswith("tasks/archive/"))
        self.assertTrue(archive_rel.endswith(".md"))
        archive = root / archive_rel
        self.assertTrue(archive.is_file(), f"archive missing: {archive}")
        archive_text = archive.read_text(encoding="utf-8")
        # Oldest-5 overflow archived; newest-20 stayed live; open/in-flight never.
        for i in range(5):
            self.assertIn(f"closed-{i:02d}", archive_text)
        for i in range(5, 25):
            self.assertNotIn(f"closed-{i:02d}", archive_text)
        self.assertNotIn("open-a", archive_text)
        self.assertNotIn("flight-1", archive_text)
        # Archive chunk is timestamped.
        self.assertIn("20", archive_text)
        rc2, out2, _ = self._run(["list", "--root", str(root), "--json"])
        titles = [r["title"] for r in self._json(out2)["rows"]]
        self.assertEqual(len(titles), 23)  # 20 closed + 2 open + 1 in-flight
        self.assertNotIn("closed-00", titles)
        self.assertIn("closed-24", titles)
        self.assertIn("open-a", titles)
        self.assertIn("flight-1", titles)

    def test_compaction_append_only_and_never_destructive(self):
        root = self._attic()
        self._seed_25_closed(root)
        rc, out, _ = self._run(["compact", "--root", str(root), "--json"])
        self.assertEqual(rc, 0, out)
        payload = self._json(out)
        archive = root / payload["archive_path"]
        first_text = archive.read_text(encoding="utf-8")
        # Add 3 more closed rows -> next compact archives the next-oldest
        # overflow (the newest-20 closed rows stay live).
        for i in range(25, 28):
            self._run(["add", "--root", str(root), "--title", f"closed-{i:02d}", "--json"])
            self._run(["close", "--root", str(root), "--title", f"closed-{i:02d}", "--json"])
        rc2, out2, _ = self._run(["compact", "--root", str(root), "--json"])
        self.assertEqual(rc2, 0, out2)
        second = root / self._json(out2)["archive_path"]
        self.assertEqual(second, archive, "same month: append-only single file")
        second_text = second.read_text(encoding="utf-8")
        self.assertTrue(second_text.startswith(first_text.rstrip("\n")),
                        "append-only: prior chunk preserved verbatim")
        # Second overflow = closed-05..07 (23 done minus the newest-20 live);
        # closed-25..27 are among the newest closed rows and STAY LIVE.
        self.assertIn("closed-05", second_text)
        self.assertNotIn("closed-08", second_text)
        rc3, out3, _ = self._run(["list", "--root", str(root), "--json"])
        titles = [r["title"] for r in self._json(out3)["rows"]]
        self.assertEqual(len(titles), 23)  # live book still bounded at 20 closed + 3

    def test_compaction_user_book_requires_flag(self):
        root = self._attic()
        self._seed_25_closed(root)
        # Move the fixture book to user.md and refuse the uncompilant write.
        shutil.move(root / "tasks" / "agent.md", root / "tasks" / "user.md")
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(["compact", "--root", str(root), "--book", "user", "--json"])
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(self._json(out)["status"], "REFUSED_WRITE_POLICY")
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc2, out2, err2 = self._run(
                ["compact", "--root", str(root), "--book", "user", "--user-book", "--json"]
            )
        self.assertEqual(rc2, 0, out2 + err2)
        self.assertEqual(self._json(out2)["book"], "user")


class TestTaskLedgerPrivacy(LedgerTestBase):
    """spec §3.4: write-time corp-attic privacy gate via the EXISTING engine
    (no parallel scanner) — PRIVATE_PII refuses first here per §1.2."""

    def test_privacy_refusal_on_private_pii_row(self):
        root = self._attic()
        # Split-concatenated PRIVATE_PII fixture (scan-safety discipline).
        pii_title = "адрес: ул. " + "Центр" + "альная, д. " + "7, кв. " + "12"
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            rc, out, err = self._run(
                ["add", "--root", str(root), "--title", pii_title, "--json"]
            )
        self.assertEqual(rc, 1, out + err)
        payload = self._json(out)
        self.assertEqual(payload["status"], "PRIVACY_REFUSAL")
        self.assertEqual(before, _snapshot_tree(root), "privacy refusal: zero mutations")


class TestTaskLedgerConcurrency(LedgerTestBase):
    """spec §3.2: concurrent writers under attic_lock() — zero lost updates."""

    def test_concurrent_writers_zero_lost_updates(self):
        root = self._attic()
        script = REPO_ROOT / "scripts" / "task_ledger.py"
        self.assertTrue(script.is_file(), "scripts/task_ledger.py missing")
        writers = [
            subprocess.Popen(
                [
                    sys.executable, str(script), "add",
                    "--root", str(root), "--title", f"concurrent-{i}",
                    "--json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env={**os.environ, "ATTIC_ALLOW_WRITE": ""},
            )
            for i in range(6)
        ]
        for proc in writers:
            # communicate() drains the pipes before waiting (no buffer-fill
            # deadlock, no ResourceWarning) and closes them afterwards.
            _stdout, stderr = proc.communicate(timeout=120)
            self.assertEqual(proc.returncode, 0, stderr)
        rc, out, err = self._run(["list", "--root", str(root), "--json"])
        self.assertEqual(rc, 0, out + err)
        titles = sorted(r["title"] for r in self._json(out)["rows"])
        self.assertEqual(
            titles, [f"concurrent-{i}" for i in range(6)],
            "zero lost updates under attic_lock",
        )


class TestTaskLedgerScaffolding(LedgerTestBase):
    """spec §3.1 + ruling h-b8da44be2c7b: init scaffolds the books/archive +
    gitignore exclusions; the sanctioned boundaries mapping keeps the audit clean."""

    def test_init_scaffolds_tasks_books_archive_gitignore(self):
        root = self._attic()
        self.assertTrue((root / "tasks" / "agent.md").is_file(), "agent book seed missing")
        self.assertTrue((root / "tasks" / "user.md").is_file(), "user book seed missing")
        self.assertTrue((root / "tasks" / "archive").is_dir(), "archive dir missing")
        gitignore = (root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("tasks/", gitignore, "books+archive must never enter git")

    def test_reinit_preserves_existing_books(self):
        from scripts.init_attic import init_workspace

        root = self._attic()
        marker = _book_line(" ", "precious-row")
        self._seed_book(root, "agent", marker + "\n")
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        text = (root / "tasks" / "agent.md").read_text(encoding="utf-8")
        self.assertIn("precious-row", text)  # never overwrite existing books

    def test_boundaries_map_tasks_yellow_and_audit_clean(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        root = self._attic()
        # Fixture does not depend on the seeds: place a book manually.
        self._seed_book(root, "agent", _book_line(" ", "audit-row") + "\n")
        spec = parse_boundaries(root / "policies" / "boundaries.md")
        self.assertEqual(classify_path("tasks/agent.md", spec), "yellow")
        self.assertEqual(classify_path("tasks/archive/2026-12.md", spec), "yellow")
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


class TestTaskLedgerExclusion(LedgerTestBase):
    """spec §3.6: task books are NOT indexed into recall and NOT rendered
    into .attic/index.md (working state, not knowledge)."""

    def test_recall_and_index_ignore_task_books(self):
        from scripts.build_index import build_index
        from scripts.recall import main as recall_main

        root = self._attic()
        # Fixture variable is named `needle`, NOT `token`: the s1 TOKEN-
        # assignment CREDENTIAL pattern BLOCKs a `token = "..."` fixture in
        # the tracked-tree walk scan (the gate caught it — honest fix).
        needle = "zzqx-distinctive-ledger-token"
        self._seed_book(root, "agent", _book_line(" ", f"row {needle}") + "\n")
        # Query is a PREFIX of the needle: if books were ever indexed, the
        # full string would surface in the snippets. (Recall echoes its
        # --query verbatim, so the query itself must stay needle-free.)
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            rc = recall_main(
                ["--query", "zzqx", "--root", str(root), "--json"]
            )
        self.assertEqual(rc, 0)
        self.assertNotIn(needle, out_buf.getvalue(), "recall must not surface task books")
        build_index(root, write=True)
        index_text = (root / ".attic" / "index.md").read_text(encoding="utf-8")
        self.assertNotIn(needle, index_text, "index must not render task books")


class TestWritePolicyLibraryEnforcementA4(unittest.TestCase):
    """Assignment 4 s3 (library enforcement; h-a4a3426c8e96 / A1 h-5254293b255a).

    The task-ledger Write-Policy gate moves INTO the library mutators
    (add_entry/update_entry/close_entry/compact_book). A bare in-process call
    under an ACTIVE deny work.md is REFUSED fail-closed; the user book is
    FLAG-ONLY (env deliberately insufficient — the s2 seam pin holds for the
    library too, and the refusal names the dedicated --user-book flag); the
    agent book is pre-sanctioned and carries the write-log fragment. Rides this
    existing module — the battery stays 12.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        from scripts.init_attic import init_workspace

        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_add_entry_user_book_bare_refused_names_flag(self) -> None:
        from scripts.task_ledger import add_entry

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = add_entry(self.root, book="user", title="sneak")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertIn("--user-book", res["reason"])

    def test_add_entry_user_book_env_insufficient(self) -> None:
        # Adversarial: env NEVER authorizes the user book (flag-only scope).
        from scripts.task_ledger import add_entry

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            res = add_entry(self.root, book="user", title="env-attempt")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_add_entry_agent_book_pre_sanctioned_carries_fragment(self) -> None:
        from scripts.task_ledger import add_entry

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = add_entry(self.root, book="agent", title="mandatory-tracking")
        self.assertEqual(res["status"], "OK", res)
        self.assertEqual(res.get("write_authorization"), "pre-sanctioned")

    def test_update_close_compact_user_book_bare_refused(self) -> None:
        from scripts.task_ledger import close_entry, compact_book, update_entry

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            r1 = update_entry(self.root, book="user", title="x", checkpoint={})
            r2 = close_entry(self.root, book="user", title="x")
            r3 = compact_book(self.root, book="user")
        for res in (r1, r2, r3):
            self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)


if __name__ == "__main__":
    unittest.main()