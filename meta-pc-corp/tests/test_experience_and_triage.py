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


def _corp_ip(last_octet: int = 5) -> str:
    return "10." + f"10.0.{last_octet}"


def _corp_host(prefix: str = "dc01") -> str:
    return prefix + ".corp." + "local"


def _fake_ghp_token() -> str:
    return "ghp_" + "secretTokenValue1234567890abcdef1234"


def _fake_private_key() -> str:
    return (
        "-----BEGIN " + "RSA PRIVATE KEY-----\n"
        + "MIIEowIBAAKCAQEAtestpayload\n"
        + "-----END " + "RSA PRIVATE KEY-----"
    )


def _fake_bearer_tail() -> str:
    return "abcdef1234567890" + "xyz9"


class TestExperienceAndTriage(unittest.TestCase):
    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_exp_all_kinds_escaping_pin_and_corp_attic_allowed(self) -> None:
        from scripts.record_exp import KIND_TO_FILE, record_entry

        self.assertEqual(
            KIND_TO_FILE,
            {
                "solution": "experience/solutions.md",
                "failure": "experience/failures.md",
                "observation": "experience/observations.md",
            },
        )

        corp_host = _corp_host("dc01")
        corp_ip = _corp_ip(5)

        res_sol = record_entry(
            self.root,
            kind="solution",
            category="ldap",
            target=corp_host,
            summary="Query AD units | with pipe\r\nand newline",
            outcome=f"Use ldapsearch -LLL over {corp_ip}",
            pin=True,
            date_str="2026-12-17",
        )
        self.assertEqual(res_sol["status"], "OK")
        self.assertEqual(res_sol["file"], "experience/solutions.md")

        sol_text = (self.root / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(corp_host, sol_text)
        self.assertIn(corp_ip, sol_text)
        self.assertIn("[ldap][pin]", sol_text)
        self.assertIn(r"Query AD units \| with pipe and newline", sol_text)

        res_fail = record_entry(
            self.root,
            kind="failure",
            category="auth",
            target="kerberos",
            summary="Tried rc4\nfallback",
            outcome="Rejected by DC policy | AES only",
            date_str="2026-12-17",
        )
        self.assertEqual(res_fail["status"], "OK")
        self.assertEqual(res_fail["file"], "experience/failures.md")
        fail_text = (self.root / "experience" / "failures.md").read_text(encoding="utf-8")
        self.assertIn("[auth]", fail_text)
        self.assertIn("Tried rc4 fallback", fail_text)
        self.assertIn(r"Rejected by DC policy \| AES only", fail_text)

        res_obs = record_entry(
            self.root,
            kind="observation",
            category="env",
            target="powershell",
            summary="Line1\nLine2",
            outcome="UTF-8 reconfigure needed",
            date_str="2026-12-17",
        )
        self.assertEqual(res_obs["status"], "OK")
        self.assertEqual(res_obs["file"], "experience/observations.md")
        obs_text = (self.root / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertIn("Line1 Line2", obs_text)

    def test_record_exp_creates_missing_file_with_canonical_header(self) -> None:
        from scripts.record_exp import record_entry

        bare_root = Path(self._tmp.name) / "bare"
        bare_root.mkdir(parents=True, exist_ok=True)
        res = record_entry(
            bare_root,
            kind="solution",
            category="dns",
            target="resolver",
            summary="Timeout on IPv6",
            outcome="Prefer IPv4",
            date_str="2026-12-17",
        )
        self.assertEqual(res["status"], "OK")
        text = (bare_root / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn("| Date | Category | Target | Problem | Verified Solution |", text)
        self.assertIn("| 2026-12-17 | [dns] | resolver | Timeout on IPv6 | Prefer IPv4 |", text)

    def test_record_exp_refuses_secrets_without_echo_python_and_cli(self) -> None:
        from scripts._privacy import PrivacyRefusal
        from scripts.record_exp import main as record_main
        from scripts.record_exp import record_entry

        before = (self.root / "experience" / "observations.md").read_text(encoding="utf-8")
        secret_cred = _fake_ghp_token()
        secret_key = _fake_private_key()
        bearer_tail = _fake_bearer_tail()
        newline_bearer = "Bea" + "rer\n" + bearer_tail
        newline_kv = "pass" + "word=\n" + bearer_tail

        for label, payload in (
            ("cred", f"token='{secret_cred}'"),
            ("key", secret_key),
            ("newline_bearer", newline_bearer),
            ("newline_kv", newline_kv),
        ):
            with self.subTest(secret=label):
                with self.assertRaises(PrivacyRefusal) as ctx:
                    record_entry(
                        self.root,
                        kind="observation",
                        category="auth",
                        target="api",
                        summary="failed login",
                        outcome=payload,
                    )
                self.assertNotIn(secret_cred, str(ctx.exception))
                self.assertNotIn("MIIEowIBAAKCAQEAtestpayload", str(ctx.exception))
                self.assertNotIn(bearer_tail, str(ctx.exception))

        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = record_main(
                [
                    "--root",
                    str(self.root),
                    "--kind",
                    "observation",
                    "--category",
                    "auth",
                    "--target",
                    "api",
                    "--summary",
                    "failed login",
                    "--outcome",
                    f"token='{secret_cred}'",
                    "--json",
                ]
            )
        self.assertEqual(rc, 1)
        combined = out.getvalue() + err.getvalue()
        self.assertNotIn(secret_cred, combined)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["status"], "PRIVACY_REFUSAL")

        after = (self.root / "experience" / "observations.md").read_text(encoding="utf-8")
        self.assertEqual(before, after)

    def test_record_exp_validation_errors(self) -> None:
        from scripts.record_exp import main as record_main
        from scripts.record_exp import record_entry

        with self.assertRaises(ValueError):
            record_entry(
                self.root,
                kind="unknown",
                category="c",
                target="t",
                summary="s",
                outcome="o",
            )
        with self.assertRaises(ValueError):
            record_entry(
                self.root,
                kind="solution",
                category="  ",
                target="t",
                summary="s",
                outcome="o",
            )
        with self.assertRaises(ValueError):
            record_entry(
                self.root,
                kind="solution",
                category="c",
                target="t",
                summary="s",
                outcome="o",
                date_str="2026-13-45",
            )

        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = record_main(
                [
                    "--root",
                    str(self.root),
                    "--kind",
                    "solution",
                    "--category",
                    "c",
                    "--target",
                    "t",
                    "--summary",
                    "s",
                    "--outcome",
                    "o",
                    "--date",
                    "bad-date",
                ]
            )
        self.assertEqual(rc, 2)

    def test_compact_memory_dry_run_apply_pins_order_and_idempotency(self) -> None:
        from scripts.compact_memory import compact_experience
        from scripts.compact_memory import main as compact_main
        from scripts.record_exp import record_entry

        record_entry(
            self.root,
            kind="observation",
            category="env",
            target="pin-top",
            summary="pinned-first",
            outcome="keep-top",
            pin=True,
            date_str="2026-12-01",
            refresh_index=False,
        )
        for i in range(6):
            if i == 3:
                record_entry(
                    self.root,
                    kind="observation",
                    category="env",
                    target="pin-mid",
                    summary="pinned-middle",
                    outcome="keep-mid",
                    pin=True,
                    date_str="2026-12-05",
                    refresh_index=False,
                )
            record_entry(
                self.root,
                kind="observation",
                category="env",
                target=f"t{i}",
                summary=f"s{i}",
                outcome=f"o{i}",
                date_str=f"2026-12-{10 + i:02d}",
                refresh_index=False,
            )

        obs_path = self.root / "experience" / "observations.md"
        before_text = obs_path.read_text(encoding="utf-8")

        dry = compact_experience(
            self.root, max_rows=4, keep_rows=2, dry_run=True, month_stamp="202612"
        )
        self.assertEqual(dry["status"], "DRY_RUN")
        self.assertTrue(dry["needs_compaction"])
        self.assertEqual(dry["total_rotated"], 4)
        obs_info = dry["files"]["experience/observations.md"]
        self.assertEqual(obs_info["total_rows"], 8)
        self.assertEqual(obs_info["pinned_rows"], 2)
        self.assertEqual(obs_info["unpinned_rows"], 6)
        self.assertEqual(obs_info["rotate_count"], 4)
        self.assertEqual(obs_path.read_text(encoding="utf-8"), before_text)
        self.assertEqual(list((self.root / "archive" / "experience").glob("observations_*.md")), [])

        applied = compact_experience(
            self.root, max_rows=4, keep_rows=2, dry_run=False, month_stamp="202612"
        )
        self.assertEqual(applied["status"], "COMPACTED")
        self.assertEqual(applied["total_rotated"], 4)

        obs_after = obs_path.read_text(encoding="utf-8")
        self.assertIn("pin-top", obs_after)
        self.assertIn("pin-mid", obs_after)
        self.assertIn("| t4 |", obs_after)
        self.assertIn("| t5 |", obs_after)
        for rotated_target in ("t0", "t1", "t2", "t3"):
            self.assertNotIn(f"| {rotated_target} |", obs_after)

        # Original relative order preserved: pin-top before pin-mid before t4 before t5
        self.assertLess(obs_after.index("pin-top"), obs_after.index("pin-mid"))
        self.assertLess(obs_after.index("pin-mid"), obs_after.index("| t4 |"))
        self.assertLess(obs_after.index("| t4 |"), obs_after.index("| t5 |"))

        archive_file = self.root / "archive" / "experience" / "observations_202612.md"
        self.assertTrue(archive_file.is_file())
        arch_text = archive_file.read_text(encoding="utf-8")
        self.assertIn("| Date | Category | Path / Component | Issue / Quirk | Workaround / Solution |", arch_text)
        for rotated_target in ("t0", "t1", "t2", "t3"):
            self.assertIn(f"| {rotated_target} |", arch_text)
        self.assertNotIn("pin-top", arch_text)

        # Second run is idempotent CLEAN
        second = compact_experience(
            self.root, max_rows=4, keep_rows=2, dry_run=False, month_stamp="202612"
        )
        self.assertEqual(second["status"], "CLEAN")
        self.assertFalse(second["needs_compaction"])
        self.assertEqual(second["total_rotated"], 0)

        # CLI conflict check and --check flag
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc_conflict = compact_main(["--root", str(self.root), "--dry-run", "--apply"])
        self.assertEqual(rc_conflict, 2)

        out2 = io.StringIO()
        with redirect_stdout(out2):
            rc_check_clean = compact_main(["--root", str(self.root), "--max-rows", "4", "--keep-rows", "2", "--check", "--json"])
        self.assertEqual(rc_check_clean, 0)

        # Add more rows and apply second compaction to verify append-to-archive without duplicate header
        for i in range(6, 10):
            record_entry(
                self.root,
                kind="observation",
                category="env",
                target=f"t{i}",
                summary=f"s{i}",
                outcome=f"o{i}",
                refresh_index=False,
            )
        out3 = io.StringIO()
        with redirect_stdout(out3):
            rc_check_dirty = compact_main(["--root", str(self.root), "--max-rows", "4", "--keep-rows", "2", "--check", "--json"])
        self.assertEqual(rc_check_dirty, 1)

        third = compact_experience(
            self.root, max_rows=4, keep_rows=2, dry_run=False, month_stamp="202612"
        )
        self.assertEqual(third["status"], "COMPACTED")
        arch_text_2 = archive_file.read_text(encoding="utf-8")
        self.assertEqual(arch_text_2.count("| Date | Category |"), 1)
        self.assertIn("| t6 |", arch_text_2)

    def test_compact_memory_refuses_secrets_without_partial_write(self) -> None:
        from scripts._privacy import PrivacyRefusal
        from scripts.compact_memory import compact_experience
        from scripts.compact_memory import main as compact_main
        from scripts.record_exp import record_entry

        for i in range(4):
            record_entry(
                self.root,
                kind="observation",
                category="env",
                target=f"t{i}",
                summary=f"s{i}",
                outcome=f"o{i}",
                refresh_index=False,
            )

        obs_path = self.root / "experience" / "observations.md"
        secret_tail = _fake_bearer_tail()
        secret_assign = "tok" + "en=" + secret_tail

        # 1) Secret in existing archive file prevents both archive and source writes
        archive_path = self.root / "archive" / "experience" / "observations_202612.md"
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        archive_before = "# Archive\n\n" + secret_assign + "\n"
        archive_path.write_text(archive_before, encoding="utf-8")
        obs_before = obs_path.read_text(encoding="utf-8")

        with self.assertRaises(PrivacyRefusal) as ctx:
            compact_experience(
                self.root, max_rows=2, keep_rows=1, dry_run=False, month_stamp="202612"
            )
        self.assertNotIn(secret_tail, str(ctx.exception))
        self.assertEqual(obs_path.read_text(encoding="utf-8"), obs_before)
        self.assertEqual(archive_path.read_text(encoding="utf-8"), archive_before)

        # 2) Secret in trailing_lines prevents write and CLI exits 1 without secret echo
        archive_path.unlink()
        obs_with_trailing = obs_before + "\nNote: " + secret_assign + "\n"
        obs_path.write_text(obs_with_trailing, encoding="utf-8")

        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = compact_main(
                ["--root", str(self.root), "--max-rows", "2", "--keep-rows", "1", "--apply", "--json"]
            )
        self.assertEqual(rc, 1)
        combined = out.getvalue() + err.getvalue()
        self.assertNotIn(secret_tail, combined)
        self.assertEqual(json.loads(out.getvalue())["status"], "PRIVACY_REFUSAL")
        self.assertEqual(obs_path.read_text(encoding="utf-8"), obs_with_trailing)
        self.assertEqual(list((self.root / "archive" / "experience").glob("observations_*.md")), [])

    def test_triage_probe_evidence_promote_close_and_fenced_ignore(self) -> None:
        from scripts.triage_incident import (
            check_tasks,
            close_probe,
            main as triage_main,
            open_probe,
            promote_probe,
            record_evidence,
        )

        # Initial check_tasks ignores fenced guide lines in templates/experience/tasks.md
        initial = check_tasks(self.root)
        self.assertEqual(initial["open_probes"], 0)
        self.assertEqual(initial["open_fixes"], 0)
        self.assertEqual(initial["unverified_items"], 0)
        self.assertEqual(initial["probes"], {})

        corp_ip_bad = _corp_ip(2)
        corp_ip_good = _corp_ip(3)
        corp_fqdn = _corp_host("host")

        p1 = open_probe(
            self.root,
            hypothesis="DNS timeout on vlan 20",
            discriminator=f"dig @{corp_ip_bad} {corp_fqdn}",
            date_str="2026-12-17",
        )
        self.assertEqual(p1["status"], "OK")
        self.assertEqual(p1["probe_id"], "DIAG-001")

        p2 = open_probe(
            self.root,
            hypothesis="NTP skew on DC",
            discriminator=f"w32tm /stripchart /computer:{corp_fqdn}",
            date_str="2026-12-17",
        )
        self.assertEqual(p2["probe_id"], "DIAG-002")

        mid_state = check_tasks(self.root)
        self.assertEqual(mid_state["open_probes"], 2)
        self.assertEqual(mid_state["probes"]["DIAG-001"]["has_evidence"], False)
        self.assertEqual(mid_state["probes"]["DIAG-001"]["status"], "open")
        idx_mid = (self.root / ".attic" / "index.md").read_text(encoding="utf-8")
        self.assertIn("| Open probes | 2 |", idx_mid)

        # Promote without evidence must fail closed
        denied = promote_probe(self.root, probe_id="DIAG-001", fix_plan="Switch resolver")
        self.assertEqual(denied["status"], "BLOCKED_NO_EVIDENCE")

        # CLI promote without evidence exits 1
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc_blocked = triage_main(
                [
                    "promote",
                    "--root",
                    str(self.root),
                    "--id",
                    "DIAG-001",
                    "--fix",
                    "Switch resolver",
                    "--json",
                ]
            )
        self.assertEqual(rc_blocked, 1)
        self.assertEqual(json.loads(out.getvalue())["status"], "BLOCKED_NO_EVIDENCE")

        # Record evidence -> unlocks promote
        ev = record_evidence(
            self.root,
            probe_id="DIAG-001",
            evidence=f"dig timed out after 5s on {corp_ip_bad}; {corp_ip_good} ok",
            date_str="2026-12-17",
        )
        self.assertEqual(ev["status"], "OK")

        ok = promote_probe(
            self.root,
            probe_id="DIAG-001",
            fix_plan=f"Use {corp_ip_good}",
            date_str="2026-12-17",
        )
        self.assertEqual(ok["status"], "PROMOTED")

        pre_close = check_tasks(self.root)
        self.assertEqual(pre_close["open_fixes"], 1)
        self.assertTrue(pre_close["probes"]["DIAG-001"]["has_evidence"])
        self.assertTrue(pre_close["probes"]["DIAG-001"]["has_fix"])

        # Close DIAG-001 and DIAG-002
        c1 = close_probe(
            self.root,
            probe_id="DIAG-001",
            resolution=f"Switched VLAN 20 resolver to {corp_ip_good}",
            date_str="2026-12-17",
        )
        self.assertEqual(c1["status"], "CLOSED")
        c2 = close_probe(
            self.root,
            probe_id="DIAG-002",
            resolution="False alarm; skew < 50ms",
            date_str="2026-12-17",
        )
        self.assertEqual(c2["status"], "CLOSED")

        final_state = check_tasks(self.root)
        self.assertEqual(final_state["open_probes"], 0)
        self.assertEqual(final_state["open_fixes"], 0)
        self.assertEqual(final_state["unverified_items"], 0)
        self.assertEqual(final_state["probes"]["DIAG-001"]["status"], "closed")
        self.assertEqual(final_state["probes"]["DIAG-002"]["status"], "closed")
        idx_final = (self.root / ".attic" / "index.md").read_text(encoding="utf-8")
        self.assertIn("| Open probes | 0 |", idx_final)

        tasks_text = (self.root / "experience" / "tasks.md").read_text(encoding="utf-8")
        self.assertIn("- [x] [PROBE] DIAG-001", tasks_text)
        self.assertIn("- [x] [EVIDENCE] DIAG-001", tasks_text)
        self.assertIn("- [x] [FIX] DIAG-001", tasks_text)
        self.assertIn("- [x] [CLOSED] DIAG-001", tasks_text)

        # Fenced code block guide remains untouched and ignored
        self.assertIn("- [ ] [PROBE] <hypothesis or diagnostic check to run>", tasks_text)

    def test_triage_refuses_secrets_and_unknown_probes(self) -> None:
        from scripts._privacy import PrivacyRefusal
        from scripts.triage_incident import (
            main as triage_main,
            open_probe,
            record_evidence,
        )

        secret_cred = _fake_ghp_token()
        bearer_tail = _fake_bearer_tail()
        newline_bearer = "Bea" + "rer\n" + bearer_tail
        tasks_path = self.root / "experience" / "tasks.md"
        tasks_before = tasks_path.read_text(encoding="utf-8")

        with self.assertRaises(PrivacyRefusal) as ctx:
            open_probe(
                self.root,
                hypothesis="Auth failure",
                discriminator=f"curl -H 'Authorization: Bearer {secret_cred}'",
            )
        self.assertNotIn(secret_cred, str(ctx.exception))

        with self.assertRaises(PrivacyRefusal) as ctx2:
            open_probe(
                self.root,
                hypothesis="Header split",
                discriminator=newline_bearer,
            )
        self.assertNotIn(bearer_tail, str(ctx2.exception))
        self.assertEqual(tasks_path.read_text(encoding="utf-8"), tasks_before)

        # CLI refusal exits 1 without echoing secret
        out_cli = io.StringIO()
        err_cli = io.StringIO()
        with redirect_stdout(out_cli), redirect_stderr(err_cli):
            rc_secret = triage_main(
                [
                    "probe",
                    "--root",
                    str(self.root),
                    "--hypothesis",
                    "CLI secret check",
                    "--discriminator",
                    newline_bearer,
                    "--json",
                ]
            )
        self.assertEqual(rc_secret, 1)
        self.assertNotIn(bearer_tail, out_cli.getvalue() + err_cli.getvalue())
        self.assertEqual(json.loads(out_cli.getvalue())["status"], "PRIVACY_REFUSAL")

        # Valid probe -> record-evidence CLI refuses secret with rc=1 without echo
        open_probe(self.root, hypothesis="Valid probe", discriminator="echo ok")
        out_ev = io.StringIO()
        err_ev = io.StringIO()
        with redirect_stdout(out_ev), redirect_stderr(err_ev):
            rc_ev_secret = triage_main(
                [
                    "record-evidence",
                    "--root",
                    str(self.root),
                    "--id",
                    "DIAG-001",
                    "--evidence",
                    newline_bearer,
                ]
            )
        self.assertEqual(rc_ev_secret, 1)
        self.assertNotIn(bearer_tail, out_ev.getvalue() + err_ev.getvalue())

        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc_unk = triage_main(
                [
                    "record-evidence",
                    "--root",
                    str(self.root),
                    "--id",
                    "DIAG-999",
                    "--evidence",
                    "missing probe",
                    "--json",
                ]
            )
        self.assertEqual(rc_unk, 1)
        res = record_evidence(self.root, probe_id="DIAG-999", evidence="missing")
        self.assertEqual(res["status"], "UNKNOWN_PROBE")

    def test_standalone_execution_from_attic_scripts(self) -> None:
        # Copy newly implemented scripts into self.root/.attic/scripts/ if needed
        # (init_workspace already copies repo scripts/*.py into .attic/scripts/)
        scripts_dir = self.root / ".attic" / "scripts"
        self.assertTrue((scripts_dir / "record_exp.py").is_file())
        self.assertTrue((scripts_dir / "compact_memory.py").is_file())
        self.assertTrue((scripts_dir / "triage_incident.py").is_file())

        proc_rec = subprocess.run(
            [
                sys.executable,
                str(scripts_dir / "record_exp.py"),
                "--root",
                str(self.root),
                "--kind",
                "solution",
                "--category",
                "cli",
                "--target",
                "standalone",
                "--summary",
                "Run from .attic/scripts",
                "--outcome",
                "Works without repo on PYTHONPATH",
                "--json",
            ],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc_rec.returncode, 0, proc_rec.stderr)
        self.assertEqual(json.loads(proc_rec.stdout)["status"], "OK")

        proc_cmp = subprocess.run(
            [
                sys.executable,
                str(scripts_dir / "compact_memory.py"),
                "--root",
                str(self.root),
                "--dry-run",
                "--json",
            ],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc_cmp.returncode, 0, proc_cmp.stderr)
        self.assertEqual(json.loads(proc_cmp.stdout)["status"], "CLEAN")

        proc_tri = subprocess.run(
            [
                sys.executable,
                str(scripts_dir / "triage_incident.py"),
                "probe",
                "--root",
                str(self.root),
                "--hypothesis",
                "Standalone CLI probe",
                "--discriminator",
                "Check stdout",
                "--json",
            ],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc_tri.returncode, 0, proc_tri.stderr)
        self.assertEqual(json.loads(proc_tri.stdout)["probe_id"], "DIAG-001")


if __name__ == "__main__":
    unittest.main()
