"""A45-W3 narrow auto-maintenance contract pins (packet h-3e5ed3fe0135, report §5).

RED-first: these tests are written BEFORE the W3 implementation. The exit
criterion (report §7 W3): «Два режима дают одинаковое целевое содержимое.
Отличается число согласований. Защищённые и неподдерживаемые действия
остаются закрытыми» — both modes yield IDENTICAL target content, differing
only in the number of confirmations; protected and unsupported actions stay
closed under automatic mode.

Contract surface:
- ONE DECISION SOURCE: authorize_write gains the maintenance-auto
  authorization (additive; legacy calls stay byte-identical) — allowed ONLY
  inside verified profile procedures, with the mode RE-CHECKED in the gate
  (a foreign CLI, input JSON, task description, or file content can NEVER
  declare an operation trusted).
- ONE PLAN: apply_change_plan gains --expect-hash — an integrity-check name
  WITHOUT any human-approval claim; the parameter alone grants NO rights;
  under selected manual the automatic branch is UNAVAILABLE (REFUSED_MODE).
- TWO-STAGE VALIDATION: mode check + authorization BEFORE plan parsing
  (early refusal kept); full-plan verification with ZERO disk changes;
  final decision under the book lock (existing @workspace_lock).
- ALL ACTUAL EFFECTS: expected_before completeness; every writes/deletes
  element classified; never trusting counts/op_kind alone; stale plans STOP.
- ARCHIVAL: auto-archival requires confirmed provenance (archived_from ↔
  archived_to pairing + content integrity) + saved result + reversible link;
  a bare deletion NEVER becomes allowed via an «archive» label; unconfirmable
  provenance -> the source stays.
- MIXED PACKAGES: a plan mixing auto-eligible and consent-required elements
  is NEVER auto-applied whole and NEVER trimmed (REFUSED_MIXED_PLAN; new
  composition -> new plan).
- EXPERIENCE: record_exp auto-allows ONLY the validated record ADDITION;
  migration/rotation stays flag-only.
- RESULT VERIFICATION: re-run on the same inputs must NOT duplicate copies;
  transaction failure -> automatic recovery as PART of the operation
  (existing rollback machinery, pinned on the auto path).
- LOGGING: write_authorization distinguishes flag / pre-sanctioned /
  maintenance-auto / env; the auto authorization carries the effective mode;
  a computed hash is NOT proof of user consent.

A42 registry self-sandboxing (H18 INFO-1): wired FROM BIRTH (this module
calls init_workspace; the pin module auto-catches unwired registrants).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT = Path(__file__).resolve().parents[1]

# A42 registry self-sandboxing (H18 INFO-1): per-process temp trust registry.
import sys as _sys
from pathlib import Path as _Path

_A42_ROOT = _Path(__file__).resolve().parents[1]
if str(_A42_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_A42_ROOT))
from tests._registry_sandbox import install as _reg_install, restore as _reg_restore

if str(PRODUCT) not in sys.path:
    sys.path.insert(0, str(PRODUCT))

_PREV_ATTIC_ALLOW_WRITE: str | None = None


def setUpModule() -> None:
    _reg_install()  # A42: FIRST line of the body (merge rule — never a second def)
    global _PREV_ATTIC_ALLOW_WRITE
    _PREV_ATTIC_ALLOW_WRITE = os.environ.get("ATTIC_ALLOW_WRITE")
    # Hermetic UNAUTHORIZED module: sanctioned mutations ride the per-call
    # confirm flag or the automatic-mode branch under test — never the env.
    os.environ["ATTIC_ALLOW_WRITE"] = ""
    os.environ.pop("ATTIC_ALLOW_RED_ZONE", None)


def tearDownModule() -> None:
    if _PREV_ATTIC_ALLOW_WRITE is None:
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
    else:
        os.environ["ATTIC_ALLOW_WRITE"] = _PREV_ATTIC_ALLOW_WRITE
    _reg_restore()  # A42: LAST line of the body (merge rule)


NOTE_CONTENT = "# Auto note\n\nShared target content for the both-modes pin.\n"


def _init_book(mode: str | None = None) -> Path:
    from scripts.init_attic import init_workspace

    tmp = tempfile.mkdtemp(prefix="w3-auto-")
    root = Path(tmp) / "attic"
    res = init_workspace(root, harness="codex", maintenance_mode=mode)
    if res.get("status") != "OK":
        raise AssertionError(f"init_workspace failed: {res}")
    return root


def _real_plan(root: Path, dest: str = "knowledge/auto-note.md", content: str = NOTE_CONTENT) -> dict:
    from scripts.apply_changes import plan_changes

    planned = plan_changes(root, [{"kind": "knowledge_create", "dest": dest, "content": content}])
    if planned.get("status") != "PLANNED":
        raise AssertionError(f"plan_changes failed: {planned}")
    return planned


def _hand_plan(
    root: Path,
    *,
    writes: list[dict],
    deletes: list[dict] | None = None,
    expected_before: dict | None = None,
    extra: dict | None = None,
) -> dict:
    """Hand-built plan payload (full control over op_kind/provenance for the
    adversarial classification pins; apply_change_plan re-validates everything
    regardless of provenance)."""
    from scripts._common import SCHEMA_VERSION
    from scripts.apply_changes import _plan_hash, utc_now_iso

    payload: dict = {
        "schema_version": SCHEMA_VERSION,
        "plan_type": "apply_changes",
        "generated_at": utc_now_iso(),
        "root": Path(root).resolve().as_posix(),
        "counts": {},
        "overwrites_existing": False,
        "expected_before": expected_before if expected_before is not None else {},
        "writes": writes,
        "deletes": deletes or [],
        "recall_hints": [],
        "advisories": [],
    }
    if extra:
        payload.update(extra)
    payload["plan_hash"] = _plan_hash(payload)
    return payload


def _sha_text(text: str) -> str:
    from scripts.apply_changes import _sha256_text

    return _sha256_text(text)


def _apply_manual(root: Path, plan: dict) -> dict:
    from scripts.apply_changes import apply_change_plan

    return apply_change_plan(root, plan, confirm_hash=plan["plan_hash"], confirm=True)


def _apply_auto(root: Path, plan: dict) -> dict:
    from scripts.apply_changes import apply_change_plan

    return apply_change_plan(root, plan, confirm_hash="", expect_hash=plan["plan_hash"])


def _write_entry(rel: str, op_kind: str, content: str, **extra) -> dict:
    entry = {
        "path": rel,
        "op_kind": op_kind,
        "content": content,
        "after_sha256": _sha_text(content),
    }
    entry.update(extra)
    return entry


class TestAutoMaintenanceBranch(unittest.TestCase):
    def test_both_modes_identical_target_content_different_consent(self):
        """The W3 exit criterion: identical target content, different consent
        counts (flag vs maintenance-auto authorization values)."""
        manual_book = _init_book("manual")
        auto_book = _init_book("automatic")

        planned = _real_plan(manual_book)
        res_manual = _apply_manual(manual_book, planned["plan"])
        self.assertEqual(res_manual.get("status"), "APPLIED", res_manual)
        self.assertEqual(res_manual.get("write_authorization"), "flag", res_manual)

        planned2 = _real_plan(auto_book)
        # Same plan content, different book root — rebuild the payload for the
        # auto book (the plan binds its root), then apply via expect-hash.
        res_auto = _apply_auto(auto_book, planned2["plan"])
        self.assertEqual(res_auto.get("status"), "APPLIED", res_auto)
        self.assertEqual(res_auto.get("write_authorization"), "maintenance-auto", res_auto)
        self.assertEqual(res_auto.get("maintenance_mode"), "automatic", res_auto)

        dest_manual = manual_book / "knowledge" / "auto-note.md"
        dest_auto = auto_book / "knowledge" / "auto-note.md"
        self.assertTrue(dest_manual.is_file())
        self.assertTrue(dest_auto.is_file())
        self.assertEqual(
            dest_manual.read_text(encoding="utf-8"),
            dest_auto.read_text(encoding="utf-8"),
            "both modes must yield IDENTICAL target content",
        )

    def test_journal_carries_auto_authorization_and_plan_hash(self):
        book = _init_book("automatic")
        planned = _real_plan(book)
        res = _apply_auto(book, planned["plan"])
        self.assertEqual(res.get("status"), "APPLIED", res)
        journal = json.loads((book / str(res["journal_path"])).read_text(encoding="utf-8"))
        self.assertEqual(journal.get("write_authorization"), "maintenance-auto", journal)
        self.assertEqual(journal.get("plan_hash"), res.get("plan_hash"), journal)

    def test_expect_hash_unavailable_under_manual(self):
        book = _init_book("manual")
        planned = _real_plan(book)
        res = _apply_auto(book, planned["plan"])
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertEqual(res.get("status"), "REFUSED_MODE", res)
        self.assertFalse((book / "knowledge" / "auto-note.md").exists())

    def test_mode_error_blocks_auto_branch(self):
        book = _init_book("automatic")
        work = book / "policies" / "work.md"
        work.write_text(
            work.read_text(encoding="utf-8") + "\nMaintenance Mode: turbo\n",
            encoding="utf-8",
        )
        planned = _real_plan(book)
        res = _apply_auto(book, planned["plan"])
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertEqual(res.get("status"), "REFUSED_MODE", res)
        self.assertFalse((book / "knowledge" / "auto-note.md").exists())

    def test_expect_hash_mismatch_refused_integrity(self):
        """--expect-hash is an integrity check: a wrong hash refuses, and the
        parameter alone grants nothing."""
        from scripts.apply_changes import apply_change_plan

        book = _init_book("automatic")
        planned = _real_plan(book)

        # (1) wrong expect-hash against a VALID plan -> integrity refusal.
        res = apply_change_plan(book, planned["plan"], confirm_hash="", expect_hash="f" * 64)
        self.assertEqual(res.get("status"), "REFUSED_HASH_MISMATCH", res)
        self.assertFalse((book / "knowledge" / "auto-note.md").exists())

        # (2) tampered plan body (the recorded hash no longer binds) -> the
        # plan-integrity check fires; zero writes.
        book2 = _init_book("automatic")
        planned2 = _real_plan(book2)
        tampered = dict(planned2["plan"])
        tampered["writes"] = [
            _write_entry("knowledge/tampered.md", "knowledge_create", "# tampered\n")
        ]
        tampered["expected_before"] = {"knowledge/tampered.md": None}
        res2 = apply_change_plan(
            book2, tampered, confirm_hash="", expect_hash=planned2["plan_hash"]
        )
        self.assertNotEqual(res2.get("status"), "APPLIED", res2)
        self.assertEqual(res2.get("status"), "REFUSED_PLAN_HASH", res2)
        self.assertFalse((book2 / "knowledge" / "tampered.md").exists())

    def test_mixed_plan_never_auto_applied_whole(self):
        """A plan mixing auto-eligible and consent-required elements (bundle
        promotion) is NEVER auto-applied whole — and never trimmed."""
        book = _init_book("automatic")
        plan = _hand_plan(
            book,
            writes=[
                _write_entry("knowledge/ok-note.md", "knowledge_create", "# ok\n"),
                _write_entry(
                    "tools/scripts/promoted.py",
                    "tool_bundle_promote",
                    "print('promoted')\n",
                    bundle="tools/drafts/kit",
                ),
            ],
            expected_before={
                "knowledge/ok-note.md": None,
                "tools/scripts/promoted.py": None,
            },
        )
        res = _apply_auto(book, plan)
        self.assertEqual(res.get("status"), "REFUSED_MIXED_PLAN", res)
        self.assertFalse((book / "knowledge" / "ok-note.md").exists(), "zero disk changes")
        self.assertFalse((book / "tools" / "scripts" / "promoted.py").exists())

    def test_bare_deletion_never_auto_eligible(self):
        """A separate deletion never becomes allowed via plan mechanics —
        «Отдельное удаление не становится разрешённым»."""
        book = _init_book("automatic")
        source = book / "knowledge" / "old-note.md"
        source.write_text("# old\n", encoding="utf-8")
        plan = _hand_plan(
            book,
            writes=[],
            deletes=[{
                "path": "knowledge/old-note.md",
                "op_kind": "manual_delete",
                "before_sha256": _sha_text("# old\n"),
            }],
            expected_before={"knowledge/old-note.md": _sha_text("# old\n")},
        )
        res = _apply_auto(book, plan)
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertTrue(source.is_file(), "the deletion never happens under automatic")

    def test_archive_without_provenance_refused_source_stays(self):
        book = _init_book("automatic")
        source = book / "knowledge" / "old-source.md"
        source.write_text("# source\n", encoding="utf-8")
        plan = _hand_plan(
            book,
            writes=[
                # archive_item WITHOUT archived_from -> provenance unconfirmable
                _write_entry("archive/inbox/20261229-old-source.md", "archive_item", "# source\n"),
            ],
            deletes=[{
                "path": "knowledge/old-source.md",
                "op_kind": "archive_item",
                "before_sha256": _sha_text("# source\n"),
                "archived_to": "archive/inbox/20261229-old-source.md",
            }],
            expected_before={
                "knowledge/old-source.md": _sha_text("# source\n"),
                "archive/inbox/20261229-old-source.md": None,
            },
        )
        res = _apply_auto(book, plan)
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertTrue(source.is_file(), "unconfirmable provenance -> the source STAYS")
        self.assertFalse((book / "archive" / "inbox" / "20261229-old-source.md").exists())

    def test_archive_with_provenance_auto_applies(self):
        """The reversible archival leg: confirmed provenance + content
        integrity + saved result (journal) + snapshot link."""
        book = _init_book("automatic")
        source = book / "knowledge" / "old-source.md"
        source.write_text("# source\n", encoding="utf-8")
        arch_rel = "archive/inbox/20261229-old-source.md"
        plan = _hand_plan(
            book,
            writes=[
                _write_entry(
                    arch_rel, "archive_item", "# source\n",
                    archived_from="knowledge/old-source.md",
                ),
            ],
            deletes=[{
                "path": "knowledge/old-source.md",
                "op_kind": "archive_item",
                "before_sha256": _sha_text("# source\n"),
                "archived_to": arch_rel,
            }],
            expected_before={
                "knowledge/old-source.md": _sha_text("# source\n"),
                arch_rel: None,
            },
        )
        res = _apply_auto(book, plan)
        self.assertEqual(res.get("status"), "APPLIED", res)
        self.assertFalse(source.exists(), "the archived source leaves the working set")
        self.assertTrue((book / arch_rel).is_file())
        journal = json.loads((book / str(res["journal_path"])).read_text(encoding="utf-8"))
        self.assertTrue(
            any(e.get("op_kind") == "archive_item" for e in journal.get("entries", [])),
            "the reversible archival link is journaled",
        )

    def test_archive_content_integrity_mismatch_refused(self):
        """Archived copy must equal the source (content integrity) — a
        tampered archive payload refuses and the source stays."""
        book = _init_book("automatic")
        source = book / "knowledge" / "old-source.md"
        source.write_text("# source\n", encoding="utf-8")
        arch_rel = "archive/inbox/20261229-old-source.md"
        plan = _hand_plan(
            book,
            writes=[
                _write_entry(
                    arch_rel, "archive_item", "# TAMPERED archive content\n",
                    archived_from="knowledge/old-source.md",
                ),
            ],
            deletes=[{
                "path": "knowledge/old-source.md",
                "op_kind": "archive_item",
                "before_sha256": _sha_text("# source\n"),
                "archived_to": arch_rel,
            }],
            expected_before={
                "knowledge/old-source.md": _sha_text("# source\n"),
                arch_rel: None,
            },
        )
        res = _apply_auto(book, plan)
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertEqual(source.read_text(encoding="utf-8"), "# source\n")

    def test_protected_target_closed_under_auto(self):
        """Protected targets stay closed: the auto branch never weakens the
        boundaries layer."""
        book = _init_book("automatic")
        plan = _hand_plan(
            book,
            writes=[
                _write_entry(".attic/scripts/x.py", "knowledge_create", "# nope\n"),
            ],
            expected_before={".attic/scripts/x.py": None},
        )
        res = _apply_auto(book, plan)
        self.assertEqual(res.get("status"), "REFUSED_BOUNDARY", res)
        self.assertFalse((book / ".attic" / "scripts" / "x.py").exists())

    def test_expected_before_completeness_required(self):
        """Every writes/deletes element must carry an expected_before entry —
        completeness is verified, never assumed from counts."""
        book = _init_book("automatic")
        plan = _hand_plan(
            book,
            writes=[_write_entry("knowledge/no-entry.md", "knowledge_create", "# x\n")],
            expected_before={},  # completeness violation
        )
        res = _apply_auto(book, plan)
        self.assertEqual(res.get("status"), "REFUSED_PLAN_INCOMPLETE", res)
        self.assertFalse((book / "knowledge" / "no-entry.md").exists())

    def test_stale_plan_stops_auto(self):
        book = _init_book("automatic")
        planned = _real_plan(book)
        dest = book / "knowledge" / "auto-note.md"
        dest.write_text("# changed since preview\n", encoding="utf-8")
        res = _apply_auto(book, planned["plan"])
        self.assertEqual(res.get("status"), "REFUSED_STALE_PLAN", res)
        self.assertEqual(dest.read_text(encoding="utf-8"), "# changed since preview\n")

    def test_rerun_no_duplicate_copies(self):
        book = _init_book("automatic")
        planned = _real_plan(book)
        res1 = _apply_auto(book, planned["plan"])
        self.assertEqual(res1.get("status"), "APPLIED", res1)
        res2 = _apply_auto(book, planned["plan"])
        self.assertNotEqual(res2.get("status"), "APPLIED", res2)
        self.assertEqual(res2.get("status"), "REFUSED_STALE_PLAN", res2)
        pages = list((book / "knowledge").glob("auto-note*.md"))
        self.assertEqual(len(pages), 1, "re-run must NOT duplicate copies")

    def test_recovery_on_failure_is_part_of_the_operation(self):
        """Transaction failure -> automatic recovery of written files as PART
        of the operation (rollback machinery pinned on the auto path)."""
        import scripts.apply_changes as ac

        book = _init_book("automatic")
        plan = _hand_plan(
            book,
            writes=[
                _write_entry("knowledge/page-1.md", "knowledge_create", "# one\n"),
                _write_entry("knowledge/page-2.md", "knowledge_create", "# two\n"),
            ],
            expected_before={"knowledge/page-1.md": None, "knowledge/page-2.md": None},
        )
        orig = ac.atomic_write_text

        def flaky(dest, content, *a, **k):
            if "page-2" in str(dest):
                raise OSError("injected failure for the recovery pin")
            return orig(dest, content, *a, **k)

        with mock.patch.object(ac, "atomic_write_text", flaky):
            res = _apply_auto(book, plan)
        self.assertEqual(res.get("status"), "ROLLED_BACK", res)
        self.assertFalse((book / "knowledge" / "page-1.md").exists(), "partial write recovered")
        self.assertFalse((book / "knowledge" / "page-2.md").exists())
        self.assertTrue((book / str(res["journal_path"])).is_file(), "recovery state is recorded")


class TestAutoRecordExp(unittest.TestCase):
    def test_record_exp_auto_addition_under_automatic(self):
        from scripts.record_exp import record_entry

        book = _init_book("automatic")
        res = record_entry(
            book,
            kind="observation",
            category="reliability",
            target="w3-pin",
            summary="automatic-mode addition pin",
            outcome="validated addition allowed under automatic mode",
        )
        self.assertEqual(res.get("status"), "OK", res)
        self.assertEqual(res.get("write_authorization"), "maintenance-auto", res)
        table = (book / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertIn("automatic-mode addition pin", table)

    def test_record_exp_manual_unchanged(self):
        from scripts.record_exp import record_entry

        book = _init_book("manual")
        res = record_entry(
            book,
            kind="observation",
            category="reliability",
            target="w3-pin",
            summary="manual-mode refusal pin",
            outcome="legacy refusal contract preserved",
        )
        self.assertEqual(res.get("status"), "REFUSED_WRITE_POLICY", res)
        self.assertIn("--confirm-write", str(res.get("reason", "")), res)
        res2 = record_entry(
            book,
            kind="observation",
            category="reliability",
            target="w3-pin",
            summary="manual-mode flag pin",
            outcome="per-call authorization still works",
            confirm=True,
        )
        self.assertEqual(res2.get("status"), "OK", res2)
        self.assertEqual(res2.get("write_authorization"), "flag", res2)

    def test_record_exp_migration_stays_flag_only_under_automatic(self):
        from scripts.record_exp import migrate_ids

        book = _init_book("automatic")
        dry = migrate_ids(book, dry_run=True)
        self.assertNotIn(str(dry.get("status", "")), ("REFUSED_WRITE_POLICY",), dry)
        mut = migrate_ids(book, dry_run=False)
        self.assertEqual(mut.get("status"), "REFUSED_WRITE_POLICY", mut)

    def test_record_exp_cli_addition_parity_under_automatic_book(self):
        """CLI-surface parity (A45-W5 runner discovery): the record CLI's
        gate-before-lock pre-check must route the SAME narrow auto-authorization
        as the library gate. Under an AUTOMATIC book the CLI addition records
        WITHOUT --confirm-write (logged honestly as maintenance-auto); under a
        MANUAL book the legacy refusal stands (one applicable next step named).
        Migration stays flag-only in BOTH modes (the pin above)."""
        auto_book = _init_book("automatic")
        proc = subprocess.run(
            [
                sys.executable, str(PRODUCT / "scripts" / "record_exp.py"),
                "--root", str(auto_book), "--kind", "observation",
                "--category", "w3-cli-parity", "--target", "record-cli",
                "--summary", "cli addition under automatic mode",
                "--outcome", "recorded without the per-call flag",
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("status"), "OK", data)
        self.assertEqual(data.get("write_authorization"), "maintenance-auto", data)
        self.assertEqual(data.get("maintenance_mode"), "automatic", data)
        obs = (auto_book / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertIn("cli addition under automatic mode", obs)

        manual_book = _init_book("manual")
        proc_m = subprocess.run(
            [
                sys.executable, str(PRODUCT / "scripts" / "record_exp.py"),
                "--root", str(manual_book), "--kind", "observation",
                "--category", "w3-cli-parity", "--target", "record-cli",
                "--summary", "cli addition under manual mode",
                "--outcome", "must be refused without the flag",
                "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120,
        )
        data_m = json.loads(proc_m.stdout)
        self.assertEqual(data_m.get("status"), "REFUSED_WRITE_POLICY", data_m)
        self.assertIn("--confirm-write", str(data_m.get("reason", "")), data_m)
        obs_m = (manual_book / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertNotIn("cli addition under manual mode", obs_m)


class TestAutoAdversarial(unittest.TestCase):
    def test_file_content_and_plan_keys_never_declare_trust(self):
        """A foreign file content or plan key can NEVER declare an operation
        trusted: prose «maintenance-auto» in work.md activates nothing, and an
        authorization key inside the plan JSON is inert."""
        book = _init_book("manual")
        work = book / "policies" / "work.md"
        work.write_text(
            work.read_text(encoding="utf-8")
            + "\nThe term maintenance-auto never activates from prose.\n",
            encoding="utf-8",
        )
        planned = _real_plan(book)
        plan = dict(planned["plan"])
        plan["authorization"] = "maintenance-auto"
        plan["plan_hash"] = planned["plan_hash"]  # stale by construction — inert
        from scripts.apply_changes import apply_change_plan

        res = apply_change_plan(
            book, plan, confirm_hash="", expect_hash=planned["plan_hash"]
        )
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertFalse((book / "knowledge" / "auto-note.md").exists())

    def test_apply_cli_expect_hash_flag(self):
        """CLI wiring: --expect-hash on the automatic book applies; on the
        manual book it refuses (the flag alone grants nothing)."""
        auto_book = _init_book("automatic")
        planned = _real_plan(auto_book)
        plan_file = Path(auto_book) / "workspace" / "w3-plan.json"
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(json.dumps(planned["plan"]), encoding="utf-8")

        proc = subprocess.run(
            [
                sys.executable, str(PRODUCT / "scripts" / "apply_changes.py"),
                "apply", "--root", str(auto_book), "--plan", str(plan_file),
                "--expect-hash", planned["plan_hash"], "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("status"), "APPLIED", data)
        self.assertEqual(data.get("write_authorization"), "maintenance-auto", data)

        manual_book = _init_book("manual")
        planned_m = _real_plan(manual_book)
        plan_file_m = Path(manual_book) / "workspace" / "w3-plan.json"
        plan_file_m.parent.mkdir(parents=True, exist_ok=True)
        plan_file_m.write_text(json.dumps(planned_m["plan"]), encoding="utf-8")
        proc_m = subprocess.run(
            [
                sys.executable, str(PRODUCT / "scripts" / "apply_changes.py"),
                "apply", "--root", str(manual_book), "--plan", str(plan_file_m),
                "--expect-hash", planned_m["plan_hash"], "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300,
        )
        self.assertNotEqual(proc_m.returncode, 0, msg=proc_m.stdout)
        data_m = json.loads(proc_m.stdout)
        self.assertEqual(data_m.get("status"), "REFUSED_MODE", data_m)


if __name__ == "__main__":
    unittest.main()