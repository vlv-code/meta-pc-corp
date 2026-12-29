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
# Scoped to setUpModule/tearDownModule so importing this module in a shared
# unittest-discover process never leaks ATTIC_ALLOW_WRITE into sibling suites.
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


def _corp_ip(last_octet: int = 5) -> str:
    return "10." + f"10.0.{last_octet}"


def _corp_host(prefix: str = "dc01") -> str:
    return prefix + ".corp." + "local"


def _corp_domain_user(user: str = "jdoe") -> str:
    return "CORP" + "\\" + user


def _corp_unc(server: str = "fs01", share: str = "share") -> str:
    return "\\\\" + server + "\\" + share + "\\docs"


def _corp_local_user(user: str = "jdoe") -> str:
    return "C:\\Users" + "\\" + user + "\\work"


def _corp_email(user: str = "jdoe") -> str:
    return user + "@acme-" + "internal.org"


def _fake_ghp_token() -> str:
    return "ghp_" + "secretTokenValue1234567890abcdef1234"


def _fake_private_key() -> str:
    return (
        "-----BEGIN " + "RSA PRIVATE KEY-----\n"
        + "MIIEowIBAAKCAQEAtestpayload\n"
        + "-----END " + "RSA PRIVATE KEY-----"
    )


def _fake_password_assign() -> str:
    return "password" + ' = "SuperSecret' + '123!"'


def _build_temp_source_repo(base: Path) -> Path:
    src = base / "source_repo"
    shutil.copytree(REPO_ROOT / "templates", src / "templates")
    shutil.copytree(
        REPO_ROOT / "scripts",
        src / "scripts",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # v1.3 U1: a valid update source is a product package — identity manifest
    # plus the full managed skills inventory (composition floor). demo-skill
    # rides as an allowed extra. The upgrade is pre-fix-neutral (identity was
    # unchecked before U1); post-fix it is REQUIRED for the source to resolve.
    shutil.copy2(REPO_ROOT / "plugin.json", src / "plugin.json")
    shutil.copytree(
        REPO_ROOT / "skills",
        src / "skills",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    skill_dir = src / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text("# Demo Skill\nInitial v1\n", encoding="utf-8")
    return src


class TestCurateInbox(unittest.TestCase):
    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scan_inbox_and_drafts_syntax_metadata_and_privacy(self) -> None:
        from scripts.curate_inbox import scan_inbox_and_drafts

        # Inbox items: one clean corp note, one secret-bearing note
        (self.root / "inbox" / "notes.md").write_text(
            f"Checked {_corp_host()} at {_corp_ip(12)} for {_corp_domain_user()}\n",
            encoding="utf-8",
        )
        (self.root / "inbox" / "leaked.md").write_text(
            f"Token: {_fake_ghp_token()}\n",
            encoding="utf-8",
        )

        # Drafts: valid .py with metadata, broken .py, valid .sh without metadata, empty .ps1
        (self.root / "tools" / "drafts" / "check_dns.py").write_text(
            "# status: draft\n# purpose: Verify internal dns\nprint('ok')\n",
            encoding="utf-8",
        )
        (self.root / "tools" / "drafts" / "broken.py").write_text(
            "# status: draft\n# purpose: Broken tool\ndef oops(:\n    pass\n",
            encoding="utf-8",
        )
        (self.root / "tools" / "drafts" / "quick.sh").write_text(
            "#!/bin/sh\necho ok\n",
            encoding="utf-8",
        )
        (self.root / "tools" / "drafts" / "empty.ps1").write_text(
            "   \n",
            encoding="utf-8",
        )

        # Stale source-recipe
        (self.root / "knowledge" / "infrastructure" / "stale.md").write_text(
            "---\n"
            "title: Stale Recipe\n"
            "kind: source-recipe\n"
            "ttl_days: 7\n"
            "last_verified: 2020-01-01\n"
            "---\n\n# Stale Recipe\n",
            encoding="utf-8",
        )

        res = scan_inbox_and_drafts(self.root)
        self.assertEqual(res["status"], "OK")

        inbox_by_path = {item["path"]: item for item in res["inbox"]}
        self.assertEqual(set(inbox_by_path.keys()), {"inbox/notes.md", "inbox/leaked.md"})
        self.assertEqual(inbox_by_path["inbox/notes.md"]["privacy_blocks"], 0)
        self.assertGreaterEqual(inbox_by_path["inbox/notes.md"]["privacy_reviews"], 1)
        self.assertEqual(inbox_by_path["inbox/leaked.md"]["privacy_blocks"], 1)

        drafts_by_path = {item["path"]: item for item in res["drafts"]}
        self.assertEqual(
            set(drafts_by_path.keys()),
            {
                "tools/drafts/check_dns.py",
                "tools/drafts/broken.py",
                "tools/drafts/quick.sh",
                "tools/drafts/empty.ps1",
            },
        )
        self.assertTrue(drafts_by_path["tools/drafts/check_dns.py"]["syntax_ok"])
        self.assertTrue(drafts_by_path["tools/drafts/check_dns.py"]["has_metadata"])
        self.assertTrue(drafts_by_path["tools/drafts/check_dns.py"]["ready_for_promotion"])

        self.assertFalse(drafts_by_path["tools/drafts/broken.py"]["syntax_ok"])
        self.assertIsNotNone(drafts_by_path["tools/drafts/broken.py"]["syntax_error"])
        self.assertFalse(drafts_by_path["tools/drafts/broken.py"]["ready_for_promotion"])

        self.assertTrue(drafts_by_path["tools/drafts/quick.sh"]["syntax_ok"])
        self.assertFalse(drafts_by_path["tools/drafts/quick.sh"]["has_metadata"])
        self.assertTrue(drafts_by_path["tools/drafts/quick.sh"]["ready_for_promotion"])

        self.assertFalse(drafts_by_path["tools/drafts/empty.ps1"]["syntax_ok"])
        self.assertFalse(drafts_by_path["tools/drafts/empty.ps1"]["ready_for_promotion"])

        self.assertEqual(len(res["stale_recipes"]), 1)
        self.assertEqual(res["stale_recipes"][0]["path"], "knowledge/infrastructure/stale.md")

    def test_descriptive_comment_before_metadata_still_detected(self) -> None:
        from scripts.curate_inbox import scan_inbox_and_drafts

        (self.root / "tools" / "drafts" / "with_banner.py").write_text(
            "#!/usr/bin/env python3\n"
            "# Check dns health across internal resolvers\n"
            "# status: draft\n"
            "# purpose: Probe internal resolver\n"
            "print('ok')\n",
            encoding="utf-8",
        )
        res = scan_inbox_and_drafts(self.root)
        drafts = {item["path"]: item for item in res["drafts"]}
        self.assertTrue(drafts["tools/drafts/with_banner.py"]["has_metadata"])

    def test_promote_draft_valid_and_fail_closed_refusals(self) -> None:
        from scripts.curate_inbox import promote_draft

        broken_draft = self.root / "tools" / "drafts" / "broken.py"
        broken_draft.write_text("def bad(:\n", encoding="utf-8")
        res_bad = promote_draft(
            self.root,
            "tools/drafts/broken.py",
            target_name="broken.py",
            purpose="Should fail syntax",
        )
        self.assertEqual(res_bad["status"], "REFUSED_SYNTAX")
        self.assertTrue(broken_draft.is_file())
        self.assertFalse((self.root / "tools" / "scripts" / "broken.py").exists())

        secret_val = _fake_ghp_token()
        secret_draft = self.root / "tools" / "drafts" / "secret.py"
        secret_draft.write_text(f"TOKEN = '{secret_val}'\n", encoding="utf-8")
        res_sec = promote_draft(
            self.root,
            "tools/drafts/secret.py",
            target_name="secret.py",
            purpose="Should fail privacy",
        )
        self.assertEqual(res_sec["status"], "REFUSED_PRIVACY")
        self.assertNotIn(secret_val, json.dumps(res_sec))
        self.assertTrue(secret_draft.is_file())
        self.assertFalse((self.root / "tools" / "scripts" / "secret.py").exists())

        # Secret inside purpose must also refuse before writing script or catalog
        clean_draft = self.root / "tools" / "drafts" / "clean.py"
        clean_draft.write_text("# status: draft\nprint('hello')\n", encoding="utf-8")
        res_purp_sec = promote_draft(
            self.root,
            "tools/drafts/clean.py",
            target_name="clean.py",
            purpose=f"Uses {secret_val}",
        )
        self.assertEqual(res_purp_sec["status"], "REFUSED_PRIVACY")
        self.assertNotIn(secret_val, json.dumps(res_purp_sec))
        self.assertFalse((self.root / "tools" / "scripts" / "clean.py").exists())

        # Path traversal and invalid target_name refused
        res_trav = promote_draft(
            self.root,
            "../outside.py",
            target_name="outside.py",
            purpose="Traversal",
        )
        self.assertEqual(res_trav["status"], "REFUSED_PATH")

        res_bad_name = promote_draft(
            self.root,
            "tools/drafts/clean.py",
            target_name="../evil.py",
            purpose="Bad name",
        )
        self.assertEqual(res_bad_name["status"], "REFUSED_PATH")

        # Valid promotion with pipe + newline in purpose
        res_ok = promote_draft(
            self.root,
            "tools/drafts/clean.py",
            target_name="check_host.py",
            purpose="Inspect host | ping\ncheck",
            safety="read-only",
        )
        self.assertEqual(res_ok["status"], "PROMOTED")
        self.assertTrue(res_ok["catalog_updated"])
        self.assertFalse(clean_draft.exists())

        dest = self.root / "tools" / "scripts" / "check_host.py"
        self.assertTrue(dest.is_file())
        dest_text = dest.read_text(encoding="utf-8")
        self.assertIn("# status: verified", dest_text)
        self.assertNotIn("# status: draft", dest_text)

        catalog_text = (self.root / "tools" / "catalog.md").read_text(encoding="utf-8")
        self.assertIn(
            "| check_host | `tools/scripts/check_host.py` | Inspect host \\| ping check | read-only | verified |",
            catalog_text,
        )

        report_path = self.root / str(res_ok["report_path"])
        self.assertTrue(report_path.is_file())
        index_text = (self.root / ".attic" / "index.md").read_text(encoding="utf-8")
        self.assertIn("tools/scripts/check_host.py", index_text)

        # Clobber existing verified tool refused
        clean_draft.write_text("print('again')\n", encoding="utf-8")
        res_clobber = promote_draft(
            self.root,
            "tools/drafts/clean.py",
            target_name="check_host.py",
            purpose="Duplicate",
        )
        self.assertTrue(str(res_clobber["status"]).startswith("REFUSED_"))
        self.assertTrue(clean_draft.is_file())

    def test_archive_item_non_destructive_and_collisions(self) -> None:
        from scripts.curate_inbox import archive_item

        note1 = self.root / "inbox" / "dump.txt"
        note1.write_text("first note\n", encoding="utf-8")
        res1 = archive_item(self.root, "inbox/dump.txt")
        self.assertEqual(res1["status"], "ARCHIVED")
        self.assertFalse(note1.exists())
        dest1 = self.root / str(res1["destination"])
        self.assertTrue(dest1.is_file())
        self.assertTrue(str(res1["destination"]).startswith("archive/inbox/"))

        # Collision with same filename on same day gets numeric suffix
        note2 = self.root / "inbox" / "dump.txt"
        note2.write_text("second note\n", encoding="utf-8")
        res2 = archive_item(self.root, "inbox/dump.txt")
        self.assertEqual(res2["status"], "ARCHIVED")
        dest2 = self.root / str(res2["destination"])
        self.assertTrue(dest2.is_file())
        self.assertNotEqual(dest1, dest2)
        self.assertEqual(dest1.read_text(encoding="utf-8"), "first note\n")
        self.assertEqual(dest2.read_text(encoding="utf-8"), "second note\n")

        # Cannot archive arbitrary workspace files outside inbox/ or tools/drafts/
        (self.root / "knowledge" / "keep.md").write_text("# Keep\n", encoding="utf-8")
        res_bad = archive_item(self.root, "knowledge/keep.md")
        self.assertEqual(res_bad["status"], "REFUSED_PATH")
        self.assertTrue((self.root / "knowledge" / "keep.md").is_file())

    def test_curate_cli_standalone_from_attic_scripts(self) -> None:
        script = self.root / ".attic" / "scripts" / "curate_inbox.py"
        shutil.copy2(REPO_ROOT / "scripts" / "curate_inbox.py", script)

        (self.root / "tools" / "drafts" / "ok.py").write_text("print(1)\n", encoding="utf-8")
        proc_scan = subprocess.run(
            [sys.executable, str(script), "scan", "--root", str(self.root), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_scan.returncode, 0, proc_scan.stderr)
        data = json.loads(proc_scan.stdout)
        self.assertEqual(data["status"], "OK")

        proc_promote = subprocess.run(
            [
                sys.executable,
                str(script),
                "promote",
                "--root",
                str(self.root),
                "--draft",
                "tools/drafts/ok.py",
                "--name",
                "ok.py",
                "--purpose",
                "Print one",
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_promote.returncode, 0, proc_promote.stderr)
        self.assertEqual(json.loads(proc_promote.stdout)["status"], "PROMOTED")

        # Refused promote returns exit code 1
        (self.root / "tools" / "drafts" / "bad.py").write_text("def x(:\n", encoding="utf-8")
        proc_refuse = subprocess.run(
            [
                sys.executable,
                str(script),
                "promote",
                "--root",
                str(self.root),
                "--draft",
                "tools/drafts/bad.py",
                "--name",
                "bad.py",
                "--purpose",
                "Bad",
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_refuse.returncode, 1)


class TestTuneAttic(unittest.TestCase):
    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_analyze_friction_metrics(self) -> None:
        from scripts.record_exp import record_entry
        from scripts.tune_attic import analyze_friction

        (self.root / "inbox" / "item1.md").write_text("hello\n", encoding="utf-8")
        (self.root / "tools" / "drafts" / "draft1.py").write_text("print(1)\n", encoding="utf-8")
        (self.root / "knowledge" / "infrastructure" / "old.md").write_text(
            "---\ntitle: Old\nkind: source-recipe\nttl_days: 5\nlast_verified: 2020-01-01\n---\n\n# Old\n",
            encoding="utf-8",
        )
        (self.root / "experience" / "tasks.md").write_text(
            "# Tasks\n\n- [ ] [PROBE] DIAG-001: check route\n",
            encoding="utf-8",
        )
        record_entry(
            self.root,
            kind="solution",
            category="net",
            target="gw",
            summary="ping check",
            outcome="ok",
        )
        (self.root / ".attic" / "reports" / "curate-20261217T000000Z.json").write_text(
            "{}\n", encoding="utf-8"
        )

        res = analyze_friction(self.root)
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["inbox_count"], 1)
        self.assertEqual(res["draft_count"], 1)
        self.assertEqual(len(res["stale_recipes"]), 1)
        self.assertEqual(res["open_probes"], 1)
        self.assertEqual(res["experience_counts"]["solutions"], 1)
        self.assertEqual(res["experience_counts"]["failures"], 0)
        self.assertEqual(res["experience_counts"]["observations"], 0)
        self.assertIn("compaction", res)
        self.assertGreaterEqual(res["report_counts"]["curate"], 1)

    def test_apply_and_restore_tune_plan(self) -> None:
        from scripts.tune_attic import apply_tune_plan, restore_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        orig_access = (self.root / "policies" / "access.md").read_text(encoding="utf-8")

        new_agents = orig_agents + "\n## Custom Wrapper Rule\n- Prefer read-only checks.\n"
        new_access = (
            "---\n"
            "allowed_harnesses: [codex]\n"
            "allowed_models: [local/*]\n"
            "unknown_model_policy: deny\n"
            "git_remote_policy: forbid\n"
            "allowed_git_remotes: []\n"
            "---\n# Locked Access\n"
        )
        new_custom_policy = "# Extra Policy\nAlways log probes.\n"

        plan_file = Path(self._tmp.name) / "plan.json"
        plan_file.write_text(
            json.dumps(
                {
                    "plan_id": "tune-001",
                    "edits": [
                        {"path": "AGENTS.md", "content": new_agents},
                        {"path": "policies/access.md", "content": new_access},
                        {"path": "policies/custom.md", "content": new_custom_policy},
                    ],
                }
            ),
            encoding="utf-8",
        )

        applied = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
        self.assertEqual(applied["status"], "APPLIED")
        self.assertEqual(
            applied["applied_paths"],
            ["AGENTS.md", "policies/access.md", "policies/custom.md"],
        )
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), new_agents)
        self.assertEqual((self.root / "policies" / "access.md").read_text(encoding="utf-8"), new_access)
        self.assertEqual((self.root / "policies" / "custom.md").read_text(encoding="utf-8"), new_custom_policy)
        self.assertTrue((self.root / str(applied["report_path"])).is_file())

        restored = restore_tune_plan(self.root, plan_file)
        self.assertEqual(restored["status"], "RESTORED")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertEqual((self.root / "policies" / "access.md").read_text(encoding="utf-8"), orig_access)
        self.assertFalse((self.root / "policies" / "custom.md").exists())

    # ---- v1.4 A14 Phase-2: C4-full restore guards (audit L38 «проверено») ----

    def _apply_marker_plan(self, plan_id: str = "tune-c4"):
        """Apply a one-edit marker plan; return (plan_file, orig, marked)."""
        from scripts.tune_attic import apply_tune_plan

        orig = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        marked = orig + "\n## C4 Marker\n- marker line.\n"
        plan_file = Path(self._tmp.name) / f"plan-{plan_id}.json"
        plan_file.write_text(
            json.dumps(
                {"plan_id": plan_id, "edits": [{"path": "AGENTS.md", "content": marked}]}
            ),
            encoding="utf-8",
        )
        applied = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
        self.assertEqual(applied["status"], "APPLIED", applied)
        return plan_file, orig, marked

    def test_c4_forged_manifest_outside_workspace_refused(self) -> None:
        """C4-full (audit L38): restore accepted an inline manifest from ANY
        disk directory (``snapshot_dir = plan_path.parent``) — the audit probe
        overwrote AGENTS.md from a forged manifest OUTSIDE the workspace.
        Post-fix the snapshot directory is CONTAINED under
        ``.attic/reports/snapshots/``; a forged external manifest + forged
        snapshot must REFUSE with the workspace untouched.
        RED pre-fix: RESTORED + overwritten."""
        from scripts.tune_attic import restore_tune_plan

        ext = Path(self._tmp.name) / "outside"
        ext.mkdir()
        forged = (self.root / "AGENTS.md").read_text(encoding="utf-8") \
            + "\nToken: " + _fake_ghp_token() + "\n"
        (ext / "forged.txt").write_text(forged, encoding="utf-8")
        mpath = ext / "manifest.json"
        mpath.write_text(
            json.dumps(
                {
                    "plan_id": "tune-forged",
                    "entries": [
                        {"path": "AGENTS.md", "existed": True, "snapshot_file": "forged.txt"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        before = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        res = restore_tune_plan(self.root, mpath)
        self.assertNotEqual(res["status"], "RESTORED", res)
        self.assertTrue(str(res["status"]).startswith("REFUSED"), res)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), before)

    def test_c4_restore_under_deny_refused_write_policy(self) -> None:
        """C4-full (JC-5 FINAL contract, v1.4 A15): restore is a MUTATOR —
        the audit probe ran it under ``Write Policy: deny``. TWO-LAYER
        enforcement (the migrate_ids precedent shape): the CLI surface
        refuses under deny without ``--confirm-write`` (zero mutations) and
        honors the flag; the LIBRARY side carries the directive gate TOO —
        a bare library call under deny is REFUSED_WRITE_POLICY (s4
        in-library enforcement, mirrors migrate_ids), and ``confirm=True``
        authorizes it. BEFORE/AFTER (disclosed per the kickoff §1): the A14
        interim contract had the library bare call stay functional (CLI-only
        gate) because the Red-Zone e2e pinned it; JC-5 moves the directive
        gate to the library with the SANCTIONED single e2e pin edit (the
        promote_draft-precedent env wrapper) — the e2e authorizes its
        restore mutation, zero assertion changes.
        RED pre-JC-5: the library bare call returned RESTORED under deny."""
        import scripts.tune_attic as tune_mod
        from scripts.tune_attic import restore_tune_plan

        plan_file, _orig, marked = self._apply_marker_plan("tune-c4-deny")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), marked)

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            # CLI surface: bare restore under deny -> refusal, zero mutations.
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = tune_mod.main(
                    ["restore", "--root", str(self.root), "--plan", str(plan_file), "--json"]
                )
            self.assertEqual(rc, 1, out.getvalue() + err.getvalue())
            payload = json.loads(out.getvalue())
            self.assertEqual(payload.get("status"), "REFUSED_WRITE_POLICY", payload)
            self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), marked)

            # Library surface (JC-5): the bare call under deny is REFUSED —
            # zero mutations (the s4 in-library gate, migrate_ids shape).
            res = restore_tune_plan(self.root, plan_file)
            self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
            self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), marked)

            # Library surface with confirm=True: authorized restore under deny.
            res2 = restore_tune_plan(self.root, plan_file, confirm=True)
            self.assertEqual(res2["status"], "RESTORED", res2)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), _orig)

        # CLI surface with the operator flag: authorized restore under deny.
        plan_file2, orig2, _marked2 = self._apply_marker_plan("tune-c4-deny2")
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = tune_mod.main(
                    [
                        "restore",
                        "--root",
                        str(self.root),
                        "--plan",
                        str(plan_file2),
                        "--confirm-write",
                        "--json",
                    ]
                )
            self.assertEqual(rc2, 0, out2.getvalue() + err2.getvalue())
            payload2 = json.loads(out2.getvalue())
            self.assertEqual(payload2.get("status"), "RESTORED", payload2)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig2)

    def test_c4_forged_snapshot_content_refused_privacy(self) -> None:
        """C4-full: restored bytes were written RAW — no privacy gate, no
        policy-content validation. A forged snapshot with CANONICAL placement
        (inside the workspace snapshots tree — past containment) but
        secret-bearing content must REFUSE_PRIVACY with zero writes.
        RED pre-fix: RESTORED + secret injected into AGENTS.md."""
        from scripts.tune_attic import restore_tune_plan

        snap_dir = self.root / ".attic" / "reports" / "snapshots" / "tune-forged"
        snap_dir.mkdir(parents=True)
        forged = (self.root / "AGENTS.md").read_text(encoding="utf-8") \
            + "\nToken: " + _fake_ghp_token() + "\n"
        (snap_dir / "forged.txt").write_text(forged, encoding="utf-8")
        (snap_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "plan_id": "tune-forged",
                    "entries": [
                        {"path": "AGENTS.md", "existed": True, "snapshot_file": "forged.txt"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        before = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        res = restore_tune_plan(self.root, snap_dir / "manifest.json")
        self.assertEqual(res["status"], "REFUSED_PRIVACY", res)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), before)

    def test_c4_restore_validation_is_atomic_zero_writes(self) -> None:
        """C4-full atomicity: two entries — one clean, one forged. The
        validate-all-then-write discipline must leave BOTH targets untouched
        on refusal (pre-fix there was no validation at all: every entry was
        written as the loop reached it — the forged secret landed)."""
        from scripts.tune_attic import restore_tune_plan

        snap_dir = self.root / ".attic" / "reports" / "snapshots" / "tune-forged2"
        snap_dir.mkdir(parents=True)
        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        orig_access = (self.root / "policies" / "access.md").read_text(encoding="utf-8")
        (snap_dir / "clean.txt").write_text(orig_agents + "\n## Clean\n", encoding="utf-8")
        (snap_dir / "forged.txt").write_text(
            orig_access + "\nToken: " + _fake_ghp_token() + "\n", encoding="utf-8"
        )
        (snap_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "plan_id": "tune-forged2",
                    "entries": [
                        {"path": "AGENTS.md", "existed": True, "snapshot_file": "clean.txt"},
                        {
                            "path": "policies/access.md",
                            "existed": True,
                            "snapshot_file": "forged.txt",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        res = restore_tune_plan(self.root, snap_dir / "manifest.json")
        self.assertEqual(res["status"], "REFUSED_PRIVACY", res)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertEqual(
            (self.root / "policies" / "access.md").read_text(encoding="utf-8"), orig_access
        )

    def test_c4_non_utf8_snapshot_refused_fail_closed(self) -> None:
        """C4-full adversarial companion: the pre-fix restore fell back to
        RAW bytes for non-UTF8 snapshot payloads (L702-703) — unverifiable
        content straight into the Red Zone. A payload that cannot be decoded
        cannot be validated, so the fix refuses it fail-closed (no write).
        RED pre-fix: RESTORED via the raw-bytes fallback."""
        from scripts.tune_attic import restore_tune_plan

        snap_dir = self.root / ".attic" / "reports" / "snapshots" / "tune-forged3"
        snap_dir.mkdir(parents=True)
        (snap_dir / "binary.txt").write_bytes(b"\xff\xfe\x00not-utf8\x00payload")
        (snap_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "plan_id": "tune-forged3",
                    "entries": [
                        {"path": "AGENTS.md", "existed": True, "snapshot_file": "binary.txt"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        before = (self.root / "AGENTS.md").read_bytes()
        res = restore_tune_plan(self.root, snap_dir / "manifest.json")
        self.assertNotEqual(res["status"], "RESTORED", res)
        self.assertEqual((self.root / "AGENTS.md").read_bytes(), before)

    def test_c4_canonical_manifest_restore_still_works(self) -> None:
        """Pin (green pre- AND post-fix): the CLI-documented recovery flow —
        ``restore --plan <canonical manifest.json>`` — keeps working after
        the containment fix (apply writes the manifest under the snapshots
        tree; restoring from that exact path is the designed path)."""
        from scripts.tune_attic import restore_tune_plan

        _plan_file, orig, _marked = self._apply_marker_plan("tune-c4-ok")
        mpath = self.root / ".attic" / "reports" / "snapshots" / "tune-c4-ok" / "manifest.json"
        self.assertTrue(mpath.is_file(), "apply must write the canonical manifest")
        res = restore_tune_plan(self.root, mpath)
        self.assertEqual(res["status"], "RESTORED", res)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig)

    def test_adversarial_secret_in_second_edit_leaves_first_untouched(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        secret_val = _fake_ghp_token()
        plan_file = Path(self._tmp.name) / "bad_secret_plan.json"
        plan_file.write_text(
            json.dumps(
                {
                    "plan_id": "bad-secret",
                    "edits": [
                        {"path": "AGENTS.md", "content": orig_agents + "\n# harmless\n"},
                        {"path": "policies/custom.md", "content": f"token = {secret_val}\n"},
                    ],
                }
            ),
            encoding="utf-8",
        )

        res = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
        self.assertEqual(res["status"], "REFUSED_PRIVACY")
        self.assertNotIn(secret_val, json.dumps(res))
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertFalse((self.root / "policies" / "custom.md").exists())

    def test_adversarial_invalid_boundaries_and_access_refuse_entire_batch(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        orig_boundaries = (self.root / "policies" / "boundaries.md").read_text(encoding="utf-8")

        plan_file = Path(self._tmp.name) / "bad_policy_plan.json"
        plan_file.write_text(
            json.dumps(
                {
                    "plan_id": "bad-boundaries",
                    "edits": [
                        {"path": "AGENTS.md", "content": orig_agents + "\n# change\n"},
                        {
                            "path": "policies/boundaries.md",
                            "content": "# Broken\nRed-Zone Policy: yolo\n## Red Zone\n- `AGENTS.md`\n",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

        res = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
        self.assertEqual(res["status"], "REFUSED_POLICY")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertEqual(
            (self.root / "policies" / "boundaries.md").read_text(encoding="utf-8"),
            orig_boundaries,
        )

        # Also check invalid policies/access.md
        bad_access_plan = Path(self._tmp.name) / "bad_access_plan.json"
        bad_access_plan.write_text(
            json.dumps(
                {
                    "plan_id": "bad-access",
                    "edits": [
                        {"path": "policies/access.md", "content": "---\nunknown_model_policy: maybe\n---\n"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        res_acc = apply_tune_plan(self.root, bad_access_plan, confirm_sha256=_raw_sha256(bad_access_plan))
        self.assertEqual(res_acc["status"], "REFUSED_POLICY")

    def test_adversarial_traversal_non_red_zone_and_rollback_on_io_error(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")

        for bad_path in ("../evil.txt", "knowledge/note.md", ".attic/scripts/build_index.py"):
            plan_file = Path(self._tmp.name) / "bad_path.json"
            plan_file.write_text(
                json.dumps(
                    {
                        "plan_id": "bad-path",
                        "edits": [{"path": bad_path, "content": "nope\n"}],
                    }
                ),
                encoding="utf-8",
            )
            res = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
            self.assertEqual(res["status"], "REFUSED_PATH", bad_path)

        # Simulated mid-batch write failure triggers automatic rollback
        orig_gitignore = (self.root / ".gitignore").read_text(encoding="utf-8")
        rollback_plan = Path(self._tmp.name) / "rollback_plan.json"
        rollback_plan.write_text(
            json.dumps(
                {
                    "plan_id": "io-fail",
                    "edits": [
                        {"path": "AGENTS.md", "content": orig_agents + "\n# changed\n"},
                        {"path": ".gitignore", "content": orig_gitignore + "\n*.tmp\n"},
                    ],
                }
            ),
            encoding="utf-8",
        )

        import scripts.tune_attic as tune_mod

        real_atomic = tune_mod.atomic_write_text
        calls = {"n": 0}

        def _flaky_write(path: Path, text: str) -> None:
            calls["n"] += 1
            if path.name == ".gitignore":
                raise OSError("simulated disk full")
            real_atomic(path, text)

        with mock.patch.object(tune_mod, "atomic_write_text", side_effect=_flaky_write):
            res_rb = tune_mod.apply_tune_plan(
                self.root, rollback_plan, confirm_sha256=_raw_sha256(rollback_plan)
            )

        self.assertEqual(res_rb["status"], "ROLLED_BACK")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8"), orig_gitignore)

    def test_tune_cli_standalone_and_exit_codes(self) -> None:
        script = self.root / ".attic" / "scripts" / "tune_attic.py"
        shutil.copy2(REPO_ROOT / "scripts" / "tune_attic.py", script)

        proc_an = subprocess.run(
            [sys.executable, str(script), "analyze", "--root", str(self.root), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_an.returncode, 0, proc_an.stderr)
        self.assertEqual(json.loads(proc_an.stdout)["status"], "OK")

        bad_json = Path(self._tmp.name) / "broken.json"
        bad_json.write_text("{not json", encoding="utf-8")
        proc_bad = subprocess.run(
            [
                sys.executable,
                str(script),
                "apply",
                "--root",
                str(self.root),
                "--plan",
                str(bad_json),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_bad.returncode, 2)

    def test_duplicate_plan_id_refused_and_restore_preflight_atomic(self) -> None:
        from scripts.tune_attic import apply_tune_plan, restore_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        orig_gitignore = (self.root / ".gitignore").read_text(encoding="utf-8")

        plan_file = Path(self._tmp.name) / "plan_dup.json"
        plan_file.write_text(
            json.dumps(
                {
                    "plan_id": "dup-id",
                    "edits": [
                        {"path": "AGENTS.md", "content": orig_agents + "\n# v1\n"},
                        {"path": ".gitignore", "content": orig_gitignore + "\n*.v1\n"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        first = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
        self.assertEqual(first["status"], "APPLIED")

        # Re-applying with same plan_id must fail closed without overwriting original snapshot
        plan_file_v2 = Path(self._tmp.name) / "plan_dup_v2.json"
        plan_file_v2.write_text(
            json.dumps(
                {
                    "plan_id": "dup-id",
                    "edits": [{"path": "AGENTS.md", "content": orig_agents + "\n# v2\n"}],
                }
            ),
            encoding="utf-8",
        )
        second = apply_tune_plan(self.root, plan_file_v2, confirm_sha256=_raw_sha256(plan_file_v2))
        self.assertEqual(second["status"], "REFUSED_EXISTS")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents + "\n# v1\n")

        # Remove snapshot file for 2nd entry (.gitignore) -> restore must fail pre-flight without mutating AGENTS.md
        snap_gitignore = self.root / ".attic" / "reports" / "snapshots" / "dup-id" / "files" / ".gitignore"
        snap_gitignore.unlink()
        rest = restore_tune_plan(self.root, plan_file)
        self.assertEqual(rest["status"], "ERROR")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents + "\n# v1\n")

    def test_apply_tune_plan_always_refuses_installed_hook_configs(self) -> None:
        from scripts.check_boundaries import classify_path, parse_boundaries
        from scripts.tune_attic import apply_tune_plan

        hook_targets = (
            ".claude/settings.json",
            ".codex/hooks.json",
            ".attic/hooks.json",
            ".cursor/hooks.json",
            ".gemini/settings.json",
            ".github/hooks/meta-pc-corp.json",
        )
        spec = parse_boundaries(self.root / "policies" / "boundaries.md")
        self.assertIsNone(spec.policy_error)

        for idx, hook_path in enumerate(hook_targets):
            with self.subTest(hook_path=hook_path):
                # Confirm the hook config is mapped to Red Zone yet still refused by tune_attic.py
                self.assertEqual(classify_path(hook_path, spec), "red")
                target_file = self.root / hook_path
                target_file.parent.mkdir(parents=True, exist_ok=True)
                original_text = '{"hooks": {"_owner": "meta-pc-corp"}}\n'
                target_file.write_text(original_text, encoding="utf-8")

                plan_file = Path(self._tmp.name) / f"hook_bypass_{idx}.json"
                plan_file.write_text(
                    json.dumps(
                        {
                            "plan_id": f"hook-bypass-{idx}",
                            "edits": [{"path": hook_path, "content": "{}\n"}],
                        }
                    ),
                    encoding="utf-8",
                )
                res = apply_tune_plan(self.root, plan_file, confirm_sha256=_raw_sha256(plan_file))
                self.assertEqual(res["status"], "REFUSED_PATH")
                self.assertEqual(target_file.read_text(encoding="utf-8"), original_text)


class TestExportSanitized(unittest.TestCase):
    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_export_artifact_redacts_corp_data_and_refuses_secrets(self) -> None:
        from scripts._privacy import classify
        from scripts.export_sanitized import export_artifact

        ip = _corp_ip(42)
        dns = _corp_host("ad01")
        unc = _corp_unc("fs01", "finance")
        dom_user = _corp_domain_user("alice")
        local_path = _corp_local_user("alice")
        email = _corp_email("alice")
        host_pc = "DESKTOP-" + "XYZ9876"

        src_file = self.root / "knowledge" / "infrastructure" / "ad.md"
        src_file.write_text(
            f"# AD Notes\n"
            f"Server: {dns} ({ip}) on {host_pc}\n"
            f"Share: {unc} owned by {dom_user} ({email})\n"
            f"Local copy: {local_path}\n",
            encoding="utf-8",
        )

        out_file = Path(self._tmp.name) / "exported_ad.md"
        res = export_artifact(self.root, "knowledge/infrastructure/ad.md", out_path=out_file)
        self.assertEqual(res["status"], "EXPORTED")
        self.assertTrue(out_file.is_file())
        exported = out_file.read_text(encoding="utf-8")
        self.assertEqual(exported, res["content"])

        for raw in (ip, dns, unc, dom_user, local_path, email, host_pc):
            self.assertNotIn(raw, exported)
        self.assertIn("<SERVER_01>", exported)
        self.assertIn("<USER_01>", exported)
        self.assertIn("<UNC_SHARE>", exported)
        self.assertIn("<LOCAL_USER_HOME>", exported)

        residual_blocks = [
            f for f in classify(exported, profile="portable-export") if f.severity == "BLOCK"
        ]
        self.assertEqual(residual_blocks, [])

        # Secret-bearing artifact is refused without writing out_path or echoing secret
        secret_val = _fake_private_key()
        secret_file = self.root / "inbox" / "key.md"
        secret_file.write_text(f"Key:\n{secret_val}\n", encoding="utf-8")
        blocked_out = Path(self._tmp.name) / "should_not_exist.md"
        res_sec = export_artifact(self.root, "inbox/key.md", out_path=blocked_out)
        self.assertEqual(res_sec["status"], "REFUSED_SECRET")
        self.assertFalse(blocked_out.exists())
        self.assertNotIn("MIIEowIBAAKCAQEAtestpayload", json.dumps(res_sec))

        # Traversal refused
        res_trav = export_artifact(self.root, "../outside.md")
        self.assertEqual(res_trav["status"], "REFUSED_PATH")

    def test_export_context_pack_consistent_aliases_query_and_truncation(self) -> None:
        from scripts._privacy import classify
        from scripts.export_sanitized import export_context_pack

        ip = _corp_ip(99)
        dom_user = _corp_domain_user("bob")

        (self.root / "knowledge" / "infrastructure" / "net.md").write_text(
            f"# Core Network\nGateway is {ip} managed by {dom_user} today.\n",
            encoding="utf-8",
        )
        (self.root / "experience" / "solutions.md").write_text(
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            f"| 2026-12-17 | [net] | {ip} | Route flap | {dom_user} reset BGP peer on {ip} |\n",
            encoding="utf-8",
        )
        (self.root / "knowledge" / "organization" / "hr.md").write_text(
            "# HR Contacts\nUnrelated onboarding checklist.\n",
            encoding="utf-8",
        )

        # Explicit relpaths: shared placeholder table keeps <SERVER_01> and <USER_01> consistent
        pack = export_context_pack(
            self.root,
            relpaths=["knowledge/infrastructure/net.md", "experience/solutions.md"],
        )
        self.assertEqual(pack["status"], "EXPORTED")
        content = str(pack["content"])
        self.assertIn("## Source: knowledge/infrastructure/net.md", content)
        self.assertIn("## Source: experience/solutions.md", content)
        self.assertNotIn(ip, content)
        self.assertNotIn(dom_user, content)
        self.assertGreaterEqual(content.count("<SERVER_01>"), 3)
        self.assertGreaterEqual(content.count("<USER_01>"), 2)
        self.assertNotIn("<SERVER_02>", content)
        self.assertNotIn("<USER_02>", content)

        # Query search matches relevant files only
        q_pack = export_context_pack(self.root, query="BGP peer")
        self.assertEqual(q_pack["status"], "EXPORTED")
        self.assertEqual(q_pack["sources"], ["experience/solutions.md"])

        # Empty / unmatched query returns EMPTY
        empty_pack = export_context_pack(self.root, query="nonexistenttokenxyz")
        self.assertEqual(empty_pack["status"], "EMPTY")

        # Truncation keeps length <= max_chars and still passes portable-export check
        (self.root / "knowledge" / "infrastructure" / "big.md").write_text(
            "# Big\n" + (f"Entry for {ip} by {dom_user}.\n" * 40),
            encoding="utf-8",
        )
        trunc_pack = export_context_pack(
            self.root,
            relpaths=["knowledge/infrastructure/big.md"],
            max_chars=200,
        )
        self.assertEqual(trunc_pack["status"], "EXPORTED")
        trunc_content = str(trunc_pack["content"])
        self.assertLessEqual(len(trunc_content), 200)
        self.assertIn("...[truncated]", trunc_content)
        self.assertEqual(
            [f for f in classify(trunc_content, profile="portable-export") if f.severity == "BLOCK"],
            [],
        )

    def test_export_mandatory_post_redaction_leak_guard(self) -> None:
        import scripts.export_sanitized as exp_mod

        (self.root / "knowledge" / "infrastructure" / "doc.md").write_text(
            "Clean text\n", encoding="utf-8"
        )
        out_path = Path(self._tmp.name) / "leaked_out.md"
        # Simulate a redaction bug leaving a raw private IP in the output
        with mock.patch.object(
            exp_mod,
            "sanitize_or_refuse",
            return_value=("Leaked " + _corp_ip(77), []),
        ):
            res = exp_mod.export_artifact(
                self.root, "knowledge/infrastructure/doc.md", out_path=out_path
            )
        self.assertEqual(res["status"], "REFUSED_RESIDUAL_LEAK")
        self.assertFalse(out_path.exists())

    def test_export_cli_standalone_and_exit_codes(self) -> None:
        script = self.root / ".attic" / "scripts" / "export_sanitized.py"
        shutil.copy2(REPO_ROOT / "scripts" / "export_sanitized.py", script)

        (self.root / "knowledge" / "conventions" / "git.md").write_text(
            f"# Git\nMirror: {_corp_host('git01')}\n", encoding="utf-8"
        )
        out_file = Path(self._tmp.name) / "cli_pack.md"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "context-pack",
                "--root",
                str(self.root),
                "--files",
                "knowledge/conventions/git.md",
                "--out",
                str(out_file),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "EXPORTED")
        self.assertTrue(out_file.is_file())

    def test_export_context_pack_straddling_identifiers_redacted_before_truncation(self) -> None:
        from scripts._privacy import classify
        from scripts.export_sanitized import export_context_pack

        dns = _corp_host("ad01")
        unc = _corp_unc("fs01", "finance")
        # Place UNC and DNS right across max_chars - len("\n...[truncated]\n") (16)
        header = "## Source: knowledge/infrastructure/straddle.md\n\n"
        pad_len = 140 - len(header) - 16 - 4
        doc = ("x" * pad_len) + f" {unc} and {dns} tail\n"
        (self.root / "knowledge" / "infrastructure" / "straddle.md").write_text(doc, encoding="utf-8")

        res = export_context_pack(
            self.root,
            relpaths=["knowledge/infrastructure/straddle.md"],
            max_chars=140,
        )
        self.assertEqual(res["status"], "EXPORTED")
        content = str(res["content"])
        self.assertLessEqual(len(content), 140)
        self.assertNotIn("fs01", content)
        self.assertNotIn("ad01", content)
        self.assertNotIn("\\\\fs", content)
        self.assertEqual(
            [f for f in classify(content, profile="portable-export") if f.severity == "BLOCK"],
            [],
        )


class TestExportSanitizedHardening(unittest.TestCase):
    """Step 15 (backlog §5): export hardening — explicit binary refusal,
    REVIEW-escalated final verification, SANITIZED_PENDING_REVIEW marking,
    and report path hygiene. Privacy-safe literals are runtime-constructed
    (split concatenation) exactly like the module-level _corp_* helpers."""

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_export_binary_artifact_explicit_refusal(self) -> None:
        from scripts.export_sanitized import export_artifact

        blob = self.root / "knowledge" / "infrastructure" / "blob.md"
        blob.write_bytes(b"\x00\x01\x02 binary blob \xff\xfe")
        out_file = Path(self._tmp.name) / "should_not_exist.md"

        res = export_artifact(self.root, "knowledge/infrastructure/blob.md", out_path=out_file)
        self.assertEqual(res["status"], "REFUSED_BINARY")
        self.assertIn("binary", str(res.get("reason", "")).lower())
        self.assertEqual(res.get("source"), "knowledge/infrastructure/blob.md")
        self.assertFalse(out_file.exists())

        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "export_sanitized.py"),
                "artifact",
                "--root",
                str(self.root),
                "--path",
                "knowledge/infrastructure/blob.md",
                "--out",
                str(out_file),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "REFUSED_BINARY")
        self.assertIn("blob.md", json.dumps(data))
        self.assertFalse(out_file.exists())

    def test_export_pack_binary_refusal_files_and_query(self) -> None:
        from scripts.export_sanitized import export_context_pack

        (self.root / "knowledge" / "infrastructure" / "blob.md").write_bytes(b"\x00\x02 binary")
        (self.root / "knowledge" / "conventions" / "bgp.md").write_text(
            "# BGP\nPeer notes\n", encoding="utf-8"
        )

        res_files = export_context_pack(
            self.root,
            relpaths=["knowledge/conventions/bgp.md", "knowledge/infrastructure/blob.md"],
        )
        self.assertEqual(res_files["status"], "REFUSED_BINARY")
        self.assertEqual(res_files.get("source"), "knowledge/infrastructure/blob.md")

        res_query = export_context_pack(self.root, query="BGP peer")
        self.assertEqual(res_query["status"], "REFUSED_BINARY")
        self.assertIn("blob.md", json.dumps(res_query))

    def test_export_success_marks_sanitized_pending_review(self) -> None:
        from scripts.export_sanitized import export_artifact, export_context_pack

        doc = self.root / "knowledge" / "conventions" / "notes.md"
        doc.write_text(f"# Notes\nServer {_corp_ip(9)}\n", encoding="utf-8")

        res = export_artifact(self.root, "knowledge/conventions/notes.md")
        self.assertEqual(res["status"], "EXPORTED")
        self.assertEqual(res["review_status"], "SANITIZED_PENDING_REVIEW")
        self.assertTrue(res["review_required"])
        self.assertIn("human review", str(res["review_note"]).lower())

        pack = export_context_pack(self.root, relpaths=["knowledge/conventions/notes.md"])
        self.assertEqual(pack["status"], "EXPORTED")
        self.assertEqual(pack["review_status"], "SANITIZED_PENDING_REVIEW")

    def test_export_report_sanitizes_local_paths(self) -> None:
        script = REPO_ROOT / "scripts" / "export_sanitized.py"
        doc = self.root / "knowledge" / "conventions" / "notes.md"
        doc.write_text("# Clean note\n", encoding="utf-8")
        out_file = Path(self._tmp.name) / "deep" / "out.md"
        out_file.parent.mkdir(parents=True, exist_ok=True)

        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "artifact",
                "--root",
                str(self.root),
                "--path",
                "knowledge/conventions/notes.md",
                "--out",
                str(out_file),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        stdout = proc.stdout
        self.assertNotIn(Path(self._tmp.name).as_posix(), stdout)
        self.assertNotIn(str(Path(self._tmp.name)), stdout)
        data = json.loads(stdout)
        self.assertEqual(data["status"], "EXPORTED")
        self.assertEqual(data["review_status"], "SANITIZED_PENDING_REVIEW")

        # v1.3 E1: re-exporting over the SAME existing out path now requires
        # the explicit opt-in (backlog §A2 item 1 — default refusal with zero
        # writes, pinned by TestExportProtection); the text-mode hygiene
        # assertions below are unchanged.
        proc_txt = subprocess.run(
            [
                sys.executable,
                str(script),
                "artifact",
                "--root",
                str(self.root),
                "--path",
                "knowledge/conventions/notes.md",
                "--out",
                str(out_file),
                "--allow-overwrite",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_txt.returncode, 0)
        self.assertNotIn(str(Path(self._tmp.name)), proc_txt.stdout)

    def test_final_verification_escalates_review_residual(self) -> None:
        import scripts.export_sanitized as exp_mod

        doc = self.root / "knowledge" / "conventions" / "notes.md"
        doc.write_text("Clean text\n", encoding="utf-8")
        residuals = {
            "email_review": "Mail " + "probe" + "@acme-internal.org",
            "session_review": "Token " + "sess_" + "ion_resid01",
        }
        for label, residual_text in residuals.items():
            with self.subTest(category=label):
                out_path = Path(self._tmp.name) / f"residual_{label}.md"
                with mock.patch.object(
                    exp_mod, "sanitize_or_refuse", return_value=(residual_text, [])
                ):
                    res = exp_mod.export_artifact(
                        self.root, "knowledge/conventions/notes.md", out_path=out_path
                    )
                self.assertEqual(res["status"], "REFUSED_RESIDUAL_LEAK")
                self.assertFalse(out_path.exists())


class TestExportProtection(unittest.TestCase):
    """v1.3 Wave A / E1 (backlog §A2): export protection.

    Ports the auditor's two scenarios (``test_export_preserves_original_page``
    + ``test_exports_remove_personal_identifiers_from_reports`` from
    review_checks.py) into штатные tests, plus the §A2 treatment matrix:
    out-vs-ALL-inputs collision refusal, existing-foreign-file default refusal
    with explicit opt-in, equivalent-path variants, deterministic safe aliases
    consistent across fields and modes, and zero partial artifacts on refusal.
    """

    MARKER = "fixture-user" + "@sampleunit." + "corp"  # split-concatenation (gate discipline)

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "attic"
        init_workspace(self.root, harness="codex")
        (self.root / "knowledge" / "organization").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, dict]:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "export_sanitized.py"),
             *argv, "--json"],
            cwd=str(self.base), env=env, capture_output=True, text=True,
            encoding="utf-8", timeout=120,
        )
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, payload

    def _listing(self) -> list[str]:
        return sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*"))

    # -- auditor scenario 1: out==in must never overwrite the source ---------

    def test_export_preserves_original_page(self) -> None:
        from scripts.export_sanitized import export_artifact

        rel = "knowledge/organization/fixture.md"
        path = self.root / rel
        path.write_text("Fixture " + self.MARKER, encoding="utf-8")
        original = path.read_bytes()
        listing_before = self._listing()

        res = export_artifact(self.root, rel, out_path=path)
        self.assertTrue(str(res.get("status", "")).startswith("REFUSED_"), res)
        self.assertEqual(path.read_bytes(), original, "Export modified the input")
        self.assertEqual(self._listing(), listing_before, "refusal left partial artifacts")

    def test_context_pack_preserves_original_pages(self) -> None:
        from scripts.export_sanitized import export_context_pack

        rel_a = "knowledge/organization/page-a.md"
        rel_b = "knowledge/organization/page-b.md"
        (self.root / rel_a).write_text("Fixture " + self.MARKER + "\n", encoding="utf-8")
        (self.root / rel_b).write_text("Page B body\n", encoding="utf-8")
        original_a = (self.root / rel_a).read_bytes()
        original_b = (self.root / rel_b).read_bytes()
        listing_before = self._listing()

        # out_path == one of the relpaths' targets
        res = export_context_pack(self.root, relpaths=[rel_a, rel_b], out_path=self.root / rel_a)
        self.assertTrue(str(res.get("status", "")).startswith("REFUSED_"), res)
        self.assertEqual((self.root / rel_a).read_bytes(), original_a)
        self.assertEqual((self.root / rel_b).read_bytes(), original_b)
        self.assertEqual(self._listing(), listing_before, "refusal left partial artifacts")

    def test_equivalent_path_variants_refused(self) -> None:
        from scripts.export_sanitized import export_artifact

        rel = "knowledge/organization/equiv.md"
        path = self.root / rel
        path.write_text("Fixture " + self.MARKER + "\n", encoding="utf-8")
        original = path.read_bytes()

        # ".."-laden equivalent spelling of the SAME source path
        sneaky_out = self.root / "knowledge" / ".." / "knowledge" / "organization" / "equiv.md"
        res = export_artifact(self.root, rel, out_path=sneaky_out)
        self.assertTrue(str(res.get("status", "")).startswith("REFUSED_"), res)
        self.assertEqual(path.read_bytes(), original)

        # symlink out -> source (where the platform allows it)
        link_out = self.base / "linked_out.md"
        try:
            link_out.symlink_to(path)
        except (OSError, NotImplementedError):
            link_out = None
        if link_out is not None:
            res2 = export_artifact(self.root, rel, out_path=link_out)
            self.assertTrue(str(res2.get("status", "")).startswith("REFUSED_"), res2)
            self.assertEqual(path.read_bytes(), original)

    # -- auditor scenario 2: identifiers must not survive in the response ----

    def test_exports_remove_personal_identifiers_from_reports(self) -> None:
        from scripts.export_sanitized import export_artifact, export_context_pack

        rel = "knowledge/organization/" + self.MARKER + ".md"
        (self.root / rel).write_text("Fixture " + self.MARKER, encoding="utf-8")

        results = {
            "artifact": export_artifact(self.root, rel),
            "context": export_context_pack(self.root, relpaths=[rel]),
        }
        for name, result in results.items():
            with self.subTest(name=name):
                self.assertFalse(self.MARKER in str(result.get("content", "")), "Marker retained in content")
                self.assertFalse(self.MARKER in json.dumps(result), "Marker retained in metadata")

        # Deterministic alias consistency: same input -> same alias across
        # fields AND across artifact / context-pack.
        art, ctx = results["artifact"], results["context"]
        self.assertEqual(art.get("source"), (ctx.get("sources") or [None])[0])
        self.assertNotEqual(art.get("source"), rel, "identifier-bearing rel must be aliased")

    # -- existing-foreign-file default refusal + explicit opt-in -------------

    def test_existing_foreign_file_requires_opt_in(self) -> None:
        from scripts.export_sanitized import export_artifact

        rel = "knowledge/organization/plain.md"
        (self.root / rel).write_text("Clean fixture body\n", encoding="utf-8")
        foreign_out = self.base / "foreign_existing.md"
        foreign_out.write_text("KEEP ME\n", encoding="utf-8")

        res = export_artifact(self.root, rel, out_path=foreign_out)
        self.assertEqual(res.get("status"), "REFUSED_OVERWRITE", res)
        self.assertEqual(foreign_out.read_text(encoding="utf-8"), "KEEP ME\n")

        res2 = export_artifact(self.root, rel, out_path=foreign_out, allow_overwrite=True)
        self.assertEqual(res2.get("status"), "EXPORTED", res2)
        self.assertIn("Clean fixture body", foreign_out.read_text(encoding="utf-8"))

    # -- CLI surface: exit codes, refusal statuses, opt-in flag ---------------

    def test_cli_collision_and_overwrite_exit_codes(self) -> None:
        rel = "knowledge/organization/cli.md"
        path = self.root / rel
        path.write_text("Fixture " + self.MARKER + "\n", encoding="utf-8")
        original = path.read_bytes()

        rc, res = self._run_cli(
            ["artifact", "--root", str(self.root), "--path", rel, "--out", str(path)]
        )
        self.assertEqual(rc, 1, res)
        self.assertTrue(str(res.get("status", "")).startswith("REFUSED_"))
        self.assertEqual(path.read_bytes(), original)

        foreign_out = self.base / "cli_foreign.md"
        foreign_out.write_text("KEEP ME\n", encoding="utf-8")
        rc2, res2 = self._run_cli(
            ["artifact", "--root", str(self.root), "--path", rel, "--out", str(foreign_out)]
        )
        self.assertEqual(rc2, 1, res2)
        self.assertEqual(res2.get("status"), "REFUSED_OVERWRITE")
        self.assertEqual(foreign_out.read_text(encoding="utf-8"), "KEEP ME\n")

        rc3, res3 = self._run_cli(
            ["artifact", "--root", str(self.root), "--path", rel, "--out", str(foreign_out),
             "--allow-overwrite"]
        )
        self.assertEqual(rc3, 0, res3)
        self.assertEqual(res3.get("status"), "EXPORTED")


class TestUpdateAttic(unittest.TestCase):
    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.src_repo = _build_temp_source_repo(self.base)
        self.target = self.base / "attic"
        init_workspace(self.target, harness="codex", source_repo=self.src_repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_check_apply_restore_and_inviolable_user_pages(self) -> None:
        from scripts.update_attic import apply_update, check_update, restore_update

        # Populate user-owned files across every protected directory
        user_files = {
            self.target / "AGENTS.md": "# User Custom Agents\nKeep me intact.\n",
            self.target / "policies" / "boundaries.md": (
                self.target / "policies" / "boundaries.md"
            ).read_text(encoding="utf-8")
            + "\n# Custom comment\n",
            self.target / "knowledge" / "organization" / "org.md": "# Org\nUser knowledge.\n",
            self.target / "tools" / "scripts" / "user_tool.py": "print('user tool')\n",
            self.target / "tools" / "catalog.md": (
                self.target / "tools" / "catalog.md"
            ).read_text(encoding="utf-8")
            + "| user_tool | `tools/scripts/user_tool.py` | User tool | read-only | verified |\n",
            self.target / "experience" / "solutions.md": "# Solutions\nUser row.\n",
            self.target / "workflows" / "daily.md": "# Daily\nUser workflow.\n",
            self.target / "inbox" / "note.md": "User inbox note.\n",
            self.target / ".gitignore": (self.target / ".gitignore").read_text(encoding="utf-8")
            + "\n# custom ignore\n",
        }
        for path, text in user_files.items():
            path.write_text(text, encoding="utf-8")
        attic_json_before = (self.target / ".attic" / "attic.json").read_text(encoding="utf-8")

        # Initially up-to-date
        res0 = check_update(self.target, self.src_repo)
        self.assertEqual(res0["status"], "UP_TO_DATE")
        self.assertEqual(res0["changed_files"], [])
        self.assertEqual(res0["added_files"], [])

        # Modify existing script, add new script, modify existing skill, add new skill
        orig_common = (self.target / ".attic" / "scripts" / "_common.py").read_text(encoding="utf-8")
        (self.src_repo / "scripts" / "_common.py").write_text(
            orig_common + "\n# updated marker v2\n", encoding="utf-8"
        )
        (self.src_repo / "scripts" / "new_helper.py").write_text(
            '"""New helper."""\nVALUE = 42\n', encoding="utf-8"
        )
        (self.src_repo / "skills" / "demo-skill" / "SKILL.md").write_text(
            "# Demo Skill\nUpdated v2\n", encoding="utf-8"
        )
        (self.src_repo / "skills" / "demo-skill" / "extra.md").write_text(
            "Extra skill doc\n", encoding="utf-8"
        )

        res_chk = check_update(self.target, self.src_repo)
        self.assertEqual(res_chk["status"], "UPDATE_AVAILABLE")
        self.assertIn(".attic/scripts/_common.py", res_chk["changed_files"])
        self.assertIn(".attic/skills/demo-skill/SKILL.md", res_chk["changed_files"])
        self.assertIn(".attic/scripts/new_helper.py", res_chk["added_files"])
        self.assertIn(".attic/skills/demo-skill/extra.md", res_chk["added_files"])

        res_app = apply_update(self.target, self.src_repo)
        self.assertEqual(res_app["status"], "UPDATED")
        self.assertIn(".attic/scripts/_common.py", res_app["updated_files"])
        self.assertIn(".attic/scripts/new_helper.py", res_app["added_files"])
        self.assertTrue((self.target / ".attic" / "scripts" / "new_helper.py").is_file())
        self.assertIn(
            "# updated marker v2",
            (self.target / ".attic" / "scripts" / "_common.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "Updated v2",
            (self.target / ".attic" / "skills" / "demo-skill" / "SKILL.md").read_text(encoding="utf-8"),
        )

        # Inviolable user pages untouched
        for path, expected in user_files.items():
            self.assertEqual(path.read_text(encoding="utf-8"), expected, f"Modified user file: {path}")
        self.assertEqual(
            (self.target / ".attic" / "attic.json").read_text(encoding="utf-8"),
            attic_json_before,
        )

        # Restore reverts managed updates and removes newly added managed files
        journal_path = self.target / str(res_app["journal_path"])
        self.assertTrue(journal_path.is_file())
        res_rest = restore_update(self.target, journal_path)
        self.assertEqual(res_rest["status"], "RESTORED")
        self.assertEqual(
            (self.target / ".attic" / "scripts" / "_common.py").read_text(encoding="utf-8"),
            orig_common,
        )
        self.assertEqual(
            (self.target / ".attic" / "skills" / "demo-skill" / "SKILL.md").read_text(encoding="utf-8"),
            "# Demo Skill\nInitial v1\n",
        )
        self.assertFalse((self.target / ".attic" / "scripts" / "new_helper.py").exists())
        self.assertFalse((self.target / ".attic" / "skills" / "demo-skill" / "extra.md").exists())

        # User pages still untouched after restore
        for path, expected in user_files.items():
            self.assertEqual(path.read_text(encoding="utf-8"), expected)

    def test_tampered_journal_cannot_touch_user_pages(self) -> None:
        from scripts.update_attic import restore_update

        user_doc = self.target / "knowledge" / "organization" / "org.md"
        user_doc.write_text("# Keep intact\n", encoding="utf-8")

        tampered = self.base / "tampered_journal.json"
        tampered.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "snapshot_dir": ".attic/reports/update-snapshots/fake",
                    "entries": [
                        {"path": "knowledge/organization/org.md", "existed": False, "snapshot_file": None}
                    ],
                }
            ),
            encoding="utf-8",
        )
        res = restore_update(self.target, tampered)
        self.assertTrue(str(res["status"]).startswith("REFUSED_"))
        self.assertEqual(user_doc.read_text(encoding="utf-8"), "# Keep intact\n")

    def test_update_cli_standalone_and_exit_codes(self) -> None:
        script = self.target / ".attic" / "scripts" / "update_attic.py"
        shutil.copy2(REPO_ROOT / "scripts" / "update_attic.py", script)

        proc_up_to_date = subprocess.run(
            [
                sys.executable,
                str(script),
                "check",
                "--source",
                str(self.src_repo),
                "--target",
                str(self.target),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_up_to_date.returncode, 0, proc_up_to_date.stderr)
        self.assertEqual(json.loads(proc_up_to_date.stdout)["status"], "UP_TO_DATE")

        (self.src_repo / "scripts" / "added_cli_test.py").write_text("X = 1\n", encoding="utf-8")
        proc_avail = subprocess.run(
            [
                sys.executable,
                str(script),
                "check",
                "--source",
                str(self.src_repo),
                "--target",
                str(self.target),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_avail.returncode, 1)
        self.assertEqual(json.loads(proc_avail.stdout)["status"], "UPDATE_AVAILABLE")

        proc_apply = subprocess.run(
            [
                sys.executable,
                str(script),
                "apply",
                "--source",
                str(self.src_repo),
                "--target",
                str(self.target),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_apply.returncode, 0, proc_apply.stderr)
        apply_data = json.loads(proc_apply.stdout)
        self.assertEqual(apply_data["status"], "UPDATED")

        proc_restore = subprocess.run(
            [
                sys.executable,
                str(script),
                "restore",
                "--journal",
                str(self.target / apply_data["journal_path"]),
                "--target",
                str(self.target),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc_restore.returncode, 0, proc_restore.stderr)
        self.assertEqual(json.loads(proc_restore.stdout)["status"], "RESTORED")

    def test_restore_update_preflight_and_snapshot_confinement(self) -> None:
        from scripts.update_attic import apply_update, restore_update

        # Reject snapshot_dir outside .attic/reports/update-snapshots/
        bad_journal = self.base / "unconfined_journal.json"
        bad_journal.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "snapshot_dir": ".attic/reports/other-dir",
                    "entries": [],
                }
            ),
            encoding="utf-8",
        )
        res_conf = restore_update(self.target, bad_journal)
        self.assertEqual(res_conf["status"], "REFUSED_PATH")

        # Missing snapshot for 2nd entry must not mutate 1st entry during restore
        c_path = self.src_repo / "scripts" / "_common.py"
        p_path = self.src_repo / "scripts" / "_privacy.py"
        c_path.write_text(c_path.read_text(encoding="utf-8") + "\n# v2\n", encoding="utf-8")
        p_path.write_text(p_path.read_text(encoding="utf-8") + "\n# v2\n", encoding="utf-8")
        applied = apply_update(self.target, self.src_repo)
        self.assertEqual(applied["status"], "UPDATED")

        journal_file = self.target / str(applied["journal_path"])
        journal_data = json.loads(journal_file.read_text(encoding="utf-8"))
        snap_dir = self.target / str(journal_data["snapshot_dir"])
        second_snap = snap_dir / "files" / ".attic" / "scripts" / "_privacy.py"
        second_snap.unlink()

        common_before_restore = (self.target / ".attic" / "scripts" / "_common.py").read_text(encoding="utf-8")
        res_partial = restore_update(self.target, journal_file)
        self.assertEqual(res_partial["status"], "ERROR")
        self.assertEqual(
            (self.target / ".attic" / "scripts" / "_common.py").read_text(encoding="utf-8"),
            common_before_restore,
        )


class TestUpdateSourceIdentity(unittest.TestCase):
    """v1.3 Wave A / U1: update source identity + expected_before re-verification.

    Ports the auditor scenarios from ``check_update_source.py`` (product /
    checkout root / foreign — mirrored here against the real two-layer
    checkout) plus the backlog §A1 acceptance cases (old same-name root
    package, nested ambiguity, stale check report, source swap, disposable
    copy rollback + post-update surfaces). The meta-project updater pattern
    at product scale: ONE source resolution shared by check and apply,
    composition floor pinned pre-journal, apply re-verifies expected_before
    hashes, every refusal performs ZERO workspace mutations (auditor
    snapshot discipline: byte content, not mtimes).
    """

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        # A real workspace initialized from the REAL product package: the
        # product source is UP_TO_DATE against it by construction.
        self.ws = self.base / "attic"
        res = init_workspace(self.ws, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(res["status"], "OK", res)
        self.repo_root = REPO_ROOT.parent  # two-layer checkout root

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------------

    def _snapshot(self) -> dict[str, object]:
        """Auditor-style byte snapshot of the workspace (content, not mtimes)."""
        snap: dict[str, object] = {}
        for p in sorted(self.ws.rglob("*")):
            rel = p.relative_to(self.ws).as_posix()
            snap[rel] = p.read_bytes() if p.is_file() else ("dir",)
        return snap

    def _run_cli(self, argv: list[str]) -> tuple[int, dict]:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "update_attic.py"),
             *argv, "--json"],
            cwd=str(self.base), env=env, capture_output=True, text=True,
            encoding="utf-8", timeout=120,
        )
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, payload

    def _copy_product_package(self, dest: Path) -> Path:
        """Disposable copy of the product package (scripts + skills + manifest)."""
        for sub in ("scripts", "skills"):
            shutil.copytree(
                REPO_ROOT / sub, dest / sub,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        shutil.copy2(REPO_ROOT / "plugin.json", dest / "plugin.json")
        return dest

    # -- auditor scenario 1: product package source (GREEN even pre-fix) -------

    def test_product_source_up_to_date_zero_mutation(self) -> None:
        from scripts.update_attic import check_update

        before = self._snapshot()
        res = check_update(self.ws, REPO_ROOT)
        self.assertEqual(res["status"], "UP_TO_DATE")
        self.assertEqual(res["changed_files"], [])
        self.assertEqual(res["added_files"], [])
        self.assertEqual(self._snapshot(), before)

    # -- auditor scenario 2: clean-clone root resolves the nested package ------

    def test_checkout_root_resolves_single_nested_product_package(self) -> None:
        before = self._snapshot()
        rc, res = self._run_cli(["check", "--source", str(self.repo_root),
                                 "--target", str(self.ws)])
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["status"], "UP_TO_DATE")
        self.assertEqual(res["added_files"], [])
        self.assertEqual(res["changed_files"], [])
        self.assertEqual(Path(str(res["source_resolved"])).resolve(), REPO_ROOT.resolve())
        self.assertEqual(self._snapshot(), before)

        # check AND apply select the SAME single source; wrapper modules and
        # skills never enter the workspace.
        rc_a, res_a = self._run_cli(["apply", "--source", str(self.repo_root),
                                     "--target", str(self.ws)])
        self.assertEqual(rc_a, 0, res_a)
        self.assertEqual(res_a["status"], "UP_TO_DATE")
        self.assertEqual(Path(str(res_a["source_resolved"])).resolve(), REPO_ROOT.resolve())
        self.assertEqual(self._snapshot(), before)
        deployed_scripts = {p.name for p in (self.ws / ".attic" / "scripts").iterdir()}
        self.assertNotIn("update_meta_project.py", deployed_scripts)
        deployed_skills = {p.name for p in (self.ws / ".attic" / "skills").iterdir()}
        self.assertNotIn("init-meta-project", deployed_skills)

    # -- auditor scenario 3: foreign synthetic project -------------------------

    def test_foreign_source_refused_zero_mutation(self) -> None:
        foreign = self.base / "foreign"
        (foreign / "scripts").mkdir(parents=True)
        (foreign / "scripts" / "_common.py").write_text("# unrelated package\n", encoding="utf-8")
        (foreign / "skills" / "elsewhere").mkdir(parents=True)
        (foreign / "skills" / "elsewhere" / "SKILL.md").write_text("# unrelated skill\n", encoding="utf-8")

        before = self._snapshot()
        rc, res = self._run_cli(["check", "--source", str(foreign), "--target", str(self.ws)])
        self.assertEqual(rc, 1, res)
        self.assertTrue(str(res.get("status", "")).startswith("REFUSED"))
        self.assertTrue(str(res.get("reason") or "").strip())
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(list(self.ws.glob(".attic/reports/update-*.json")), [])

    # -- acceptance case 3: old root manifest with the SAME name ---------------

    def test_old_samename_root_package_refused_by_composition(self) -> None:
        old = self.base / "old_root"
        (old / "scripts").mkdir(parents=True)
        (old / "scripts" / "_common.py").write_text("# old module\n", encoding="utf-8")
        (old / "skills" / "init-attic").mkdir(parents=True)
        (old / "skills" / "init-attic" / "SKILL.md").write_text("# old skill\n", encoding="utf-8")
        (old / "plugin.json").write_text(
            json.dumps({"name": "meta-pc-corp", "version": "0.9.0"}), encoding="utf-8"
        )

        before = self._snapshot()
        rc, res = self._run_cli(["check", "--source", str(old), "--target", str(self.ws)])
        self.assertEqual(rc, 1, res)
        self.assertEqual(res.get("status"), "REFUSED_SOURCE_COMPOSITION")
        reason = str(res.get("reason") or "")
        self.assertIn("task_ledger.py", reason)
        self.assertIn("push-to-hive-attic", reason)
        self.assertEqual(self._snapshot(), before)

    def test_ambiguous_nested_candidates_refused(self) -> None:
        amb = self.base / "ambiguous_root"
        for name in ("meta-pc-corp", "meta-pc-corp-mirror"):
            pkg = amb / name
            (pkg / "scripts").mkdir(parents=True)
            (pkg / "scripts" / "_common.py").write_text("# x\n", encoding="utf-8")
            (pkg / "plugin.json").write_text(
                json.dumps({"name": "meta-pc-corp", "version": "1.0.0"}), encoding="utf-8"
            )

        before = self._snapshot()
        rc, res = self._run_cli(["check", "--source", str(amb), "--target", str(self.ws)])
        self.assertEqual(rc, 1, res)
        self.assertTrue(str(res.get("status", "")).startswith("REFUSED"))
        self.assertIn("ambigu", str(res.get("reason") or "").lower())
        self.assertEqual(self._snapshot(), before)

    # -- expected_before re-verification (check -> apply drift) ----------------

    def test_stale_expected_before_apply_refused(self) -> None:
        rc0, check = self._run_cli(["check", "--source", str(REPO_ROOT), "--target", str(self.ws)])
        self.assertEqual(rc0, 0, check)
        report = self.base / "check-report.json"
        report.write_text(json.dumps(check), encoding="utf-8")

        # Mutate one target file after the check — the drift the plan must catch.
        target_file = self.ws / ".attic" / "scripts" / "recall.py"
        target_file.write_text(
            target_file.read_text(encoding="utf-8") + "\n# post-check drift\n", encoding="utf-8"
        )

        before = self._snapshot()
        rc, res = self._run_cli([
            "apply", "--source", str(REPO_ROOT), "--target", str(self.ws),
            "--check-report", str(report),
        ])
        self.assertEqual(rc, 1, res)
        self.assertEqual(res.get("status"), "REFUSED_STALE_CHECK")
        self.assertEqual(res.get("stale_kind"), "target")
        self.assertIn("recall.py", json.dumps(res))
        self.assertEqual(self._snapshot(), before)

    def test_source_swap_between_check_and_apply_refused(self) -> None:
        src_copy = self._copy_product_package(self.base / "src_copy")
        rc0, check = self._run_cli(["check", "--source", str(src_copy), "--target", str(self.ws)])
        self.assertEqual(rc0, 0, check)
        self.assertEqual(check.get("status"), "UP_TO_DATE")
        report = self.base / "swap-report.json"
        report.write_text(json.dumps(check), encoding="utf-8")

        # Swap source content after the check (same composition, new bytes).
        (src_copy / "scripts" / "recall.py").write_text("# swapped source\n", encoding="utf-8")

        before = self._snapshot()
        rc, res = self._run_cli([
            "apply", "--source", str(src_copy), "--target", str(self.ws),
            "--check-report", str(report),
        ])
        self.assertEqual(rc, 1, res)
        self.assertEqual(res.get("status"), "REFUSED_STALE_CHECK")
        self.assertEqual(res.get("stale_kind"), "source")
        self.assertEqual(self._snapshot(), before)

    def test_apply_without_check_report_replans_with_notice(self) -> None:
        src_copy = self._copy_product_package(self.base / "replan_copy")
        (src_copy / "scripts" / "recall.py").write_text("# replan revision\n", encoding="utf-8")

        rc, res = self._run_cli(["apply", "--source", str(src_copy), "--target", str(self.ws)])
        self.assertEqual(rc, 0, res)
        self.assertEqual(res.get("status"), "UPDATED")
        self.assertTrue(res.get("re_planned"))
        self.assertIn(".attic/scripts/recall.py", res.get("updated_files", []))

    # -- acceptance: disposable copy apply + surfaces + rollback ---------------

    def test_disposable_copy_apply_surfaces_and_rollback(self) -> None:
        good = self._copy_product_package(self.base / "good_package")
        (good / "scripts" / "extra_added_tool.py").write_text("X = 1\n", encoding="utf-8")
        (good / "scripts" / "recall.py").write_text("# good-package revision\n", encoding="utf-8")

        rc, res = self._run_cli(["check", "--source", str(good), "--target", str(self.ws)])
        self.assertEqual(rc, 1, res)
        self.assertEqual(res.get("status"), "UPDATE_AVAILABLE")
        self.assertIn(".attic/scripts/extra_added_tool.py", res.get("added_files", []))
        self.assertIn(".attic/scripts/recall.py", res.get("changed_files", []))

        rc, res = self._run_cli(["apply", "--source", str(good), "--target", str(self.ws)])
        self.assertEqual(rc, 0, res)
        self.assertEqual(res.get("status"), "UPDATED")

        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(
            [sys.executable, "-B", str(self.ws / ".attic" / "scripts" / "inspect_attic.py"),
             "--target", str(self.ws), "--read-only", "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout).get("state"), "HEALTHY_ACTIVE")

        proc = subprocess.run(
            [sys.executable, "-B", str(self.ws / ".attic" / "scripts" / "recall.py"),
             "--query", "attic", "--root", str(self.ws), "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        rc2, res2 = self._run_cli(["check", "--source", str(good), "--target", str(self.ws)])
        self.assertEqual(rc2, 0, res2)
        self.assertEqual(res2.get("status"), "UP_TO_DATE")

        # Rollback from the deliberately-good package: added foreign file
        # removed, changed file reverted, user pages untouched.
        user_page = self.ws / "knowledge" / "acceptance-note.md"
        user_page.write_text("# Acceptance\nuser page\n", encoding="utf-8")
        recall_before = (REPO_ROOT / "scripts" / "recall.py").read_text(encoding="utf-8")

        rc, res = self._run_cli([
            "restore", "--journal", str(self.ws / str(res["journal_path"])),
            "--target", str(self.ws),
        ])
        self.assertEqual(rc, 0, res)
        self.assertEqual(res.get("status"), "RESTORED")
        self.assertFalse((self.ws / ".attic" / "scripts" / "extra_added_tool.py").exists())
        self.assertEqual(
            (self.ws / ".attic" / "scripts" / "recall.py").read_text(encoding="utf-8"),
            recall_before,
        )
        self.assertEqual(user_page.read_text(encoding="utf-8"), "# Acceptance\nuser page\n")


class TestUpdateMigrationSurface(unittest.TestCase):
    """v1.3 Wave B / B2-U2 (packet h-fe9300062ed3): update-drift migration surface.

    Ports auditor update-drift facts (1)(2)(3)(5) into regression pins and
    pins the adjudicated migration contract:

    - F1 lifecycle: plan-hash binding (tampered plan -> REFUSED_PLAN_HASH,
      zero mutations); manifest state machine IN_PROGRESS -> APPLIED /
      ROLLED_BACK under ``.attic/reports/update-snapshots/migration-<stamp>/``;
      idempotent re-run (UP_TO_DATE after migration); stale plan refuses
      naming re-plan; a crash-left IN_PROGRESS manifest refuses re-apply
      honestly (pointing at migrate-restore); restore marks ROLLED_BACK.
    - F2 intent: ``policies/migration-intent.json`` per-component
      ``"intentionally-absent"`` declarations = skip + note in plan/manifest;
      apply requires the intent file OR ``--accept-old-install``; neither ->
      REFUSE naming BOTH interpretations per component; the authorization
      decision is recorded in the manifest (auditable). R9: a declaration
      NEVER reactivates a write-policy gate by itself.
    - R3: whole-missing-files only — existing files (AGENTS.md,
      policies/access.md) are never edited in place by migration.
    - F4: the plan carries a .gitignore unified-diff preview; apply appends
      ONLY missing exclusion lines (operator lines never reordered/removed;
      the merge is idempotent).
    - F6 verdict side: ``check_update`` surfaces the structural drift
      (``migration_drift``) while the code journal stays code-only (C19).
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
        self.src_repo = _build_temp_source_repo(self.base)
        self.target = self.base / "attic"
        init_workspace(self.target, harness="codex", source_repo=self.src_repo)
        self._strip_to_old_install()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- old-install fixture (recon method: strip the v1.2-era surfaces) -----

    def _strip_to_old_install(self) -> None:
        """Simulate a pre-migration install: structural files missing, old
        .gitignore without the local-state exclusions, Red-file markers that
        prove R3 preservation (never edited in place)."""
        for rel in self.MIGRATION_COMPONENTS:
            (self.target / rel).unlink(missing_ok=True)
        (self.target / ".gitignore").write_text(
            "# old-version .gitignore (pre local-state exclusions)\n"
            "OLD-INSTALL-GITIGNORE-MARKER\n"
            ".env\n"
            "__pycache__/\n",
            encoding="utf-8",
        )
        agents = self.target / "AGENTS.md"
        agents.write_text(
            agents.read_text(encoding="utf-8") + "\nOLD-INSTALL-AGENTS-MARKER\n",
            encoding="utf-8",
        )
        access = self.target / "policies" / "access.md"
        access.write_text(
            access.read_text(encoding="utf-8") + "\nOLD-INSTALL-ACCESS-MARKER\n",
            encoding="utf-8",
        )

    def _strip_books_only(self) -> None:
        """Variant: keep policies/work.md + privacy.md (gate stays ACTIVE),
        strip the books and downgrade the .gitignore."""
        for rel in ("tasks/agent.md", "tasks/user.md",
                    "personalization/README.md", "personalization/preferences.md"):
            (self.target / rel).unlink(missing_ok=True)
        # The full strip removed the policies too — redeploy them so the
        # Write-Policy gate is ACTIVE for the CLI-gate pin.
        for rel in ("policies/work.md", "policies/privacy.md"):
            tmpl = self.src_repo / "templates" / rel
            (self.target / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.target / rel).write_bytes(tmpl.read_bytes())
        (self.target / ".gitignore").write_text(
            "# old-version .gitignore\nOLD-INSTALL-GITIGNORE-MARKER\n",
            encoding="utf-8",
        )

    def _plan(self, **kwargs) -> dict:
        from scripts.update_attic import migrate_plan

        return migrate_plan(self.target, self.src_repo, **kwargs)

    def _write_plan_file(self, res: dict, name: str = "plan.json") -> Path:
        plan_path = self.base / name
        plan_path.write_text(json.dumps(res), encoding="utf-8")
        return plan_path

    def _write_intent(self, components: dict[str, str] | None = None) -> None:
        payload = {"components": components or {}}
        (self.target / "policies" / "migration-intent.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    def _snapshot(self) -> dict:
        """Auditor-style byte snapshot (content, not mtimes)."""
        snap: dict[str, object] = {}
        for p in sorted(self.target.rglob("*")):
            rel = p.relative_to(self.target).as_posix()
            snap[rel] = p.read_bytes() if p.is_file() else ("dir",)
        return snap

    # -- F2: refusal without intent or accept flag ---------------------------

    def test_plan_refuses_naming_both_interpretations(self) -> None:
        before = self._snapshot()
        res = self._plan()
        self.assertEqual(res["status"], "REFUSED_UNDECLARED")
        undecided = {entry["path"] for entry in res["undecided"]}
        self.assertEqual(undecided, set(self.MIGRATION_COMPONENTS))
        text = json.dumps(res)
        # BOTH interpretations named per component — never auto-create
        self.assertIn("intentionally-absent", text)
        self.assertIn("--accept-old-install", text)
        self.assertIn("policies/migration-intent.json", text)
        self.assertEqual(self._snapshot(), before)  # zero mutations

    # -- F2: intent declarations skip + note; batch semantics ----------------

    def test_intent_declared_components_skipped_with_note(self) -> None:
        self._write_intent({"tasks/user.md": "intentionally-absent"})
        res = self._plan(accept_old_install=True)
        self.assertEqual(res["status"], "PLANNED")
        skipped = {entry["path"]: entry for entry in res["skipped"]}
        self.assertIn("tasks/user.md", skipped)
        self.assertEqual(skipped["tasks/user.md"]["note"], "intentionally-absent")
        created = {action["path"] for action in res["actions"]}
        self.assertIn("policies/work.md", created)
        self.assertNotIn("tasks/user.md", created)
        self.assertEqual(res["decision"]["intent_present"], True)

    def test_intent_alone_authorizes_batch_for_undeclared(self) -> None:
        # Intent file present (partial declarations) => the batch is
        # authorized; undeclared missing components become create actions.
        self._write_intent({"personalization/preferences.md": "intentionally-absent"})
        res = self._plan()  # NO accept flag — intent file alone authorizes
        self.assertEqual(res["status"], "PLANNED")
        created = {
            action["path"] for action in res["actions"] if action["action"] == "create"
        }
        self.assertEqual(
            created,
            set(self.MIGRATION_COMPONENTS) - {"personalization/preferences.md"},
        )
        self.assertEqual(res["decision"]["accept_old_install"], False)
        self.assertEqual(res["decision"]["intent_present"], True)

    def test_r9_intent_never_reactivates_gate(self) -> None:
        # R9: the declaration is inert data — it NEVER reactivates (or
        # deactivates) the write-policy gate by itself.
        from scripts._workpolicy import parse_work_policy, resolve_work_policy

        work_md = self.target / "policies" / "work.md"
        self.assertFalse(work_md.exists())
        self._write_intent({"policies/work.md": "intentionally-absent"})
        # gate still inactive with the declaration present
        self.assertIsNone(resolve_work_policy(parse_work_policy(work_md)))
        # and a DENY policy stays deny regardless of any declaration
        (work_md.parent / "migration-intent.json").write_text(
            json.dumps({"components": {"policies/work.md": "intentionally-absent"}}),
            encoding="utf-8",
        )
        template_work = self.src_repo / "templates" / "policies" / "work.md"
        work_md.write_text(template_work.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(resolve_work_policy(parse_work_policy(work_md)), "deny")

    # -- F1: apply lifecycle --------------------------------------------------

    def test_apply_with_accept_flag_records_decision_and_migrates(self) -> None:
        from scripts.update_attic import migrate_apply

        res = self._plan(accept_old_install=True)
        self.assertEqual(res["status"], "PLANNED")
        plan_path = self._write_plan_file(res)
        out = migrate_apply(self.target, self.src_repo, plan_path, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        for rel in self.MIGRATION_COMPONENTS:
            self.assertTrue((self.target / rel).is_file(), rel)
        manifest = json.loads(
            (self.target / str(out["manifest_path"])).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["state"], "APPLIED")
        # the authorization decision is recorded (auditable)
        self.assertTrue(manifest["decision"]["accept_old_install"])
        self.assertFalse(manifest["decision"]["intent_present"])

    def test_plan_hash_binds_apply(self) -> None:
        from scripts.update_attic import migrate_apply

        res = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(res)
        tampered = json.loads(json.dumps(res))
        tampered["actions"][0]["path"] = "policies/work.md"
        tampered["actions"][0]["source_sha256"] = "0" * 64
        plan_path.write_text(json.dumps(tampered), encoding="utf-8")
        before = self._snapshot()
        out = migrate_apply(self.target, self.src_repo, plan_path)
        self.assertEqual(out["status"], "REFUSED_PLAN_HASH")
        self.assertEqual(self._snapshot(), before)  # zero mutations

    def test_stale_plan_refuses_naming_replan(self) -> None:
        from scripts.update_attic import migrate_apply

        res = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(res)
        # Operator materializes one component between plan and apply
        (self.target / "tasks").mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            self.src_repo / "templates" / "tasks" / "agent.md",
            self.target / "tasks" / "agent.md",
        )
        before = self._snapshot()
        out = migrate_apply(self.target, self.src_repo, plan_path)
        self.assertEqual(out["status"], "REFUSED_STALE_PLAN")
        self.assertIn("migrate-plan", json.dumps(out))
        self.assertEqual(self._snapshot(), before)  # zero mutations

    def test_apply_idempotent_and_restore_rolls_back(self) -> None:
        from scripts.update_attic import migrate_apply, migrate_restore

        res = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(res)
        out = migrate_apply(self.target, self.src_repo, plan_path, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        manifest_rel = str(out["manifest_path"])

        # Idempotent re-run: the recomputed plan sees no drift
        again = self._plan(accept_old_install=True)
        self.assertEqual(again["status"], "UP_TO_DATE")

        # Restore: removes created files, reverts .gitignore, marks ROLLED_BACK
        rest = migrate_restore(self.target, self.target / manifest_rel)
        self.assertEqual(rest["status"], "RESTORED")
        manifest = json.loads(
            (self.target / manifest_rel).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["state"], "ROLLED_BACK")
        for rel in self.MIGRATION_COMPONENTS:
            self.assertFalse((self.target / rel).exists(), rel)
        gitignore = (self.target / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("OLD-INSTALL-GITIGNORE-MARKER", gitignore)
        lines = gitignore.splitlines()
        self.assertNotIn("tasks/", lines)  # append reverted, operator lines kept

    def test_in_progress_manifest_refuses_reapply_pointing_at_restore(self) -> None:
        from scripts.update_attic import migrate_apply

        stamp_dir = (
            self.target / ".attic" / "reports" / "update-snapshots"
            / "migration-20261220T000000Z-crash"
        )
        stamp_dir.mkdir(parents=True)
        (stamp_dir / "manifest.json").write_text(
            json.dumps({"state": "IN_PROGRESS", "created_at": "2026-12-20T00:00:00Z",
                        "entries": []}),
            encoding="utf-8",
        )
        res = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(res)
        before = self._snapshot()
        out = migrate_apply(self.target, self.src_repo, plan_path)
        self.assertEqual(out["status"], "REFUSED_EXISTS")
        self.assertEqual(out.get("manifest_state"), "IN_PROGRESS")
        self.assertIn("migrate-restore", json.dumps(out))
        self.assertEqual(self._snapshot(), before)  # zero mutations

    def test_apply_write_policy_gate_refuses_without_confirm(self) -> None:
        # CLI apply surface: an ACTIVE deny gate (work.md kept) refuses the
        # migration apply without --confirm-write (zero mutations), mirroring
        # the code-update apply gate discipline.
        self._strip_books_only()
        res = self._plan(accept_old_install=True)
        self.assertEqual(res["status"], "PLANNED")
        plan_path = self._write_plan_file(res)
        env = {k: v for k, v in os.environ.items() if k != "ATTIC_ALLOW_WRITE"}
        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "update_attic.py"),
             "migrate-apply", "--source", str(self.src_repo),
             "--target", str(self.target), "--plan", str(plan_path), "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env,
            cwd=str(self.base), timeout=120,
        )
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        self.assertEqual(proc.returncode, 1, payload)
        self.assertEqual(payload.get("status"), "REFUSED_WRITE_POLICY")
        self.assertFalse((self.target / "tasks" / "agent.md").exists())
        self.assertIn("OLD-INSTALL-GITIGNORE-MARKER",
                      (self.target / ".gitignore").read_text(encoding="utf-8"))

    # -- F4: gitignore diff preview + append-only merge -----------------------

    def test_plan_carries_gitignore_diff_preview(self) -> None:
        res = self._plan(accept_old_install=True)
        gi = res["gitignore"]
        self.assertTrue(gi["existed"])
        self.assertIn("tasks/", gi["missing_lines"])
        self.assertIn("personalization/", gi["missing_lines"])
        self.assertIn("workspace/", gi["missing_lines"])
        self.assertIn(".attic/runtime/", gi["missing_lines"])
        # preview BEFORE apply — a unified diff, workspace untouched at plan time
        diff_text = "\n".join(gi["diff_preview"])
        self.assertIn("+tasks/", diff_text)
        self.assertIn("+personalization/", diff_text)
        gitignore = (self.target / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn("tasks/", gitignore.splitlines())

    def test_apply_appends_only_missing_lines_idempotently(self) -> None:
        from scripts.update_attic import migrate_apply

        res = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(res)
        out = migrate_apply(self.target, self.src_repo, plan_path, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        lines = (self.target / ".gitignore").read_text(encoding="utf-8").splitlines()
        # operator lines preserved verbatim, in order, first
        self.assertEqual(lines[0], "# old-version .gitignore (pre local-state exclusions)")
        self.assertEqual(lines[1], "OLD-INSTALL-GITIGNORE-MARKER")
        self.assertEqual(lines[2], ".env")
        self.assertEqual(lines[3], "__pycache__/")
        for want in ("workspace/", ".attic/runtime/", "tasks/", "personalization/"):
            self.assertIn(want, lines[4:])
            self.assertEqual(lines.count(want), 1)  # append-only, no duplicates

        # Adversarial idempotence: operator deletes ONE exclusion line;
        # re-plan + apply re-appends exactly that line, nothing else moves.
        text = (self.target / ".gitignore").read_text(encoding="utf-8").replace(
            "tasks/\n", "", 1
        )
        (self.target / ".gitignore").write_text(text, encoding="utf-8")
        res2 = self._plan(accept_old_install=True)
        self.assertEqual(res2["status"], "PLANNED")  # gitignore drift persists
        plan2 = self._write_plan_file(res2, "plan2.json")
        out2 = migrate_apply(self.target, self.src_repo, plan2)
        self.assertEqual(out2["status"], "MIGRATED")
        lines2 = (self.target / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines2.count("tasks/"), 1)
        self.assertEqual(
            lines2[:4],
            ["# old-version .gitignore (pre local-state exclusions)",
             "OLD-INSTALL-GITIGNORE-MARKER", ".env", "__pycache__/"],
        )

    # -- auditor fact regression pins (1)(2)(3)(5) ----------------------------

    def test_post_migration_facts_restored_and_gate_reengages(self) -> None:
        from scripts.update_attic import migrate_apply

        res = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(res)
        out = migrate_apply(self.target, self.src_repo, plan_path, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        # Fact (1)(2): policies + books present again
        for rel in self.MIGRATION_COMPONENTS:
            self.assertTrue((self.target / rel).is_file(), rel)
        # Fact (5): gitignore exclusions present
        gi_lines = (self.target / ".gitignore").read_text(encoding="utf-8").splitlines()
        for want in ("tasks/", "personalization/", "workspace/", ".attic/runtime/"):
            self.assertIn(want, gi_lines)
        # Fact (3): record_exp gated again (work.md deny-default re-created)
        env = {k: v for k, v in os.environ.items() if k != "ATTIC_ALLOW_WRITE"}
        proc = subprocess.run(
            [sys.executable, "-B",
             str(self.target / ".attic" / "scripts" / "record_exp.py"),
             "--root", str(self.target), "--kind", "observation",
             "--category", "migration-pin", "--target", "t",
             "--summary", "s", "--outcome", "o", "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env,
            cwd=str(self.target), timeout=120,
        )
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        self.assertEqual(payload.get("status"), "REFUSED_WRITE_POLICY")
        self.assertEqual(proc.returncode, 1)
        # R3: existing Red files never edited in place
        self.assertIn("OLD-INSTALL-AGENTS-MARKER",
                      (self.target / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("OLD-INSTALL-ACCESS-MARKER",
                      (self.target / "policies" / "access.md").read_text(encoding="utf-8"))

    def test_check_update_surfaces_migration_drift_code_journal_stays_code_only(self) -> None:
        from scripts.update_attic import check_update, migrate_apply

        res = check_update(self.target, self.src_repo)
        self.assertEqual(res["status"], "UP_TO_DATE")  # code surface matches
        self.assertEqual(res["changed_files"], [])
        self.assertEqual(res["added_files"], [])
        drift = res.get("migration_drift")
        self.assertIsInstance(drift, dict)
        self.assertEqual(set(drift.get("missing_components", [])),
                         set(self.MIGRATION_COMPONENTS))
        self.assertIn("tasks/", drift.get("gitignore_missing_lines", []))
        # C19 discipline: the code journal surface stays code-only
        for path in res["changed_files"] + res["added_files"]:
            self.assertFalse(path.startswith(("policies/", "tasks/", "personalization/")), path)

        # After migration the drift inventory clears (idempotent visibility)
        plan = self._plan(accept_old_install=True)
        plan_path = self._write_plan_file(plan)
        out = migrate_apply(self.target, self.src_repo, plan_path, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        res2 = check_update(self.target, self.src_repo)
        self.assertEqual(res2["status"], "UP_TO_DATE")
        self.assertEqual(res2["migration_drift"]["missing_components"], [])
        self.assertEqual(res2["migration_drift"]["gitignore_missing_lines"], [])


def _canon_hash(data: bytes) -> str:
    """Independent contract hash: canonical line endings (CRLF/CR -> LF), then SHA-256."""
    import hashlib

    normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


class TestPromoteToolCard(unittest.TestCase):
    """Backlog item 6: promote stores the tool card; scan surfaces integrity state."""

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _promote_clean(self, name: str = "check_host.py") -> dict:
        from scripts.curate_inbox import promote_draft

        draft = self.root / "tools" / "drafts" / "clean_src.py"
        draft.write_text(
            "# status: draft\n# purpose: Inspect host health\nprint('host check')\n",
            encoding="utf-8",
        )
        return promote_draft(
            self.root,
            "tools/drafts/clean_src.py",
            target_name=name,
            purpose="Inspect host health",
            safety="read-only",
        )

    def test_promote_writes_full_schema_card_with_matching_sha256(self) -> None:
        import re

        res = self._promote_clean()
        self.assertEqual(res["status"], "PROMOTED")
        self.assertEqual(res.get("card"), "tools/scripts/check_host.meta.json")

        card_file = self.root / "tools" / "scripts" / "check_host.meta.json"
        self.assertTrue(card_file.is_file())
        card = json.loads(card_file.read_text(encoding="utf-8"))

        # Full backlog §6 schema present with honest types.
        for field in (
            "name",
            "version",
            "platform",
            "status",
            "safety",
            "requires",
            "tags",
            "last_verified",
            "successful_runs",
            "failed_runs",
            "sha256",
        ):
            self.assertIn(field, card, f"card missing field: {field}")
        self.assertEqual(card["name"], "check_host")
        self.assertEqual(card["status"], "verified")
        self.assertEqual(card["safety"], "read-only")
        self.assertEqual(card["requires"], [])
        self.assertEqual(card["tags"], [])
        self.assertEqual(card["successful_runs"], 0)
        self.assertEqual(card["failed_runs"], 0)
        self.assertRegex(card["last_verified"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIsInstance(card["version"], str)
        self.assertIsInstance(card["platform"], str)

        # Card hash matches the promoted script (canonical bytes).
        dest = self.root / "tools" / "scripts" / "check_host.py"
        self.assertEqual(card["sha256"], _canon_hash(dest.read_bytes()))

    def test_scan_surfaces_unverified_after_post_promote_modification(self) -> None:
        from scripts.curate_inbox import scan_inbox_and_drafts

        res = self._promote_clean()
        self.assertEqual(res["status"], "PROMOTED")

        clean_scan = scan_inbox_and_drafts(self.root)
        self.assertEqual(clean_scan["unverified_tools"], [])
        self.assertEqual(clean_scan["invalid_tool_cards"], [])

        # Modify the promoted script behind the card's back -> invalidation.
        dest = self.root / "tools" / "scripts" / "check_host.py"
        dest.write_text(dest.read_text(encoding="utf-8") + "\nprint('mutated')\n", encoding="utf-8")

        dirty_scan = scan_inbox_and_drafts(self.root)
        self.assertEqual(
            [item["path"] for item in dirty_scan["unverified_tools"]],
            ["tools/scripts/check_host.py"],
        )
        self.assertEqual(
            dirty_scan["unverified_tools"][0]["effective_status"], "unverified_modified"
        )
        self.assertEqual(dirty_scan["invalid_tool_cards"], [])


class TestExportOSErrorScrubbing(unittest.TestCase):
    """F2 micro-fix: library error reasons must never carry raw local roots.

    OS exception text embedded in ``reason`` (read/decode failures) can carry
    absolute local paths; emitted reports scrub them through the same
    root-scrubbing applied elsewhere, preserving the named relative source
    and rc != 0 semantics.
    """

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _doc(self) -> Path:
        doc = self.root / "knowledge" / "conventions" / "notes.md"
        doc.write_text("Clean text\n", encoding="utf-8")
        return doc

    def test_oserror_read_reason_scrubbed_in_library_and_cli(self) -> None:
        import scripts.export_sanitized as exp_mod

        doc = self._doc()
        raw_root = str(self.root.resolve())
        abs_doc = str(doc.resolve())

        with mock.patch.object(
            Path, "read_bytes", side_effect=OSError(13, "Permission denied", abs_doc)
        ):
            res_art = exp_mod.export_artifact(self.root, "knowledge/conventions/notes.md")
            res_pack = exp_mod.export_context_pack(
                self.root, relpaths=["knowledge/conventions/notes.md"]
            )

        for res in (res_art, res_pack):
            self.assertEqual(res["status"], "ERROR")
            self.assertEqual(res["source"], "knowledge/conventions/notes.md")
            self.assertIn("cannot read source", res["reason"])
            self.assertNotIn(raw_root, res["reason"])
            self.assertNotIn(raw_root.replace("\\", "/"), res["reason"])
            self.assertIn("<SANITIZED_PATH>", res["reason"])

        # CLI keeps rc != 0 and the scrubbed reason in the emitted report.
        buf = io.StringIO()
        with mock.patch.object(
            Path, "read_bytes", side_effect=OSError(13, "Permission denied", abs_doc)
        ), redirect_stdout(buf):
            rc = exp_mod.main(
                [
                    "artifact",
                    "--root",
                    str(self.root),
                    "--path",
                    "knowledge/conventions/notes.md",
                    "--json",
                ]
            )
        self.assertEqual(rc, 2)
        self.assertNotIn(raw_root, buf.getvalue())
        self.assertIn("cannot read source", buf.getvalue())

    def test_decode_error_reasons_stay_scrubbed_and_named(self) -> None:
        import scripts.export_sanitized as exp_mod

        doc = self._doc()
        raw_root = str(self.root.resolve())

        # The decode branch is defense-in-depth behind the binary sniff:
        # neutralize the sniff so invalid UTF-8 reaches the decode handler.
        with mock.patch.object(exp_mod, "_is_binary", return_value=False), mock.patch.object(
            Path, "read_bytes", return_value=b"\xff\xfe bad bytes"
        ):
            res_art = exp_mod.export_artifact(self.root, "knowledge/conventions/notes.md")
            res_pack = exp_mod.export_context_pack(
                self.root, relpaths=["knowledge/conventions/notes.md"]
            )

        self.assertEqual(res_art["status"], "ERROR")
        self.assertEqual(res_art["source"], "knowledge/conventions/notes.md")
        self.assertIn("cannot decode source as UTF-8", res_art["reason"])
        self.assertNotIn(raw_root, res_art["reason"])

        self.assertEqual(res_pack["status"], "ERROR")
        self.assertEqual(res_pack["source"], "knowledge/conventions/notes.md")
        self.assertIn("cannot decode source", res_pack["reason"])
        self.assertNotIn(raw_root, res_pack["reason"])


class TestExportRawIdentifierLeak(unittest.TestCase):
    """Bug 4 (h-31050a5808cf): PII-class file names must never leak raw.

    v1.3 E1 aliased the not-found/query/success legs, but the ERROR legs
    still emitted the RAW ``rel`` (OSError / REFUSED_BINARY /
    UnicodeDecodeError — in BOTH export_artifact and export_context_pack),
    and the F2-era exception text carried the raw file name as a
    root-scrubbed residue. Invariant: every emitted ``source`` routes
    through ``_response_alias``; exception-text residues alias-substitute
    the rel spellings; REFUSED_PATH never echoes ValueError text
    (``Path.relative_to`` embeds the resolved ABSOLUTE path — audit-found
    same-class extension, disclosed in the report).
    """

    MARKER = "decoy.person" + "@sampleunit." + "corp"  # split-concatenation (gate discipline)

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")
        (self.root / "knowledge" / "organization").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pii_doc(self, suffix: str = ".md") -> tuple[str, Path]:
        rel = "knowledge/organization/" + self.MARKER + suffix
        doc = self.root / rel
        doc.write_text("Clean text\n", encoding="utf-8")
        return rel, doc

    def test_oserror_branch_aliases_source_and_reason_residue(self) -> None:
        import scripts.export_sanitized as exp_mod

        rel, doc = self._pii_doc()
        abs_doc = str(doc.resolve())

        with mock.patch.object(
            Path, "read_bytes", side_effect=OSError(13, "Permission denied", abs_doc)
        ):
            res_art = exp_mod.export_artifact(self.root, rel)
            res_pack = exp_mod.export_context_pack(
                self.root, relpaths=[rel]
            )

        for res in (res_art, res_pack):
            with self.subTest(status=res["status"]):
                self.assertEqual(res["status"], "ERROR")
                self.assertNotIn(self.MARKER, str(res["source"]), "raw PII name in source")
                self.assertTrue(str(res["source"]).startswith("export-page-"), res["source"])
                self.assertNotIn(self.MARKER, res["reason"], "PII residue in reason")
                # F2 semantics preserved: root-scrubbed reason, prefix intact
                self.assertIn("cannot read source", res["reason"])
                self.assertIn("<SANITIZED_PATH>", res["reason"])

        # CLI leg: rc != 0 and the emitted report carries the alias, never the raw name
        buf = io.StringIO()
        with mock.patch.object(
            Path, "read_bytes", side_effect=OSError(13, "Permission denied", abs_doc)
        ), redirect_stdout(buf):
            rc = exp_mod.main(
                ["artifact", "--root", str(self.root), "--path", rel, "--json"]
            )
        self.assertEqual(rc, 2)
        self.assertNotIn(self.MARKER, buf.getvalue())
        self.assertIn("export-page-", buf.getvalue())

    def test_binary_branch_aliases_source_pii_and_binary(self) -> None:
        import scripts.export_sanitized as exp_mod

        # adversarial (packet §2): a name that is PII AND binary
        rel = "knowledge/organization/" + self.MARKER + ".bin"
        doc = self.root / rel
        doc.write_bytes(b"\x00\x01\x02\x03opaque fixture binary\x00\xfe\xff")

        res_art = exp_mod.export_artifact(self.root, rel)
        res_pack = exp_mod.export_context_pack(self.root, relpaths=[rel])

        self.assertEqual(res_art["status"], "REFUSED_BINARY")
        self.assertEqual(res_pack["status"], "REFUSED_BINARY")
        for res in (res_art, res_pack):
            with self.subTest(status=res["status"]):
                self.assertNotIn(self.MARKER, str(res["source"]), "raw PII name in source")
                self.assertTrue(str(res["source"]).startswith("export-page-"), res["source"])
                self.assertTrue(str(res["source"]).endswith(".bin"))

    def test_decode_branch_aliases_source(self) -> None:
        import scripts.export_sanitized as exp_mod

        rel, _doc = self._pii_doc()

        # The decode leg is defense-in-depth behind the binary sniff (invalid
        # UTF-8 counts as binary): neutralize the sniff so the invalid bytes
        # reach the decode handler — the F2 model.
        with mock.patch.object(exp_mod, "_is_binary", return_value=False), mock.patch.object(
            Path, "read_bytes", return_value=b"\xff\xfe bad bytes"
        ):
            res_art = exp_mod.export_artifact(self.root, rel)
            res_pack = exp_mod.export_context_pack(
                self.root, relpaths=[rel]
            )

        legs = ((res_art, "cannot decode source as UTF-8"), (res_pack, "cannot decode source"))
        for res, prefix in legs:
            with self.subTest(prefix=prefix):
                self.assertEqual(res["status"], "ERROR")
                self.assertNotIn(self.MARKER, str(res["source"]), "raw PII name in source")
                self.assertTrue(str(res["source"]).startswith("export-page-"), res["source"])
                self.assertIn(prefix, res["reason"])

    def test_not_found_branch_pii_no_regression(self) -> None:
        import scripts.export_sanitized as exp_mod

        rel = "knowledge/organization/" + self.MARKER + "-missing.md"  # never created

        res_art = exp_mod.export_artifact(self.root, rel)
        res_pack = exp_mod.export_context_pack(self.root, relpaths=[rel])

        for res in (res_art, res_pack):
            with self.subTest(status=res["status"]):
                self.assertEqual(res["status"], "ERROR")
                self.assertTrue(str(res["source"]).startswith("export-page-"), res["source"])
                self.assertNotIn(self.MARKER, json.dumps(res))
                self.assertIn("source file not found", res["reason"])

    def test_refused_path_reason_withholds_absolute_path_text(self) -> None:
        # Audit-found (same-class extension, disclosed): Path.relative_to's
        # ValueError embeds the resolved ABSOLUTE path (LOCAL_USER_PATH class)
        # — export responses never echo it.
        import scripts.export_sanitized as exp_mod

        res_art = exp_mod.export_artifact(self.root, "../outside.md")
        res_pack = exp_mod.export_context_pack(self.root, relpaths=["../outside.md"])

        for res in (res_art, res_pack):
            with self.subTest(status=res["status"]):
                self.assertEqual(res["status"], "REFUSED_PATH")
                self.assertIn("invalid source path", res["reason"])
                self.assertNotIn("is not in the subpath", res["reason"])

        # The NUL leg stays diagnosable (our own static text — safe to name)
        res_nul = exp_mod.export_artifact(self.root, "knowledge/\x00bad.md")
        self.assertEqual(res_nul["status"], "REFUSED_PATH")
        self.assertIn("NUL byte", res_nul["reason"])


def _canon_hash(data: bytes) -> str:
    """Contract hash: canonical line endings (CRLF/CR -> LF), then SHA-256."""
    import hashlib

    return hashlib.sha256(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()


def _raw_sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class TestTuneApplyControls(unittest.TestCase):
    """Backlog §7 (packet h-a0ba46f5f762): tighter tune apply controls.

    Contract pins:

    - CLI ``apply`` requires ``--confirm-sha256`` (argparse-enforced,
      fail-closed usage error rc=2 when absent); a supplied confirmation is
      verified by the library against the exact plan bytes it parses
      (mismatch -> ``REFUSED_CONFIRM``, rc=1). Direct library calls without a
      confirmation stay backward compatible (pinned by the Red-Zone e2e in
      ``test_integrity.py``): the CLI is the operator-binding surface.
    - Per-entry ``base_sha256`` (canonical LF-normalized sha256 of the
      pre-image) is verified in pre-flight BEFORE any snapshot/write; any
      drift — or a declared base for a missing file — refuses the whole plan
      as ``REFUSED_TOCTOU`` naming every drifted target.
    - Deployed ``Red-Zone Policy: deny`` refuses apply
      (``REFUSED_RED_POLICY``) unless ``ATTIC_ALLOW_RED_ZONE=1`` is
      explicitly exported; exercising the override is logged (result +
      report carry ``red_zone_override``).
    - Snapshot manifest carries a state machine:
      ``IN_PROGRESS -> APPLIED / ROLLED_BACK``. A crash leaving
      ``IN_PROGRESS`` refuses re-apply honestly (pointing at ``restore``);
      ``restore`` marks ``ROLLED_BACK``.
    """

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _plan(self, plan_id: str, edits: list[dict]) -> Path:
        plan_file = Path(self._tmp.name) / f"plan-{plan_id}.json"
        plan_file.write_text(
            json.dumps({"plan_id": plan_id, "edits": edits}), encoding="utf-8"
        )
        return plan_file

    def _agents_edit(self, tag: str = "# tuned") -> dict:
        orig = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        return {"path": "AGENTS.md", "content": orig + "\n" + tag + "\n"}

    def _set_deny_policy(self) -> None:
        bp = self.root / "policies" / "boundaries.md"
        text = bp.read_text(encoding="utf-8").replace(
            "Red-Zone Policy: ask", "Red-Zone Policy: deny"
        )
        self.assertIn("Red-Zone Policy: deny", text)
        bp.write_text(text, encoding="utf-8")

    def _clean_env(self):
        env = {k: v for k, v in os.environ.items() if k != "ATTIC_ALLOW_RED_ZONE"}
        return mock.patch.dict(os.environ, env, clear=True)

    def _run_main(self, argv: list[str]) -> tuple[int, str, str]:
        import scripts.tune_attic as tune_mod

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = tune_mod.main(argv)
        return rc, out.getvalue(), err.getvalue()

    # -- confirm-sha256 operator binding ----------------------------------

    def test_cli_apply_without_confirm_flag_is_usage_error(self) -> None:
        import scripts.tune_attic as tune_mod

        plan = self._plan("ctl-noconfirm", [self._agents_edit()])
        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(out), redirect_stderr(err):
            tune_mod.main(
                ["apply", "--root", str(self.root), "--plan", str(plan), "--json"]
            )
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--confirm-sha256", err.getvalue() + out.getvalue())
        # Refused fail-closed: nothing was modified.
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)

    def test_cli_apply_confirm_mismatch_refused(self) -> None:
        plan = self._plan("ctl-mismatch", [self._agents_edit()])
        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        rc, out, _err = self._run_main(
            [
                "apply",
                "--root",
                str(self.root),
                "--plan",
                str(plan),
                "--confirm-sha256",
                "0" * 64,
                "--json",
            ]
        )
        self.assertEqual(rc, 1)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "REFUSED_CONFIRM")
        self.assertEqual(payload["plan_sha256"], _raw_sha256(plan))
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        snapshot_manifest = (
            self.root / ".attic" / "reports" / "snapshots" / "ctl-mismatch" / "manifest.json"
        )
        self.assertFalse(snapshot_manifest.exists())

    def test_cli_apply_confirm_match_applies(self) -> None:
        plan = self._plan("ctl-match", [self._agents_edit()])
        rc, out, _err = self._run_main(
            [
                "apply",
                "--root",
                str(self.root),
                "--plan",
                str(plan),
                "--confirm-sha256",
                _raw_sha256(plan),
                "--json",
            ]
        )
        self.assertEqual(rc, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "APPLIED")
        self.assertIn("# tuned", (self.root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_library_confirm_enforced_when_supplied(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        plan_bad = self._plan("lib-bad-confirm", [self._agents_edit()])
        res = apply_tune_plan(self.root, plan_bad, confirm_sha256="f" * 64)
        self.assertEqual(res["status"], "REFUSED_CONFIRM")
        self.assertEqual(res["plan_sha256"], _raw_sha256(plan_bad))

        plan_ok = self._plan("lib-ok-confirm", [self._agents_edit()])
        res_ok = apply_tune_plan(self.root, plan_ok, confirm_sha256=_raw_sha256(plan_ok))
        self.assertEqual(res_ok["status"], "APPLIED")

    def test_library_without_confirm_refuses_fail_closed(self) -> None:
        # s2 library enforcement (Assignment 4): a bare library call now FAILS
        # CLOSED — confirm_sha256 is REQUIRED. The operator binding moved from
        # CLI-only into the library; the Red-Zone e2e pin passes the confirmation
        # (sanctioned pin edit #1) and the CLI has always required --confirm-sha256.
        # Formerly pinned the backward-compatible bare-call-applies contract.
        from scripts.tune_attic import apply_tune_plan

        plan = self._plan("lib-nocompat", [self._agents_edit()])
        res = apply_tune_plan(self.root, plan)
        self.assertEqual(res["status"], "REFUSED_CONFIRM")

    # -- TOCTOU base_sha256 guard ------------------------------------------

    def test_toctou_matching_base_applies(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        orig = (self.root / "AGENTS.md").read_bytes()
        edit = self._agents_edit()
        edit["base_sha256"] = _canon_hash(orig)
        plan = self._plan("toctou-ok", [edit])
        res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "APPLIED")

    def test_toctou_drift_refuses_whole_plan_before_writes(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        orig_gitignore = (self.root / ".gitignore").read_text(encoding="utf-8")
        edit_ok = self._agents_edit()
        edit_ok["base_sha256"] = _canon_hash(orig_agents.encode("utf-8"))
        edit_stale = {
            "path": ".gitignore",
            "content": orig_gitignore + "\n# tuned\n",
            "base_sha256": _canon_hash(b"stale pre-image\n"),
        }
        plan = self._plan("toctou-drift", [edit_ok, edit_stale])
        res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "REFUSED_TOCTOU")
        self.assertEqual(res["drifted_paths"], [".gitignore"])
        # Fail-closed: no partial writes, no snapshot, nothing named drifted touched.
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8"), orig_gitignore)
        self.assertFalse(
            (self.root / ".attic" / "reports" / "snapshots" / "toctou-drift").exists()
        )

    def test_toctou_detects_mid_flight_mutation(self) -> None:
        # True TOCTOU: both bases correct at plan time, one target mutated
        # between plan authoring and apply -> that target refused.
        from scripts.tune_attic import apply_tune_plan

        agents_edit = self._agents_edit()
        agents_edit["base_sha256"] = _canon_hash(
            (self.root / "AGENTS.md").read_bytes()
        )
        git_edit = {
            "path": ".gitignore",
            "content": (self.root / ".gitignore").read_text(encoding="utf-8") + "\n# t\n",
            "base_sha256": _canon_hash((self.root / ".gitignore").read_bytes()),
        }
        plan = self._plan("toctou-midflight", [agents_edit, git_edit])
        confirm = _raw_sha256(plan)
        (self.root / "AGENTS.md").write_text(
            (self.root / "AGENTS.md").read_text(encoding="utf-8") + "\n# raced\n",
            encoding="utf-8",
        )
        res = apply_tune_plan(self.root, plan, confirm_sha256=confirm)
        self.assertEqual(res["status"], "REFUSED_TOCTOU")
        self.assertEqual(res["drifted_paths"], ["AGENTS.md"])
        # The second (non-drifted) target was NOT applied.
        self.assertNotIn("# t", (self.root / ".gitignore").read_text(encoding="utf-8"))

    def test_toctou_missing_file_with_declared_base_refused(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        orig = (self.root / "AGENTS.md").read_bytes()
        edit = self._agents_edit()
        edit["base_sha256"] = _canon_hash(orig)
        plan = self._plan("toctou-missing", [edit])
        (self.root / "AGENTS.md").unlink()
        res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "REFUSED_TOCTOU")
        self.assertEqual(res["drifted_paths"], ["AGENTS.md"])

    def test_toctou_invalid_hex_is_plan_error(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        edit = self._agents_edit()
        edit["base_sha256"] = "XYZ"
        plan = self._plan("toctou-badhex", [edit])
        res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "ERROR")

    # -- Red-Zone Policy deny gate ------------------------------------------

    def test_deny_policy_refuses_without_override(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        self._set_deny_policy()
        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        plan = self._plan("deny-nooverride", [self._agents_edit()])
        with self._clean_env():
            res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "REFUSED_RED_POLICY")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        self.assertFalse(
            (self.root / ".attic" / "reports" / "snapshots" / "deny-nooverride").exists()
        )

    def test_deny_policy_override_env_allows_and_logs(self) -> None:
        from scripts.tune_attic import apply_tune_plan

        self._set_deny_policy()
        plan = self._plan("deny-override", [self._agents_edit()])
        env = dict(os.environ)
        env["ATTIC_ALLOW_RED_ZONE"] = "1"
        with mock.patch.dict(os.environ, env, clear=True):
            res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "APPLIED")
        self.assertTrue(res.get("red_zone_override"))
        report = self.root / str(res["report_path"])
        report_data = json.loads(report.read_text(encoding="utf-8"))
        self.assertTrue(report_data["red_zone_override"])

    # -- manifest state machine + crash recovery ----------------------------

    def test_manifest_state_applied_then_restore_marks_rolled_back(self) -> None:
        from scripts.tune_attic import apply_tune_plan, restore_tune_plan

        plan = self._plan("state-flow", [self._agents_edit()])
        res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(res["status"], "APPLIED")
        manifest = json.loads(
            (
                self.root
                / ".attic"
                / "reports"
                / "snapshots"
                / "state-flow"
                / "manifest.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["state"], "APPLIED")

        restored = restore_tune_plan(self.root, plan)
        self.assertEqual(restored["status"], "RESTORED")
        manifest_after = json.loads(
            (
                self.root
                / ".attic"
                / "reports"
                / "snapshots"
                / "state-flow"
                / "manifest.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest_after["state"], "ROLLED_BACK")

    def test_crash_between_states_leaves_in_progress_and_recovery(self) -> None:
        import scripts.tune_attic as tune_mod
        from scripts.tune_attic import apply_tune_plan, restore_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        plan = self._plan("crash-state", [self._agents_edit()])
        manifest_path = (
            self.root / ".attic" / "reports" / "snapshots" / "crash-state" / "manifest.json"
        )

        real_write = tune_mod.atomic_write_text

        def _crash_on_target(path: Path, text: str) -> None:
            if Path(path).name == "AGENTS.md":
                # BaseException family: escapes the write-error rollback and
                # simulates abrupt termination mid-apply.
                raise KeyboardInterrupt("simulated crash")
            real_write(path, text)

        with mock.patch.object(tune_mod, "atomic_write_text", side_effect=_crash_on_target):
            with self.assertRaises(KeyboardInterrupt):
                apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))

        # Crash legibility: the manifest says IN_PROGRESS.
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "IN_PROGRESS")

        # Re-apply refuses honestly and points at the recovery path.
        second = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))
        self.assertEqual(second["status"], "REFUSED_EXISTS")
        self.assertEqual(second["manifest_state"], "IN_PROGRESS")
        self.assertIn("restore", str(second.get("reason", "")).lower())

        # Recovery: restore returns the workspace to pre-apply bytes and
        # marks the manifest ROLLED_BACK.
        restored = restore_tune_plan(self.root, plan)
        self.assertEqual(restored["status"], "RESTORED")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        manifest_final = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest_final["state"], "ROLLED_BACK")

    def test_rollback_marks_manifest_rolled_back(self) -> None:
        import scripts.tune_attic as tune_mod
        from scripts.tune_attic import apply_tune_plan

        orig_agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        plan = self._plan(
            "rollback-state",
            [
                self._agents_edit(),
                {
                    "path": ".gitignore",
                    "content": (self.root / ".gitignore").read_text(encoding="utf-8") + "\n# t\n",
                },
            ],
        )
        real_write = tune_mod.atomic_write_text

        def _fail_second_target(path: Path, text: str) -> None:
            if Path(path).name == ".gitignore":
                raise OSError("simulated disk full")
            real_write(path, text)

        with mock.patch.object(tune_mod, "atomic_write_text", side_effect=_fail_second_target):
            res = apply_tune_plan(self.root, plan, confirm_sha256=_raw_sha256(plan))

        self.assertEqual(res["status"], "ROLLED_BACK")
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)
        manifest = json.loads(
            (
                self.root / ".attic" / "reports" / "snapshots" / "rollback-state" / "manifest.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["state"], "ROLLED_BACK")
        self.assertEqual(manifest.get("failed_path"), ".gitignore")


class TestPushPolicyGate(unittest.TestCase):
    """v1.2 §D (s4, packet h-d6812b999686): ``policies/access.md``
    ``push_policy`` + the push-gate primitive (deliverable 5 — the s6 skill
    orchestrates, s4 delivers the engine-side check). ``push_policy:
    disabled`` is the shipped default (annotation +: push is OPTIONAL in
    initialized attic workspaces); enabling it is an explicit operator
    instruction (a manual Red-Zone policy edit); ``git_remote_policy`` hook
    guards are UNCHANGED and layer on top of the push gate."""

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="pushgate-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.root = Path(tmp) / "attic"
        res = init_workspace(self.root, harness="codex")
        self.assertEqual(res["status"], "OK", res)

    def _policy_path(self) -> Path:
        return self.root / "policies" / "access.md"

    def _rewrite_frontmatter_field(self, field: str, value: str) -> None:
        text = self._policy_path().read_text(encoding="utf-8").replace("\r\n", "\n")
        out = [
            f"{field}: {value}" if line.startswith(field + ":") else line
            for line in text.split("\n")
        ]
        self._policy_path().write_text("\n".join(out), encoding="utf-8")

    def _run_check_access(self, argv: list[str]) -> tuple[int, dict]:
        from scripts.check_access import main

        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(argv)
        except SystemExit as exc:  # argparse-level failures surface as codes
            rc = exc.code if isinstance(exc.code, int) else 2
        payload = json.loads(out.getvalue()) if out.getvalue().strip() else {}
        return rc, payload

    def test_fresh_attic_ships_push_disabled_and_no_remote(self):
        # Deliverable 4 pin: no-remote-by-default — init never creates a git
        # repo or remote (characterization pin, guard-green by design).
        from scripts.check_access import parse_access_policy

        policy = parse_access_policy(self._policy_path())
        self.assertIsNone(policy.parse_error)
        self.assertEqual(policy.push_policy, "disabled")
        self.assertEqual(policy.git_remote_policy, "forbid")
        self.assertFalse((self.root / ".git").exists(), "init must never configure a remote")
        self.assertIn(
            "push_policy: disabled",
            self._policy_path().read_text(encoding="utf-8"),
        )

    def test_both_profiles_carry_push_disabled(self):
        from scripts.check_access import get_access_profile

        for name in ("corp-strict", "corp-managed"):
            with self.subTest(profile=name):
                self.assertEqual(get_access_profile(name)["push_policy"], "disabled")

    def test_push_gate_cli_matrix(self):
        def run_push_gate() -> tuple[int, dict]:
            return self._run_check_access(
                ["--root", str(self.root), "--push-gate", "--json"]
            )

        # disabled + forbid -> deny; the reason names the explicit path.
        rc, payload = run_push_gate()
        self.assertEqual(rc, 1)
        self.assertEqual(payload["decision"], "deny")
        self.assertIn("push_policy", payload["reason"])
        self.assertEqual(payload["push_policy"], "disabled")
        self.assertEqual(payload["git_remote_policy"], "forbid")

        # enabled + forbid -> still deny (git_remote_policy layers on top).
        self._rewrite_frontmatter_field("push_policy", "enabled")
        rc, payload = run_push_gate()
        self.assertEqual(rc, 1)
        self.assertIn("git_remote_policy", payload["reason"])

        # enabled + allowlist -> allow (remote governance moves to the list).
        text = self._policy_path().read_text(encoding="utf-8").replace("\r\n", "\n")
        text = text.replace("git_remote_policy: forbid", "git_remote_policy: allowlist")
        remote = "git" + "@hive.example." + "internal:team/hive-attic.git"
        text = text.replace("allowed_git_remotes: []", f'allowed_git_remotes: ["{remote}"]')
        self._policy_path().write_text(text, encoding="utf-8")
        rc, payload = run_push_gate()
        self.assertEqual(rc, 0, payload)
        self.assertEqual(payload["decision"], "allow")
        self.assertEqual(payload["push_policy"], "enabled")
        self.assertEqual(payload["allowed_git_remotes"], [remote])

        # invalid push_policy -> parse fails closed (rc=2 deny).
        self._rewrite_frontmatter_field("push_policy", "maybe")
        rc, payload = run_push_gate()
        self.assertEqual(rc, 2)
        self.assertEqual(payload["decision"], "deny")
        self.assertIn("push_policy", payload["parse_error"])

    def test_legacy_policy_without_push_policy_defaults_disabled(self):
        # Backward compatibility: pre-s4 attics stay valid; absent push_policy
        # resolves to the fail-closed default (disabled).
        from scripts.check_access import main, parse_access_policy

        legacy = self.root / "policies" / "access.md"
        legacy.write_text(
            "---\n"
            'allowed_harnesses: ["zcode"]\n'
            'allowed_models: ["local/*"]\n'
            "unknown_model_policy: deny\n"
            "git_remote_policy: forbid\n"
            "allowed_git_remotes: []\n"
            "---\n"
            "# Legacy access page (pre-s4)\n",
            encoding="utf-8",
        )
        policy = parse_access_policy(legacy)
        self.assertIsNone(policy.parse_error)
        self.assertEqual(policy.push_policy, "disabled")
        rc, payload = self._run_check_access(
            ["--policy", str(legacy), "--push-gate", "--json"]
        )
        self.assertEqual(rc, 1)
        self.assertEqual(payload["decision"], "deny")


class TestHivePushExportInterplay(unittest.TestCase):
    """Export/push interplay (packet deliverable 7 surface): export REDACTS
    for external bundles; hive-push is a REFUSING filter over the pushed set.
    A redacted artifact passes the push filter; raw business content passes
    the push filter while portable-export blocks it (posture contrast)."""

    def _run_privacy(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"), *args],
            capture_output=True,
            text=True,
        )

    def test_redacted_export_artifact_passes_hive_push_filter(self):
        from scripts._privacy import redact

        biz = (
            "DC dc01." + "corp." + "local at 10." + "20.30.40 share "
            + "\\\\" + "filesrv01\\it\\scripts\n"
        )
        redacted, findings = redact(biz, profile="portable-export")
        self.assertTrue(findings, "export redacts business context")
        # Split-concatenation discipline: even assertion literals never form
        # contiguous matchable infra forms (the product gate scans this file).
        self.assertNotIn("10.20.30." + "40", redacted)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bundle_page.md"
            p.write_text(redacted, encoding="utf-8")
            proc = self._run_privacy("--profile", "hive-push", "--path", str(p), "--json")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "CLEAN")

    def test_raw_business_file_clean_under_push_blocks_under_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "infra.md"
            p.write_text("DC dc01." + "corp." + "local at 10." + "20.30.40\n", encoding="utf-8")
            push = self._run_privacy("--profile", "hive-push", "--path", str(p), "--json")
            self.assertEqual(push.returncode, 0, push.stdout + push.stderr)
            self.assertEqual(json.loads(push.stdout)["status"], "CLEAN")
            export = self._run_privacy("--profile", "portable-export", "--path", str(p), "--json")
            self.assertEqual(export.returncode, 1)
            self.assertEqual(json.loads(export.stdout)["status"], "BLOCK")


# ---------------------------------------------------------------------------
# C2/H2 PHASE-2 (adjudicated packets h-6fab0e423f69 + Reading C ratification
# h-dda7583e5e06): the F6 extensions to the B2/U2 migrate family — (1)
# prefix-assignment (idempotent prepend, stamp-declared codes, identity-
# gated per the ratified rule), (2) provenance-backfill (book-level comment
# + header-upgrade live+archives, R8 UTC-ISO stamps), (3) AGENTS.md
# section-merge (union/append, NEVER replaces; declared-intents exercised),
# (4) identity-page deployment (create-if-missing via the pref_ledger gate,
# NEVER overwrites). PIN HOME (disclosed): migration-family extensions live
# HERE; the battery stays 12 modules. Synthetic identity fixtures only.
# ---------------------------------------------------------------------------

C2_CODE = "A4F0"  # sha256("inst-alpha-01")[:4].upper() — pinned derivation vector
C2_CODE_BETA = "1879"  # sha256("fixture-install-beta")[:4].upper()

C2_HDR6 = (
    "| ID | Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)
C2_HDR9 = (
    "| ID | Date | Category | Target | Problem | Verified Solution "
    "| Created By | Subject | Derived From |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
)
C2_TITLE = "# Verified Solutions\n\n"


class TestUpdateMigrationC2Surface(unittest.TestCase):
    """C2 content-level migration extensions on the EXISTING B2/U2 machinery
    (plan-hash binding, staleness refusal, manifest, per-book discipline) —
    no new CLI family (R7)."""

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.src_repo = _build_temp_source_repo(self.base)
        self.target = self.base / "attic"
        init_workspace(self.target, harness="codex", source_repo=self.src_repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers --

    def _plan(self, **kwargs) -> dict:
        from scripts.update_attic import migrate_plan

        return migrate_plan(self.target, self.src_repo, **kwargs)

    def _apply(self, res: dict, name: str = "plan.json", confirm: bool = False):
        # confirm (ADJUDICATION #3, chain-confirm inheritance): explicit
        # permissive fixture consent for the failing bare calls (s3 doctrine:
        # permissive fixtures write explicitly); the default keeps every
        # other caller byte-identical.
        from scripts.update_attic import migrate_apply

        plan_path = self.base / name
        plan_path.write_text(json.dumps(res), encoding="utf-8")
        return migrate_apply(self.target, self.src_repo, plan_path, confirm=confirm)

    def _actions(self, plan: dict, kind: str | None = None) -> list[dict]:
        return [
            a for a in plan.get("actions", [])
            if kind is None or a.get("action") == kind
        ]

    def _snapshot(self) -> dict:
        snap: dict[str, object] = {}
        for p in sorted(self.target.rglob("*")):
            rel = p.relative_to(self.target).as_posix()
            snap[rel] = p.read_bytes() if p.is_file() else ("dir",)
        return snap

    def _write_identity(self) -> None:
        (self.target / "personalization" / "identity.md").write_text(
            "---\n"
            "kind: personalization\n"
            "last_verified: 2026-12-20\n"
            "---\n"
            "# Instance Identity — LOCAL ONLY (never leaves this workspace)\n"
            "\n"
            f"- installation_identity: inst-alpha-01\n"
            f"- instance_code: {C2_CODE}\n"
            "- status: active\n",
            encoding="utf-8",
        )

    def _write_old_book(self) -> None:
        """Pre-C2 shape: 6-column live book with bare rows + archive history."""
        (self.target / "experience" / "solutions.md").write_text(
            C2_TITLE + C2_HDR6
            + "| SOL-0002 | 2026-12-05 | [c1] | t2 | s2 | o2 |\n"
            + "| SOL-0003 | 2026-12-06 | [c2] | t3 | s3 | o3 |\n"
            + "| SOL-0004 | 2026-12-07 | [c3] | t4 | s4 | o4 |\n",
            encoding="utf-8",
        )
        arch_dir = self.target / "archive" / "experience"
        arch_dir.mkdir(parents=True, exist_ok=True)
        (arch_dir / "solutions_202611.md").write_text(
            C2_TITLE + C2_HDR6
            + "| SOL-0001 | 2026-11-01 | [old] | t1 | s1 | o1 |\n",
            encoding="utf-8",
        )

    # -- extension 4: identity-page deployment (create-if-missing) --

    def test_c2_identity_deploy_create_if_missing_never_overwrites(self) -> None:
        plan = self._plan()
        self.assertEqual(plan["status"], "PLANNED")
        deploy = self._actions(plan, "identity-deploy")
        self.assertEqual(len(deploy), 1)
        self.assertEqual(deploy[0]["path"], "personalization/identity.md")
        self.assertIn("installation_identity", deploy[0]["content"])
        self.assertEqual(len(deploy[0]["source_sha256"]), 64)
        out = self._apply(plan, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        page = self.target / "personalization" / "identity.md"
        self.assertTrue(page.is_file())
        text = page.read_text(encoding="utf-8")
        # The scaffold rides the pref_ledger gate: frontmatter convention +
        # the LOCAL ONLY warning + an operator-fillable identity field.
        self.assertIn("kind: personalization", text)
        self.assertIn("LOCAL ONLY", text)
        self.assertIn("- installation_identity:", text)
        # NEVER overwrites: operator-configured content survives; no further
        # deploy action is ever planned for an existing page.
        custom = text.replace(
            "- installation_identity:", "- installation_identity: inst-alpha-01"
        ).replace("- instance_code:", f"- instance_code: {C2_CODE}")
        page.write_text(custom, encoding="utf-8")
        plan2 = self._plan()
        self.assertEqual(self._actions(plan2, "identity-deploy"), [])
        self._apply(plan2, name="plan2.json")
        self.assertEqual(page.read_text(encoding="utf-8"), custom)

    # -- extension 1: prefix-assignment (idempotent prepend) --

    def test_c2_prefix_assign_prepends_stamp_codes_idempotently(self) -> None:
        self._write_identity()
        row_local = ("| SOL-0042 | 2026-12-01 | [net] | ws-01 | P1 | S1 "
                     f"| {C2_CODE}:agent | subj-1 |  |\n")
        row_foreign = ("| SOL-0043 | 2026-12-02 | [net] | ws-02 | P2 | S2 "
                       f"| {C2_CODE_BETA}:agent | subj-2 |  |\n")
        row_unstamped = "| SOL-0044 | 2026-12-03 | [net] | ws-03 | P3 | S3 |  |  |  |\n"
        row_malformed = "| SOL-0045 | 2026-12-04 | [net] | ws-04 | P4 | S4 | nocode:agent | s4 |  |\n"
        (self.target / "experience" / "solutions.md").write_text(
            C2_TITLE + C2_HDR9 + row_local + row_foreign + row_unstamped + row_malformed,
            encoding="utf-8",
        )
        plan = self._plan()
        pa = self._actions(plan, "prefix-assign")
        self.assertEqual(len(pa), 1)
        self.assertEqual(pa[0]["path"], "experience/solutions.md")
        # The record's OWN stamp declares the code — foreign stamps are
        # prepended with THEIR code (stamps travel; never re-coded locally).
        self.assertEqual(
            [r["to"] for r in pa[0]["rows"]],
            [f"{C2_CODE}-SOL-0042", f"{C2_CODE_BETA}-SOL-0043"],
        )
        out = self._apply(plan)
        self.assertEqual(out["status"], "MIGRATED")
        text = (self.target / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(f"| {C2_CODE}-SOL-0042 |", text)
        self.assertIn(f"| {C2_CODE_BETA}-SOL-0043 |", text)
        # No retroactive authorship: unstamped and malformed-stamp rows stay bare.
        self.assertIn("| SOL-0044 |", text)
        self.assertIn("| SOL-0045 |", text)
        self.assertNotIn(f"| {C2_CODE}-SOL-0044 |", text)
        # Idempotent: a re-run plans NO prefix-assignment (re-run = recovery).
        plan2 = self._plan()
        self.assertEqual(self._actions(plan2, "prefix-assign"), [])
        self._apply(plan2, name="plan2.json")
        text2 = (self.target / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(f"| {C2_CODE}-SOL-0042 |", text2)  # no churn on re-run
        self.assertNotIn("| SOL-0042 |", text2)

    def test_c2_prefix_assign_refused_without_identity_page(self) -> None:
        # The ratified rule: prefix-assignment is a CODE-path operation — it
        # refuses (skip + explicit reason, zero prefix mutations) without a
        # configured, derivation-verified identity page.
        row_local = ("| SOL-0042 | 2026-12-01 | [net] | ws-01 | P1 | S1 "
                     f"| {C2_CODE}:agent | subj-1 |  |\n")
        (self.target / "experience" / "solutions.md").write_text(
            C2_TITLE + C2_HDR9 + row_local, encoding="utf-8"
        )
        plan = self._plan()
        self.assertEqual(self._actions(plan, "prefix-assign"), [])
        skips = [s for s in plan.get("skipped", []) if s.get("action") == "prefix-assign"]
        self.assertEqual(len(skips), 1)
        self.assertIn("IDENTITY_UNRESOLVED", json.dumps(skips[0]))
        out = self._apply(plan, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")  # the REST of the migration runs
        text = (self.target / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(row_local, text)  # the stamped-bare row stays untouched
        self.assertNotIn(f"| {C2_CODE}-SOL-0042 |", text)

    # -- extension 2: provenance-backfill (F4 book-level comment) --

    def test_c2_provenance_backfill_planned_applied_r8_and_idempotent(self) -> None:
        self._write_identity()
        self._write_old_book()
        plan = self._plan()
        prov = self._actions(plan, "provenance-backfill")
        self.assertEqual(len(prov), 1)
        act = prov[0]
        self.assertEqual(act["path"], "experience/solutions.md")
        self.assertIn("SOL-0001..SOL-0004", json.dumps(act))  # range spans archives
        hu = act["header_upgrade"]
        self.assertEqual(hu["from"], 6)
        self.assertEqual(hu["to"], 9)
        self.assertIn("experience/solutions.md", hu["files"])
        self.assertIn("archive/experience/solutions_202611.md", hu["files"])
        out = self._apply(plan)
        self.assertEqual(out["status"], "MIGRATED")
        live = (self.target / "experience" / "solutions.md").read_text(encoding="utf-8")
        arch = (self.target / "archive" / "experience" / "solutions_202611.md").read_text(
            encoding="utf-8"
        )
        # F4: once per book; travels in-file; «происхождение неизвестно».
        self.assertEqual(live.count("attic-provenance:"), 1)
        self.assertIn("SOL-0001..SOL-0004", live)
        self.assertIn("unknown authorship", live)
        # R8: the new timestamp field renders UTC ISO-8601.
        self.assertRegex(live, r"recorded \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
        # R3: header-upgrade reaches live books AND archives.
        self.assertIn("| Created By | Subject | Derived From |", live)
        self.assertIn("| Created By | Subject | Derived From |", arch)
        # P5: bare ID rows byte-verbatim through the backfill.
        self.assertIn("| SOL-0002 | 2026-12-05 | [c1] | t2 | s2 | o2 |", live)
        self.assertIn("| SOL-0001 | 2026-11-01 | [old] | t1 | s1 | o1 |", arch)
        # Idempotent: re-run plans nothing (marker present).
        plan2 = self._plan()
        self.assertEqual(self._actions(plan2, "provenance-backfill"), [])
        self.assertEqual(plan2["status"], "UP_TO_DATE")

    # -- extension 3: AGENTS.md section-merge (content-level) --

    def test_c2_agents_section_merge_appends_never_replaces(self) -> None:
        agents_path = self.target / "AGENTS.md"
        original = agents_path.read_text(encoding="utf-8")
        user_line = "\nUSER-LOCAL-RULE: my custom policy stays byte-intact\n"
        agents_path.write_text(original + user_line, encoding="utf-8")
        # Declared-intents protection exercised in the SAME run: a component
        # declared intentionally-absent is skipped (never recreated), while
        # the AGENTS.md merge still appends without replacing local content.
        (self.target / "tasks" / "user.md").unlink()
        (self.target / "policies" / "migration-intent.json").write_text(
            json.dumps({"components": {"tasks/user.md": "intentionally-absent"}}),
            encoding="utf-8",
        )
        plan = self._plan()
        merge = self._actions(plan, "agents-section-merge")
        self.assertEqual(len(merge), 1)
        self.assertEqual(merge[0]["path"], "AGENTS.md")
        self.assertIn("<!-- attic-instance-identity:v1 -->", merge[0]["content"])
        self.assertIn("personalization/identity.md", merge[0]["content"])
        self.assertIn("tasks/user.md", {s["path"] for s in plan.get("skipped", [])})
        out = self._apply(plan, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        # Declared skip honored: the component is NOT recreated.
        self.assertFalse((self.target / "tasks" / "user.md").exists())
        text = agents_path.read_text(encoding="utf-8")
        # The merge NEVER replaces individual rules/policies/local content.
        self.assertIn("USER-LOCAL-RULE: my custom policy stays byte-intact", text)
        self.assertTrue(text.startswith(original.rstrip("\n")) or original.strip() in text)
        self.assertEqual(text.count("<!-- attic-instance-identity:v1 -->"), 1)
        self.assertIn("Instance Identity", text)
        # Union idempotence: a re-run never duplicates the section.
        plan2 = self._plan()
        self.assertEqual(self._actions(plan2, "agents-section-merge"), [])
        self._apply(plan2, name="plan2.json")
        self.assertEqual(agents_path.read_text(encoding="utf-8"), text)

    # -- plan-hash/staleness discipline over CONTENT actions --

    def test_c2_content_drift_between_plan_and_apply_refuses_stale(self) -> None:
        self._write_identity()
        self._write_old_book()
        plan = self._plan()
        self.assertTrue(self._actions(plan, "provenance-backfill"))
        # Content drift after the plan: a new bare row lands in the book.
        sol = self.target / "experience" / "solutions.md"
        sol.write_text(
            sol.read_text(encoding="utf-8")
            + "| SOL-0005 | 2026-12-08 | [c] | t | s | o |\n",
            encoding="utf-8",
        )
        before = self._snapshot()
        out = self._apply(plan)
        self.assertEqual(out["status"], "REFUSED_STALE_PLAN")
        self.assertEqual(self._snapshot(), before)  # zero mutations

    # -- full mixed content run (demo leg-5 surface) --

    def test_c2_full_content_run_over_old_book_preview_and_apply(self) -> None:
        self._write_old_book()  # no identity page → deployment is planned
        before = self._snapshot()
        plan = self._plan()
        kinds = {a["action"] for a in plan["actions"]}
        self.assertEqual(
            kinds, {"identity-deploy", "provenance-backfill", "agents-section-merge"}
        )
        # Dry-run previews carry the content (leg-5 surface).
        prov = self._actions(plan, "provenance-backfill")[0]
        self.assertIn("SOL-0001..SOL-0004", json.dumps(prov))
        self.assertIn("header_upgrade", prov)
        deploy = self._actions(plan, "identity-deploy")[0]
        self.assertIn("installation_identity", deploy["content"])
        merge = self._actions(plan, "agents-section-merge")[0]
        self.assertIn("<!-- attic-instance-identity:v1 -->", merge["content"])
        # The dry-run leg mutates NOTHING (read-only surface).
        self.assertEqual(self._snapshot(), before)
        out = self._apply(plan, confirm=True)
        self.assertEqual(out["status"], "MIGRATED")
        self.assertTrue((self.target / "personalization" / "identity.md").is_file())
        live = (self.target / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn("attic-provenance:", live)
        self.assertIn("| Created By | Subject | Derived From |", live)
        self.assertEqual(
            (self.target / "AGENTS.md").read_text(encoding="utf-8").count(
                "<!-- attic-instance-identity:v1 -->"
            ),
            1,
        )
        # Re-run = recovery: nothing left to do.
        self.assertEqual(self._plan()["status"], "UP_TO_DATE")


# ---------------------------------------------------------------------------
# D2/R2 PHASE-2 (adjudicated packet h-c21f0e2eb3b5, H3 / seed 1): the promote
# gate's empty guard covers the PYTHON branch (the L402 elif hole) — an empty
# or whitespace-only .py draft can NEVER reach confirmed-usable again; the
# existing refusal lanes (binary/syntax/privacy) stay unchanged.
# ---------------------------------------------------------------------------

class TestPromoteGateRealState(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _promote(self, name: str, content) -> dict:
        from scripts.curate_inbox import promote_draft

        draft = self.root / "tools" / "drafts" / name
        draft.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            draft.write_bytes(content)
        else:
            draft.write_text(content, encoding="utf-8")
        return promote_draft(
            self.root, f"tools/drafts/{name}", target_name=name, purpose="Probe tool"
        )

    def test_empty_python_draft_is_refused(self) -> None:
        res = self._promote("empty_tool.py", "")
        self.assertEqual(res["status"], "REFUSED_SYNTAX")
        self.assertIn("empty", res["reason"])
        self.assertFalse((self.root / "tools" / "scripts" / "empty_tool.py").exists())
        self.assertFalse((self.root / "tools" / "scripts" / "empty_tool.meta.json").exists())
        catalog = self.root / "tools" / "catalog.md"
        if catalog.is_file():
            self.assertNotIn("empty_tool", catalog.read_text(encoding="utf-8"))

    def test_whitespace_only_python_draft_is_refused(self) -> None:
        res = self._promote("ws_tool.py", "   \n\n\t\n")
        self.assertEqual(res["status"], "REFUSED_SYNTAX")
        self.assertIn("empty", res["reason"])
        self.assertFalse((self.root / "tools" / "scripts" / "ws_tool.py").exists())

    def test_binary_adjacent_draft_refusal_unchanged(self) -> None:
        res = self._promote("bin_tool.py", b"\x00\x01\x02binary-adjacent")
        self.assertEqual(res["status"], "REFUSED_SYNTAX")
        self.assertIn("binary", res["reason"])

    def test_valid_python_draft_still_promotes_with_verified_card(self) -> None:
        res = self._promote("ok_tool.py", '"""Ok tool."""\nprint("ok")\n')
        self.assertEqual(res["status"], "PROMOTED")
        card = json.loads(
            (self.root / "tools" / "scripts" / "ok_tool.meta.json").read_text(encoding="utf-8")
        )
        self.assertEqual(card["status"], "verified")


class TestWritePolicyLibraryEnforcementA4(unittest.TestCase):
    """Assignment 4 (library enforcement; packet h-a4a3426c8e96 / A1 h-5254293b255a).

    s4 library mutator gates are FAIL-CLOSED: a bare library call (no confirm,
    no env) under an ACTIVE deny ``policies/work.md`` is REFUSED before any
    mutation; an authorized posture passes and carries the write-log fragment.
    s2 (apply_tune_plan confirm binding) is pinned by
    ``test_library_without_confirm_refuses_fail_closed`` in TestTuneApplyControls.
    Rides this existing module — the battery stays 12.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        from scripts.init_attic import init_workspace

        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_promote_draft_bare_refused_under_deny(self) -> None:
        from scripts.curate_inbox import promote_draft

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = promote_draft(
                self.root, "tools/drafts/x.py", target_name="x.py", purpose="p"
            )
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_apply_update_bare_refused_under_deny(self) -> None:
        from scripts.update_attic import apply_update

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = apply_update(self.root, self.root)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_migrate_apply_bare_refused_under_deny(self) -> None:
        from scripts.update_attic import migrate_apply

        absent = Path(self._tmp.name) / "absent-plan.json"
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = migrate_apply(self.root, self.root, absent)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    # ---- A16 (wave 6, operator ruling (a)): archive_item joins the s4 gate ----
    # family. JC-5-shape library enforcement: the bare refusal precedes ANY
    # path resolution, read, or mutation (zero-mutation leg below); confirm
    # carries the authorization (env deliberately empty); the CLI leg gates +
    # passes confirm through (two-layer, the promote branch precedent).

    def test_archive_item_bare_refused_under_deny(self) -> None:
        from scripts.curate_inbox import archive_item

        src = self.root / "inbox" / "dump.txt"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("# dump\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = archive_item(self.root, "inbox/dump.txt")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertTrue(src.is_file(), "refusal must leave the source untouched")
        # zero-mutation leg: no copy of the source reached the archive (the
        # archive/ dirs are template-scaffolded — presence proves nothing).
        arch_dir = self.root / "archive" / "inbox"
        dumped = list(arch_dir.glob("*dump*")) if arch_dir.is_dir() else []
        self.assertEqual(dumped, [], "refusal must perform zero mutations")

    def test_archive_item_authorized_leg_under_deny(self) -> None:
        # confirm=True carries the authorization (env deliberately empty):
        # the move succeeds and carries the write-log fragment.
        from scripts.curate_inbox import archive_item

        src = self.root / "inbox" / "dump2.txt"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("# dump2\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = archive_item(self.root, "inbox/dump2.txt", confirm=True)
        self.assertEqual(res["status"], "ARCHIVED", res)
        self.assertFalse(src.exists())
        self.assertTrue((self.root / "archive" / "inbox").is_dir())
        self.assertEqual(res.get("write_authorization"), "flag")

    def test_archive_cli_refusal_and_passthrough_under_deny(self) -> None:
        # CLI legs (two-layer): bare archive -> refusal rc=1 + zero mutations;
        # --confirm-write passes the gate through to the library (rc=0).
        import scripts.curate_inbox as curate_mod

        src = self.root / "inbox" / "dump3.txt"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("# dump3\n", encoding="utf-8")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out), redirect_stderr(err):
                rc = curate_mod.main(
                    [
                        "archive", "--root", str(self.root),
                        "--path", "inbox/dump3.txt", "--json",
                    ]
                )
        self.assertEqual(rc, 1, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["status"], "REFUSED_WRITE_POLICY")
        self.assertTrue(src.is_file(), "CLI refusal must leave the source untouched")

        out2, err2 = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = curate_mod.main(
                    [
                        "archive", "--root", str(self.root),
                        "--path", "inbox/dump3.txt", "--confirm-write", "--json",
                    ]
                )
        self.assertEqual(rc2, 0, err2.getvalue())
        self.assertEqual(json.loads(out2.getvalue())["status"], "ARCHIVED")

    def test_archive_gate_inactive_allows_bare_call(self) -> None:
        # Adversarial boundary: with NO work.md the gate is inactive — a bare
        # archive call is allowed and carries no write-log fragment.
        from scripts.curate_inbox import archive_item

        (self.root / "policies" / "work.md").unlink()
        src = self.root / "inbox" / "dump4.txt"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("# dump4\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = archive_item(self.root, "inbox/dump4.txt")
        self.assertEqual(res["status"], "ARCHIVED", res)
        self.assertNotIn("write_authorization", res)

    # ---- A16 (wave 6, operator ruling (a)): the update_attic restore pair ----
    # joins the s4 gate family. The RED contract is the DEMONSTRATED bypass
    # shape from the probe inventory: valid synthetic journal/manifest fixtures
    # mutated under deny (RESTORED bare). JC-5-shape: the refusal precedes any
    # journal/manifest read or mutation; confirm carries the authorization.

    def _tree_snapshot(self) -> dict[str, str]:
        return {
            str(p.relative_to(self.root)): p.read_text(encoding="utf-8")
            for p in sorted(self.root.rglob("*"))
            if p.is_file()
        }

    def test_restore_update_bare_refused_under_deny(self) -> None:
        # Gate-first ordering: the refusal precedes the journal read (an
        # ERROR journal-not-found would prove validation ran ungated first).
        from scripts.update_attic import restore_update

        absent = Path(self._tmp.name) / "no-such-journal.json"
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = restore_update(self.root, absent)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_restore_update_valid_journal_bypass_pinned(self) -> None:
        from scripts.update_attic import restore_update

        snap_dir = self.root / ".attic" / "reports" / "update-snapshots" / "synthetic"
        snap_dir.mkdir(parents=True, exist_ok=True)
        (snap_dir / "before.py").write_text(
            "# before\nPROBE = 'before'\n", encoding="utf-8"
        )
        managed = self.root / ".attic" / "scripts" / "probe-restore.py"
        managed.parent.mkdir(parents=True, exist_ok=True)
        managed.write_text("# current\nPROBE = 'current'\n", encoding="utf-8")
        journal = Path(self._tmp.name) / "journal.json"
        journal.write_text(
            json.dumps(
                {
                    "snapshot_dir": ".attic/reports/update-snapshots/synthetic",
                    "entries": [
                        {
                            "path": ".attic/scripts/probe-restore.py",
                            "existed": True,
                            "snapshot_file": "before.py",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        before = self._tree_snapshot()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = restore_update(self.root, journal)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertEqual(
            self._tree_snapshot(), before, "bare refusal must perform zero mutations"
        )

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res_ok = restore_update(self.root, journal, confirm=True)
        self.assertEqual(res_ok["status"], "RESTORED", res_ok)
        self.assertEqual(managed.read_text(encoding="utf-8"), "# before\nPROBE = 'before'\n")

    def test_migrate_restore_valid_manifest_bypass_pinned(self) -> None:
        from scripts.update_attic import migrate_restore

        stamp_dir = (
            self.root / ".attic" / "reports" / "update-snapshots" / "migration-a16"
        )
        stamp_dir.mkdir(parents=True, exist_ok=True)
        victim = self.root / ".attic" / "scripts" / "probe-mig.py"
        victim.parent.mkdir(parents=True, exist_ok=True)
        victim.write_text("# created by migration\n", encoding="utf-8")
        manifest = stamp_dir / "manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "state": "IN_PROGRESS",
                    "entries": [
                        {"action": "create", "path": ".attic/scripts/probe-mig.py"}
                    ],
                }
            ),
            encoding="utf-8",
        )

        before = self._tree_snapshot()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = migrate_restore(self.root, manifest)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertEqual(
            self._tree_snapshot(), before, "bare refusal must perform zero mutations"
        )

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res_ok = migrate_restore(self.root, manifest, confirm=True)
        self.assertEqual(res_ok["status"], "RESTORED", res_ok)
        self.assertFalse(victim.exists())
        self.assertEqual(
            json.loads(manifest.read_text(encoding="utf-8"))["state"], "ROLLED_BACK"
        )

    def test_restore_cli_refusal_and_passthrough_under_deny(self) -> None:
        # CLI legs (two-layer): bare restore -> refusal rc=1; --confirm-write
        # passes through to the library (missing journal -> ERROR rc=2 — proof
        # the gate opened and validation ran, not a restore success).
        import scripts.update_attic as update_mod

        absent = Path(self._tmp.name) / "no-such-journal.json"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out), redirect_stderr(err):
                rc = update_mod.main(
                    [
                        "restore", "--root", str(self.root),
                        "--journal", str(absent), "--json",
                    ]
                )
        self.assertEqual(rc, 1, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["status"], "REFUSED_WRITE_POLICY")

        out2, err2 = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = update_mod.main(
                    [
                        "restore", "--root", str(self.root),
                        "--journal", str(absent), "--confirm-write", "--json",
                    ]
                )
        self.assertEqual(rc2, 2, err2.getvalue())
        self.assertEqual(json.loads(out2.getvalue())["status"], "ERROR")

    # ---- A16 (wave 6, operator ruling (a)): the export in-workspace output ----
    # class joins the gate family. Per-surface binding decision (disclosed):
    # the directive gate is CONDITIONAL — an in-ws out_path would create
    # workspace content under deny (the demonstrated bypass), while EXTERNAL
    # out_path targets stay convention-sound (explicit operator argument; the
    # workspace is read-only during export). The convention leg below pins the
    # boundary adversarially: the fix must NOT over-gate external exports.

    def test_export_artifact_in_ws_bare_refused_under_deny(self) -> None:
        from scripts.export_sanitized import export_artifact

        out = self.root / "tools" / "probe-export.md"
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = export_artifact(self.root, "AGENTS.md", out_path=out)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertFalse(out.exists(), "refusal must perform zero writes")

    def test_export_artifact_external_stays_convention_under_deny(self) -> None:
        # Adversarial boundary: the external out_path class is NOT gated —
        # bare export under deny still works and keeps the workspace
        # byte-identical (read-only convention).
        from scripts.export_sanitized import export_artifact

        before = self._tree_snapshot()
        ext = Path(self._tmp.name) / "probe-ext.md"
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = export_artifact(self.root, "AGENTS.md", out_path=ext)
        self.assertEqual(res["status"], "EXPORTED", res)
        self.assertTrue(ext.is_file())
        self.assertEqual(
            self._tree_snapshot(), before, "external export keeps the workspace read-only"
        )

    def test_export_artifact_in_ws_authorized_leg_under_deny(self) -> None:
        from scripts.export_sanitized import export_artifact

        out = self.root / "tools" / "probe-export-auth.md"
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = export_artifact(self.root, "AGENTS.md", out_path=out, confirm=True)
        self.assertEqual(res["status"], "EXPORTED", res)
        self.assertTrue(out.is_file())

    def test_export_context_pack_in_ws_bare_refused_under_deny(self) -> None:
        from scripts.export_sanitized import export_context_pack

        out = self.root / "tools" / "probe-pack.md"
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = export_context_pack(self.root, relpaths=["AGENTS.md"], out_path=out)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertFalse(out.exists(), "refusal must perform zero writes")

    def test_export_cli_in_ws_refusal_and_passthrough_under_deny(self) -> None:
        # CLI legs: bare in-ws export -> refusal rc=1 + zero writes;
        # --confirm-write passes the authorization through (rc=0).
        import scripts.export_sanitized as export_mod

        out = self.root / "tools" / "probe-cli.md"
        argv_base = [
            "artifact", "--root", str(self.root), "--path", "AGENTS.md",
            "--out", str(out), "--json",
        ]
        out_c, err_c = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out_c), redirect_stderr(err_c):
                rc = export_mod.main(list(argv_base))
        self.assertEqual(rc, 1, err_c.getvalue())
        self.assertEqual(json.loads(out_c.getvalue())["status"], "REFUSED_WRITE_POLICY")
        self.assertFalse(out.exists())

        out2, err2 = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = export_mod.main(list(argv_base) + ["--confirm-write"])
        self.assertEqual(rc2, 0, err2.getvalue())
        self.assertEqual(json.loads(out2.getvalue())["status"], "EXPORTED")
        self.assertTrue(out.exists())

    # ---- A16 (wave 6, SANCTIONED item 5 — pin edit #4, h-7304c7f1c362): ----
    # apply_tune_plan's directive gate moves INTO the library (JC-5 shape;
    # the operator ruling (a) supersedes the Assignment-4 CLI-side
    # adjudication). The s2 confirm_sha256 binding stays UNTOUCHED: an
    # authorized call with a bad sha still fails closed REFUSED_CONFIRM.

    def test_apply_tune_plan_bare_refused_under_deny(self) -> None:
        import hashlib

        from scripts.tune_attic import apply_tune_plan

        orig = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        plan = Path(self._tmp.name) / "plan.json"
        plan.write_text(
            json.dumps(
                {
                    "plan_id": "a16-apply",
                    "edits": [{"path": "AGENTS.md", "content": orig + "\n<!-- a16 -->\n"}],
                }
            ),
            encoding="utf-8",
        )
        sha = hashlib.sha256(plan.read_bytes()).hexdigest()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = apply_tune_plan(self.root, plan, confirm_sha256=sha)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)
        self.assertEqual(
            (self.root / "AGENTS.md").read_text(encoding="utf-8"),
            orig,
            "bare refusal must perform zero mutations",
        )

    def test_apply_tune_plan_authorized_leg_keeps_s2_binding(self) -> None:
        # confirm=True carries the directive authorization (env deliberately
        # empty) -> APPLIED; the s2 sha binding is untouched -> a bad sha on
        # an authorized call still fails closed REFUSED_CONFIRM.
        import hashlib

        from scripts.tune_attic import apply_tune_plan

        orig = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        plan = Path(self._tmp.name) / "plan2.json"
        plan.write_text(
            json.dumps(
                {
                    "plan_id": "a16-apply2",
                    "edits": [{"path": "AGENTS.md", "content": orig + "\n<!-- a16b -->\n"}],
                }
            ),
            encoding="utf-8",
        )
        sha = hashlib.sha256(plan.read_bytes()).hexdigest()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = apply_tune_plan(self.root, plan, confirm_sha256=sha, confirm=True)
            self.assertEqual(res["status"], "APPLIED", res)
            bad = apply_tune_plan(self.root, plan, confirm_sha256="f" * 64, confirm=True)
            self.assertEqual(bad["status"], "REFUSED_CONFIRM", bad)
        self.assertEqual(
            (self.root / "AGENTS.md").read_text(encoding="utf-8"),
            orig + "\n<!-- a16b -->\n",
        )

    def test_authorized_promote_draft_carries_fragment(self) -> None:
        from scripts.curate_inbox import promote_draft

        draft = self.root / "tools" / "drafts" / "x.py"
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_text(
            "# status: draft\n# purpose: p\nprint('ok')\n", encoding="utf-8"
        )
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            res = promote_draft(
                self.root, "tools/drafts/x.py", target_name="x.py", purpose="p"
            )
        self.assertEqual(res["status"], "PROMOTED", res)
        self.assertEqual(res.get("write_authorization"), "env")

    def test_gate_inactive_allows_bare_call_byte_identical(self) -> None:
        # Adversarial boundary: with NO work.md the gate is inactive — a bare
        # call is allowed and carries no write-log fragment (byte-identical report).
        from scripts.curate_inbox import promote_draft

        (self.root / "policies" / "work.md").unlink()
        draft = self.root / "tools" / "drafts" / "x.py"
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_text(
            "# status: draft\n# purpose: p\nprint('ok')\n", encoding="utf-8"
        )
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = promote_draft(
                self.root, "tools/drafts/x.py", target_name="x.py", purpose="p"
            )
        self.assertEqual(res["status"], "PROMOTED", res)
        self.assertNotIn("write_authorization", res)

    def test_env_only_outer_auth_does_not_open_identity_deploy(self) -> None:
        # ADJUDICATION #3 condition 4 (negative pin — the tightening stays
        # pinned): env-only outer authorization (general scope) does NOT open
        # the flag-only personalization book for the identity-deploy
        # constituent — the migration fails closed honestly (inner
        # REFUSED_WRITE_POLICY -> atomic ROLLED_BACK, reason-bearing, no
        # partial mutations). Guards the chain-confirm inheritance
        # (h-bc9f1d9e7039) against a future bypass «fix».
        fixture = TestUpdateMigrationC2Surface("runTest")
        fixture.setUp()
        try:
            plan = fixture._plan()
            self.assertEqual(len(fixture._actions(plan, "identity-deploy")), 1)
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
                out = fixture._apply(plan)
            self.assertEqual(out["status"], "ROLLED_BACK", out)
            self.assertIn("REFUSED_WRITE_POLICY", str(out.get("error", "")), out)
            # Atomic: the identity page was never created.
            self.assertFalse(
                (fixture.target / "personalization" / "identity.md").exists()
            )
        finally:
            fixture.tearDown()


class TestAuditorUpdateFindings(unittest.TestCase):
    """A24 folds — v1.4 auditor findings #4 (report §4: the check→write
    window), #6a (report §6: delivery composition), #6b (report §6:
    incomplete source), #6c (report §6: restore from another folder).
    Operator word «делаем всё по отчету» 2026-12-24; citations ride the
    wave RESULT. Folded from the external harness review_checks.py (meaning
    preserved; the auditor file stays untouched, outside the repo) plus the
    same-phase adversarial variants the report demands (two-process stale
    simulation, no-contention pinned apply, legacy-composition reporting)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()

    def _book(self, label: str = "w") -> Path:
        from scripts.init_attic import init_workspace

        root = self.base / label
        self.assertEqual(init_workspace(root, harness="codex")["status"], "OK")
        return root

    def _package(self, name: str) -> Path:
        dest = self.base / name
        dest.mkdir()
        shutil.copy2(REPO_ROOT / "plugin.json", dest / "plugin.json")
        for folder in ("scripts", "skills", "templates"):
            shutil.copytree(
                REPO_ROOT / folder, dest / folder,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        return dest

    # -- #6b: the source composition floor must cover what recall/repair NEED
    def test_source_inventory_refuses_incomplete_sources(self) -> None:
        from scripts import update_attic

        w = self._book()
        for i, rel in enumerate(
            ("scripts/_realstate.py", "skills/record-experience/SKILL.md")
        ):
            with self.subTest(missing=rel):
                source = self._package("incomplete" + str(i))
                (source / rel).unlink()
                result = update_attic.check_update(w, source)
                self.assertEqual(
                    result["status"], "REFUSED_SOURCE_COMPOSITION", result
                )

    # -- #6c: restore resolves a target-relative journal_path against --target
    def test_restore_with_original_journal_path(self) -> None:
        w = self._book()
        check = w / ".attic" / "scripts" / "check_access.py"
        before = check.read_bytes()
        source = self._package("upgrade")
        with (source / "scripts" / "check_access.py").open("a", encoding="utf-8") as fh:
            fh.write("\n# fixture upgrade\n")
        script = REPO_ROOT / "scripts" / "update_attic.py"

        def run(action: str, *args: str) -> dict:
            proc = subprocess.run(
                [sys.executable, "-B", str(script), action, "--target", str(w),
                 "--json", "--confirm-write", *args],
                cwd=str(self.base),  # ANOTHER folder than the target — the
                # auditor's CWD class (absolute --target keeps working)
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=300,
            )
            self.assertTrue(proc.stdout.strip(), proc.stderr[-400:])
            return json.loads(proc.stdout)

        result = run("apply", "--source", str(source))
        self.assertEqual(result["status"], "UPDATED", result)
        self.assertNotEqual(check.read_bytes(), before)
        restored = run("restore", "--journal", str(result["journal_path"]))
        self.assertEqual(restored["status"], "RESTORED", restored)
        self.assertEqual(check.read_bytes(), before)

    # -- #4: the pinned plan must be re-verified UNDER the lock, before the
    #    first write (the harness barrier fold)
    def test_update_revalidates_while_locked(self) -> None:
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from scripts import _common, update_attic

        w = self._book()
        rel = "scripts/check_access.py"
        earlier = self._package("earlier")
        later = self._package("later")
        for package in (earlier, later):
            with (package / rel).open("a", encoding="utf-8") as fh:
                fh.write("\n# fixture " + package.name + "\n")
        p1 = update_attic.check_update(w, earlier)
        p2 = update_attic.check_update(w, later)
        self.assertEqual(p1["status"], "UPDATE_AVAILABLE")
        self.assertEqual(p2["status"], "UPDATE_AVAILABLE")
        waiting = threading.Event()
        lock = _common.attic_lock

        def observe_lock(*args, **kwargs):
            # A barrier for the test only. The real lock is always acquired.
            waiting.set()
            return lock(*args, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as pool, \
                mock.patch.object(_common, "attic_lock", observe_lock):
            with lock(w):
                pending = pool.submit(
                    update_attic.apply_update, w, earlier,
                    confirm=True, check_report=p1,
                )
                self.assertTrue(waiting.wait(5), "worker did not reach the lock")
                current = update_attic.apply_update(
                    w, later, confirm=True, check_report=p2
                )
                self.assertEqual(current["status"], "UPDATED", current)
            stale = pending.result(timeout=15)
        with self.subTest(case="pinned plan expired"):
            self.assertEqual(stale["status"], "REFUSED_STALE_CHECK", stale)
        with self.subTest(case="later content retained"):
            observed = (w / ".attic" / rel).read_text(encoding="utf-8")
            self.assertTrue(
                observed.endswith("# fixture later\n"),
                "queued writer reverted the file",
            )

    # -- #4 adversarial (report §4 checkbox 2): the no-contention pinned
    #    apply still updates; a sequential staleness (check → foreign apply →
    #    pinned apply) refuses honestly. The true race is the barrier fold
    #    above; the sequential variant proves the refusal is STATE-based, not
    #    timing-based.
    def test_stale_check_two_process_and_no_contention(self) -> None:
        from scripts import update_attic

        w = self._book("two-proc")
        rel = "scripts/check_access.py"
        source_a = self._package("src-a")
        source_b = self._package("src-b")
        for package, tag in ((source_a, "a"), (source_b, "b")):
            with (package / rel).open("a", encoding="utf-8") as fh:
                fh.write("\n# fixture " + tag + "\n")
        # (1) no contention: pinned apply on an unchanged target UPDATES.
        p1 = update_attic.check_update(w, source_a)
        self.assertEqual(p1["status"], "UPDATE_AVAILABLE")
        applied = update_attic.apply_update(w, source_a, confirm=True, check_report=p1)
        self.assertEqual(applied["status"], "UPDATED", applied)
        self.assertTrue(
            (w / ".attic" / rel).read_text(encoding="utf-8").endswith("# fixture a\n")
        )
        # (2) foreign update landed after the check → the pinned apply refuses.
        p2 = update_attic.check_update(w, source_b)
        self.assertEqual(p2["status"], "UPDATE_AVAILABLE")
        foreign = update_attic.apply_update(w, source_b, confirm=True)  # unpinned
        self.assertEqual(foreign["status"], "UPDATED", foreign)
        stale = update_attic.apply_update(w, source_a, confirm=True, check_report=p2)
        self.assertEqual(stale["status"], "REFUSED_STALE_CHECK", stale)
        self.assertTrue(
            (w / ".attic" / rel).read_text(encoding="utf-8").endswith("# fixture b\n"),
            "the pinned-but-stale apply must NOT revert the foreign content",
        )

    # -- #6a: ONE delivery composition for init/update — the dev tool stays
    #    out; a legacy remnant is REPORTED (version-checked), never silently
    #    kept-as-up-to-date nor silently deleted.
    def test_legacy_delivery_composition(self) -> None:
        from scripts import update_attic

        # (i) init from the product tree does NOT deploy the dev tool.
        fresh = self._book("fresh")
        self.assertFalse(
            (fresh / ".attic" / "scripts" / "sync_dist_branch.py").exists(),
            "init deployed the dev-only tool (delivery composition leak)",
        )
        # (ii) a legacy remnant in an installed book is REPORTED with its
        #      version-check payload — not a silent UP_TO_DATE.
        legacy = self._book("legacy")
        remnant = legacy / ".attic" / "scripts" / "sync_dist_branch.py"
        remnant.write_text("# legacy tool copy\n", encoding="utf-8")
        result = update_attic.check_update(legacy, self._package("src-legacy"))
        legacy_components = result.get("legacy_components") or []
        names = [str(item.get("path", item)) for item in legacy_components]
        self.assertTrue(
            any("sync_dist_branch.py" in n for n in names),
            f"legacy remnant not reported: {result.get('status')} {names}",
        )
        # (iii) the update plan never PROPOSES the dev tool (from a source
        #      carrying it, onto a book that lacks it).
        clean = self._book("clean")
        res = update_attic.check_update(clean, self._package("src-plan"))
        listed = list(res.get("added_files") or []) + list(res.get("changed_files") or [])
        self.assertFalse(
            any("sync_dist_branch" in str(item) for item in listed),
            f"plan proposes the dev tool: {listed}",
        )


if __name__ == "__main__":
    unittest.main()
