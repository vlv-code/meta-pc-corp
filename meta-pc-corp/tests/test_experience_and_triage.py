import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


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


# A14 Phase-1 (ruling-#9): single source of truth for the parallel-writer
# fixture — the spawn loop, the distinctness/range asserts and
# _collision_forensics ALL derive from these constants (no hardcoded serial
# space left to drift; fixture changes propagate structurally).
_PARALLEL_WORKERS = 4
_PARALLEL_PER_WORKER = 3


class TestStableIdsAndMigration(unittest.TestCase):
    """B1/M1 phase-2 adjudicated design (P1–P5; packets h-c39697782b00 +
    h-29928897a83b Option A): creation-time IDs under the existing lock,
    leading ID-column storage, migrate-ids with deterministic backfill +
    variant accounting + idempotent recovery, regenerable runtime lookup
    index, write-once preservation invariants."""

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---- P1: issuance ----

    def test_record_entry_issues_monotonic_ids_and_honors_archive_max(self) -> None:
        from scripts.record_exp import record_entry

        res1 = record_entry(
            self.root, kind="solution", category="a", target="t",
            summary="s", outcome="o", date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res1["status"], "OK")
        self.assertEqual(res1.get("id"), "SOL-0001")

        # The serial space spans live book AND ALL archive files (derived max+1).
        _write_text(
            self.root / "archive" / "experience" / "solutions_202611.md",
            "| ID | Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| SOL-0099 | 2026-11-30 | [old] | t | s | o |\n",
        )
        res2 = record_entry(
            self.root, kind="solution", category="b", target="t",
            summary="s", outcome="o", date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res2.get("id"), "SOL-0100")

        # Per-book counters: failure and observation books are independent.
        res3 = record_entry(
            self.root, kind="failure", category="f", target="t",
            summary="s", outcome="o", date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res3.get("id"), "FAIL-0001")
        res4 = record_entry(
            self.root, kind="observation", category="o", target="t",
            summary="s", outcome="o", date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res4.get("id"), "OBS-0001")

    def test_new_book_uses_nine_column_canonical_header(self) -> None:
        # C2/H2 J-1 supersession (adjudicated h-dda7583e5e06, «Pin supersession
        # — APPROVED»): the pre-C2 six-column arity pin is minimally updated to
        # the C2 arity — the operator-adjudicated F2 field set IS the explicit
        # requirement change. The B1 bare-row shape stays byte-stable under the
        # nine-column canonical header (identity-free fixture → bare issuance +
        # the explicit identity_unresolved advisory, Reading C).
        from scripts.record_exp import record_entry

        bare = Path(self._tmp.name) / "bare"
        bare.mkdir(parents=True, exist_ok=True)
        res = record_entry(
            bare, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res.get("id"), "SOL-0001")
        self.assertIs(res.get("identity_unresolved"), True)
        text = (bare / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(
            "| ID | Date | Category | Target | Problem | Verified Solution "
            "| Created By | Subject | Derived From |",
            text,
        )
        # B1 contract: the bare 6-cell row is byte-stable under the C2 header.
        self.assertIn(
            "| SOL-0001 | 2026-12-18 | [dns] | resolver | Timeout on IPv6 | Prefer IPv4 |",
            text,
        )

    def test_record_entry_legacy_book_appends_without_id_and_advises(self) -> None:
        from scripts.record_exp import record_entry

        sol = self.root / "experience" / "solutions.md"
        _write_text(
            sol,
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-01 | [x] | t | s | o |\n",
        )
        res = record_entry(
            self.root, kind="solution", category="new", target="t2",
            summary="s2", outcome="o2", date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertIsNone(res.get("id"))
        self.assertTrue(res.get("migrate_recommended"))
        text = sol.read_text(encoding="utf-8")
        self.assertIn("| 2026-12-18 | [new] | t2 | s2 | o2 |\n", text)
        self.assertNotIn("SOL-0002", text)

    def _collision_forensics(self, ids: list, diag: list) -> str:
        """Read-only failure diagnostics for the distinctness/range asserts
        (v1.4 A13 diagnostics, adjudication h-893018268979 — sanctioned).

        Book census + spawn/completion timeline + the W7-vs-rc2 discriminator:
        (N−1) data rows with one duplicate id and one absent id = lost-update
        overwrite (two concurrent critical sections both read the same max
        serial; the full-file atomic_write_text clobbered the loser's row —
        the W7/W11 transient class shape from the 3rd-occurrence triage,
        verdicts h-602e9dd28ead); an rc=2 worker carrying a JSON error
        payload on stdout is the DIFFERENT stat/lock transient class.
        Computed eagerly as assertion-message context; read-only, never
        mutates the fixture (zero semantics change)."""
        lines = ["--- collision forensics (A13 diagnostics) ---"]
        lines.append(f"payload ids ({len(ids)}): {ids}")
        distinct = set(ids)
        dups = sorted({i for i in distinct if ids.count(i) > 1})
        # Ruling-#9 (A14 §1): the expected serial space DERIVES from the
        # fixture constants — single source of truth, nothing left to drift.
        expected = [
            f"SOL-{n:04d}"
            for n in range(1, _PARALLEL_WORKERS * _PARALLEL_PER_WORKER + 1)
        ]
        missing = [s for s in expected if s not in distinct]
        if dups:
            lines.append(f"duplicate ids: {dups}")
        if missing:
            lines.append(f"absent ids: {missing}")
        bad_rc = [(d[0], d[3]) for d in diag if d[3] not in (0, None)]
        lines.append(f"non-zero-rc workers: {bad_rc or 'none (all payloads OK)'}")
        lines.append("timeline (worker, spawn_s, done_s, rc):")
        for d in diag:
            lines.append(f"  w{d[0]}: spawn={d[1]}s done={d[2]}s rc={d[3]}")
        try:
            book = (self.root / "experience" / "solutions.md").read_text(encoding="utf-8")
            # MINOR-1 (A14 §1): census by ID PRESENCE — the real collision
            # shape is ID-FIRST (record_exp.py bare issuance, the B1 6-cell
            # contract); the date-first prefix matcher read 0 rows on it (the
            # signature never fired on its target) and counted id-less legacy
            # rows (a false signature). Presence-matching is format-agnostic:
            # ID-first AND date-first-with-ids both count, legacy id-less
            # books honestly read 0; headers/separators carry no SOL- ids.
            rows = [ln for ln in book.splitlines() if re.search(r"SOL-\d{4}", ln)]
            book_ids = re.findall(r"SOL-\d{4}", book)
            lines.append(
                f"book census: {len(rows)} data row(s); ids on book: "
                f"{sorted(set(book_ids))} ({len(book_ids)} occurrence(s))"
            )
            if len(rows) == _PARALLEL_WORKERS * _PARALLEL_PER_WORKER - 1 and dups and missing:
                lines.append(
                    f"SIGNATURE: {len(rows)} rows + one duplicate + one absent id = "
                    "lost-update overwrite (W7/W11 transient class); an rc=2 worker "
                    "with a JSON error payload would instead be the stat/lock "
                    "transient class."
                )
        except OSError as exc:
            lines.append(f"book census unreadable: {exc!r}")
        return "\n".join(lines)

    def test_parallel_writer_processes_get_distinct_serials(self) -> None:
        """Adjudicated acceptance: N parallel recorders -> N distinct serials.
        Subprocess-based on purpose: the attic lock is per-process reentrant
        (threads would barge through each other), so real OS processes are
        required — the same pattern as the test_attic_lock.py stress test.

        v1.4 A13 (diagnostics sanctioned, adjudication h-893018268979): the
        assertion sequence and pass boundary are UNCHANGED (zero semantics);
        failure diagnostics carry the transient-class forensics — per-worker
        rc + stdout/stderr tails, spawn/completion timeline, book row census
        and the 11-row lost-update signature (see _collision_forensics)."""
        script = REPO_ROOT / "scripts" / "record_exp.py"
        workers, per_worker = _PARALLEL_WORKERS, _PARALLEL_PER_WORKER
        procs = []
        diag = []  # per spawn: [worker, spawn_off, done_off, rc, out_tail, err_tail]
        t0 = time.monotonic()
        try:
            for w in range(workers):
                for _j in range(per_worker):
                    spawn_off = round(time.monotonic() - t0, 3)
                    procs.append(
                        subprocess.Popen(
                            [
                                sys.executable, str(script),
                                "--root", str(self.root),
                                "--kind", "solution",
                                "--category", f"w{w}",
                                "--target", f"t{w}",
                                "--summary", f"parallel summary {w}",
                                "--outcome", f"parallel outcome {w}",
                                "--no-index", "--json",
                            ],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                        )
                    )
                    diag.append([w, spawn_off, None, None, "", ""])
            ids = []
            idx = 0
            for proc in procs:
                out, err = proc.communicate(timeout=120)
                done_off = round(time.monotonic() - t0, 3)
                diag[idx][2] = done_off
                diag[idx][3] = proc.returncode
                diag[idx][4] = out[-600:]
                diag[idx][5] = err[-400:]
                idx += 1
                ctx = (
                    f"rc={proc.returncode} done@{done_off}s "
                    f"stdout_tail={out[-600:]!r} stderr_tail={err[-400:]!r}"
                )
                self.assertEqual(proc.returncode, 0, f"worker failed: {ctx}")
                payload = json.loads(out)
                self.assertEqual(payload["status"], "OK", f"worker status not OK: {ctx}")
                ids.append(payload.get("id"))
            forensics = self._collision_forensics(ids, diag)
            self.assertEqual(
                len(set(ids)), workers * per_worker, f"serial collision: {ids}\n{forensics}"
            )
            self.assertEqual(
                sorted(ids), [f"SOL-{n:04d}" for n in range(1, workers * per_worker + 1)],
                f"serial range broken: {ids}\n{forensics}",
            )
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=30)

    # ---- A14 Phase-1: MINOR-1 census correctness (guardian verdict) ----

    def test_collision_forensics_id_first_census_fires_signature(self) -> None:
        """MINOR-1 RED driver (A14 §1): the REAL collision shape is ID-FIRST
        rows — record_exp.py bare issuance emits `| SOL-XXXX | date | ... |`
        (the B1 6-cell contract, what the parallel writer produces), so the
        census must count them and the (N−1)-row SIGNATURE must fire on its
        target. Pre-fix the date-first prefix matcher reads 0 data rows on
        this shape → the advertised signature NEVER fires."""
        total = _PARALLEL_WORKERS * _PARALLEL_PER_WORKER
        rows = "".join(
            f"| SOL-{n:04d} | 2026-12-22 | [w] | t | s | o |\n"
            for n in range(1, total)  # N−1 rows: one lost to the overwrite
        )
        header = (
            "# Verified Solutions\n\n"
            "| ID | Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
        )
        (self.root / "experience" / "solutions.md").write_text(
            header + rows, encoding="utf-8"
        )
        ids = [f"SOL-{n:04d}" for n in (1, 2, 3, 4, 5, 5, 6, 7, 8, 9, 10, 11)]
        diag = [
            [
                w % _PARALLEL_WORKERS,
                round(0.01 * w, 3),
                round(0.5 + 0.01 * w, 3),
                0,
                '{"status": "OK"}',
                "",
            ]
            for w in range(total)
        ]
        out = self._collision_forensics(ids, diag)
        self.assertIn(
            f"{total - 1} data row(s)", out, "census must count ID-first rows"
        )
        self.assertIn(
            "SIGNATURE", out, "lost-update SIGNATURE must fire on the ID-first shape"
        )

    def test_collision_forensics_dual_format_discrimination(self) -> None:
        """Adversarial companion (A14 §1): BOTH book shapes must discriminate.
        (a) A date-first book carrying ids inline (the legacy-cell / A13-probe
        shape) still counts and fires the signature — the id-presence census
        is format-agnostic (ONE matcher, both shapes).
        (b) A legacy book WITHOUT ids honestly reads 0 data rows and does NOT
        fire (a legacy book cannot carry the id-collision shape — its payload
        ids are None): no miscount, no false signature.
        Headers/separators never count in any shape."""
        total = _PARALLEL_WORKERS * _PARALLEL_PER_WORKER
        ids = [f"SOL-{n:04d}" for n in (1, 2, 3, 4, 5, 5, 6, 7, 8, 9, 10, 11)]
        diag = [
            [
                w % _PARALLEL_WORKERS,
                round(0.01 * w, 3),
                round(0.5 + 0.01 * w, 3),
                0,
                '{"status": "OK"}',
                "",
            ]
            for w in range(total)
        ]
        header = (
            "# Verified Solutions\n\n"
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
        )
        book = self.root / "experience" / "solutions.md"

        # (a) date-first WITH inline ids — the A13 probe shape.
        dated = "".join(
            f"| 2026-12-22 | [w] | t{n} | s | o SOL-{n:04d} |\n"
            for n in range(1, total)
        )
        book.write_text(header + dated, encoding="utf-8")
        out = self._collision_forensics(ids, diag)
        self.assertIn(
            f"{total - 1} data row(s)", out, "date-first book with ids must count"
        )
        self.assertIn(
            "SIGNATURE", out, "date-first book with ids must fire the signature"
        )

        # (b) legacy date-first WITHOUT ids — honest zero, no false signature.
        legacy = "".join("| 2026-12-22 | [w] | t | s | o |\n" for _n in range(1, total))
        book.write_text(header + legacy, encoding="utf-8")
        out = self._collision_forensics(ids, diag)
        self.assertIn("0 data row(s)", out, "legacy id-less book must read zero")
        self.assertNotIn(
            "SIGNATURE", out, "legacy book must NOT fire the signature (no miscount)"
        )

    # ---- P5: preservation across rotation (auditor seed port) ----

    def test_visible_ids_survive_default_compaction(self) -> None:
        """Auditor seed port: 31 records at DEFAULTS 30/15 + two further
        rotations with a pinned row — visible IDs ride their rows verbatim and
        keep their meaning (ID <-> record binding survives every move)."""
        from scripts.compact_memory import compact_experience
        from scripts.record_exp import record_entry

        pinned = record_entry(
            self.root, kind="solution", category="pinhold", target="pin-target",
            summary="pinned summary", outcome="pinned outcome", pin=True,
            date_str="2026-12-01", refresh_index=False,
        )
        self.assertEqual(pinned.get("id"), "SOL-0001")
        created = [pinned.get("id")]
        for i in range(1, 32):  # 31 unpinned rows -> SOL-0002..SOL-0032
            res = record_entry(
                self.root, kind="solution", category=f"case{i:03d}",
                target=f"tools/scripts/case{i:03d}.py",
                summary=f"problem {i:03d}", outcome=f"fix {i:03d}",
                date_str="2026-12-05", refresh_index=False,
            )
            created.append(res.get("id"))
        self.assertEqual(created, [f"SOL-{n:04d}" for n in range(1, 33)])

        dry = compact_experience(self.root)  # defaults: 30/15, dry-run
        self.assertEqual(dry["status"], "DRY_RUN")
        self.assertEqual(dry["total_rotated"], 16)
        applied = compact_experience(self.root, dry_run=False, month_stamp="202612")
        self.assertEqual(applied["status"], "COMPACTED")
        self.assertEqual(applied["total_rotated"], 16)

        def binding_map() -> dict[str, str]:
            rows: dict[str, str] = {}
            for rel in (
                "experience/solutions.md",
                "archive/experience/solutions_202612.md",
            ):
                path = self.root / rel
                if not path.is_file():
                    continue
                for line in path.read_text(encoding="utf-8").splitlines():
                    m = re.match(r"^\|\s*((?:SOL|FAIL|OBS)-\d{4})\s*\|", line)
                    if m:
                        self.assertNotIn(m.group(1), rows, f"duplicate ID {m.group(1)}")
                        rows[m.group(1)] = line
            return rows

        rows = binding_map()
        self.assertEqual(len(rows), 32)
        self.assertEqual(rows["SOL-0001"], pinned["row"])  # write-once: verbatim
        for n in range(1, 33):
            if n == 1:
                continue
            marker = f"case{n - 1:03d}"
            self.assertIn(marker, rows[f"SOL-{n:04d}"])

        # Second rotation round: 16 more records -> another 16 rotate.
        for i in range(32, 48):  # case032..case047 -> SOL-0033..SOL-0048
            res = record_entry(
                self.root, kind="solution", category=f"case{i:03d}",
                target=f"tools/scripts/case{i:03d}.py",
                summary=f"problem {i:03d}", outcome=f"fix {i:03d}",
                date_str="2026-12-06", refresh_index=False,
            )
            self.assertEqual(res.get("id"), f"SOL-{i + 1:04d}")
        second = compact_experience(self.root, dry_run=False, month_stamp="202701")
        self.assertEqual(second["status"], "COMPACTED")
        self.assertEqual(second["total_rotated"], 16)

        rows2 = binding_map()
        for rel in ("archive/experience/solutions_202701.md",):
            text = (self.root / rel).read_text(encoding="utf-8")
            for n in range(18, 34):
                self.assertIn(f"SOL-{n:04d}", text)
        live_text = (self.root / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn("SOL-0001", live_text)  # pinned survived both rounds
        for n in range(34, 49):
            self.assertIn(f"SOL-{n:04d}", live_text)
        # ID <-> record binding holds across BOTH archive generations.
        rows_all: dict[str, str] = {}
        for rel in (
            "experience/solutions.md",
            "archive/experience/solutions_202612.md",
            "archive/experience/solutions_202701.md",
        ):
            for line in (self.root / rel).read_text(encoding="utf-8").splitlines():
                m = re.match(r"^\|\s*(SOL-\d{4})\s*\|", line)
                if m:
                    rows_all.setdefault(m.group(1), line)
        self.assertEqual(len(rows_all), 48)
        for n in range(1, 49):
            if n == 1:
                continue
            self.assertIn(f"case{n - 1:03d}", rows_all[f"SOL-{n:04d}"])

    # ---- P3: migration ----

    def _legacy_solutions_fixture(self) -> None:
        """Legacy 5-column live book (3 rows + prose) + one legacy archive month
        (2 rows). Archive-first traversal assigns serials 1-2 (archive) and
        3-5 (live) in deterministic order."""
        _write_text(
            self.root / "experience" / "solutions.md",
            "# Verified Solutions\n\nProse line preserved.\n\n"
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | o1 |\n"
            "| 2026-12-06 | [c2] | t2 | s2 | o2 |\n"
            "| 2026-12-07 | [c3] | t3 | s3 | o3 |\n",
        )
        _write_text(
            self.root / "archive" / "experience" / "solutions_202611.md",
            "# Verified Solutions\n\n"
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-11-01 | [old1] | ta | sa | oa |\n"
            "| 2026-11-02 | [old2] | tb | sb | ob |\n",
        )

    def test_migrate_ids_backfills_positional_order_and_is_idempotent(self) -> None:
        from scripts.record_exp import migrate_ids

        self._legacy_solutions_fixture()
        sol_path = self.root / "experience" / "solutions.md"
        arch_path = self.root / "archive" / "experience" / "solutions_202611.md"
        sol_before = sol_path.read_text(encoding="utf-8")
        arch_before = arch_path.read_text(encoding="utf-8")

        plan = migrate_ids(self.root, dry_run=True)
        self.assertEqual(plan["status"], "DRY_RUN")
        book = plan["books"]["experience/solutions.md"]
        self.assertEqual(book["rows_assigned"], 5)
        self.assertEqual(book["serial_range"], "SOL-0001..SOL-0005")
        self.assertEqual(sol_path.read_text(encoding="utf-8"), sol_before)
        self.assertEqual(arch_path.read_text(encoding="utf-8"), arch_before)

        done = migrate_ids(self.root, dry_run=False)
        self.assertEqual(done["status"], "MIGRATED")
        live_text = sol_path.read_text(encoding="utf-8")
        arch_text = arch_path.read_text(encoding="utf-8")
        self.assertIn("| ID | Date | Category | Target | Problem | Verified Solution |", live_text)
        self.assertIn("| ID | Date | Category | Target | Problem | Verified Solution |", arch_text)
        self.assertIn("Prose line preserved.", live_text)
        # Archive-first chronological continuity: oldest rows hold lowest serials.
        self.assertIn("| SOL-0001 | 2026-11-01 | [old1] | ta | sa | oa |", arch_text)
        self.assertIn("| SOL-0002 | 2026-11-02 | [old2] | tb | sb | ob |", arch_text)
        self.assertIn("| SOL-0003 | 2026-12-05 | [c1] | t1 | s1 | o1 |", live_text)
        self.assertIn("| SOL-0004 | 2026-12-06 | [c2] | t2 | s2 | o2 |", live_text)
        self.assertIn("| SOL-0005 | 2026-12-07 | [c3] | t3 | s3 | o3 |", live_text)

        again = migrate_ids(self.root, dry_run=False)
        self.assertEqual(again["status"], "NO_CHANGES")
        self.assertEqual(again["books"]["experience/solutions.md"]["rows_assigned"], 0)
        self.assertEqual(sol_path.read_text(encoding="utf-8"), live_text)
        self.assertEqual(arch_path.read_text(encoding="utf-8"), arch_text)

    def test_migrate_ids_reference_accounting_variants_and_equivalence(self) -> None:
        from scripts.record_exp import migrate_ids

        self._legacy_solutions_fixture()
        # Rotation history: archive month holds 2 rows -> possible position
        # shifts {0, 2} when the reference was written. Prefix sums:
        #   SOL-0003 -> {3, 5} ambiguous; SOL-4 -> {4} resolved (6 > N);
        #   SOL-0005 -> {5} resolved; SOL-0099 -> unresolved.
        _write_text(
            self.root / "knowledge" / "refs.md",
            "# Reference Accounting\n"
            "\n"
            "Line three mentions SOL-0003 here.\n"
            "Line four mentions SOL-4 here.\n"
            "Line five mentions SOL-0005 here.\n"
            "Line ninety-nine mentions SOL-0099 here.\n",
        )
        _write_text(
            self.root / "experience" / "observations.md",
            (self.root / "experience" / "observations.md").read_text(encoding="utf-8")
            + "\nCross-book note: see SOL-0005.\n",
        )

        res = migrate_ids(self.root, dry_run=False)
        self.assertEqual(res["status"], "MIGRATED")
        refs = res["cross_references"]
        by_file_token = {(r["file"], r["token"]): r for r in refs}

        r3 = by_file_token[("knowledge/refs.md", "SOL-0003")]
        self.assertEqual(r3["status"], "ambiguous")
        self.assertEqual(r3["variants"], ["SOL-0003", "SOL-0005"])
        r4 = by_file_token[("knowledge/refs.md", "SOL-4")]
        self.assertEqual(r4["status"], "resolved")
        self.assertEqual(r4["resolved_id"], "SOL-0004")  # integer equivalence
        r5 = by_file_token[("knowledge/refs.md", "SOL-0005")]
        self.assertEqual(r5["status"], "resolved")
        self.assertEqual(r5["resolved_id"], "SOL-0005")
        r99 = by_file_token[("knowledge/refs.md", "SOL-0099")]
        self.assertEqual(r99["status"], "unresolved")
        cross = by_file_token[("experience/observations.md", "SOL-0005")]
        self.assertEqual(cross["status"], "resolved")
        self.assertEqual(cross["resolved_id"], "SOL-0005")
        # Never silent remap: references live in the report ONLY.
        self.assertIn("SOL-0003", (self.root / "knowledge" / "refs.md").read_text(encoding="utf-8"))

    def test_migrate_ids_privacy_refusal_recovery_and_book_independence(self) -> None:
        from scripts.record_exp import migrate_ids

        secret_tail = _fake_bearer_tail()
        _write_text(
            self.root / "experience" / "solutions.md",
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | o1 |\n"
            "| 2026-12-06 | [c2] | t2 | s2 | o2 |\n",
        )
        fail_path = self.root / "experience" / "failures.md"
        _write_text(
            fail_path,
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | token=abc" + secret_tail + " |\n",
        )
        fail_before = fail_path.read_text(encoding="utf-8")
        sol_path = self.root / "experience" / "solutions.md"
        sol_before = sol_path.read_text(encoding="utf-8")

        res = migrate_ids(self.root, dry_run=False)
        self.assertEqual(res["status"], "REFUSED_VALIDATION")
        self.assertEqual(res["books"]["experience/failures.md"]["status"], "REFUSED_PRIVACY")
        # Per-book independence: the clean book migrates; the refused book has
        # ZERO writes (validate-then-write atomicity per book).
        self.assertEqual(res["books"]["experience/solutions.md"]["status"], "MIGRATED")
        self.assertEqual(fail_path.read_text(encoding="utf-8"), fail_before)
        self.assertIn("SOL-0001", sol_path.read_text(encoding="utf-8"))
        # The secret is never echoed into the payload or the persisted report.
        blob = json.dumps(res, ensure_ascii=False)
        self.assertNotIn(secret_tail, blob)
        reports = list((self.root / ".attic" / "reports").glob("migrate_ids_*.json"))
        self.assertTrue(reports, "migration report file expected under .attic/reports/")
        report_blob = "\n".join(p.read_text(encoding="utf-8") for p in reports)
        self.assertNotIn(secret_tail, report_blob)

        # Recovery path: fix the offending file -> re-run migrates it; the
        # already-migrated book stays UP_TO_DATE (idempotence).
        _write_text(
            fail_path,
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | o1 |\n"
            "| 2026-12-06 | [c2] | t2 | s2 | o2 |\n",
        )
        res2 = migrate_ids(self.root, dry_run=False)
        self.assertEqual(res2["status"], "MIGRATED")
        self.assertEqual(res2["books"]["experience/failures.md"]["status"], "MIGRATED")
        self.assertEqual(res2["books"]["experience/solutions.md"]["status"], "UP_TO_DATE")
        self.assertIn("FAIL-0001", fail_path.read_text(encoding="utf-8"))

    # ---- v1.4 A14 Phase-2: H19 dry-run write discipline (audit L107) ----

    def test_h19_dry_run_writes_nothing(self) -> None:
        """H19 (audit L107, «проверено»): the dry-run is the DOCUMENTED
        read-only surface (migrate_ids docstring: «stays open under deny») —
        it must write NOTHING: no ``.attic/reports/migrate_ids_*.json`` under
        Write Policy: deny, and no same-second-overwrite class. RED pre-fix:
        every dry-run persisted a report file (and a second dry-run in the
        same second overwrote it)."""
        from scripts.record_exp import migrate_ids

        _write_text(
            self.root / "experience" / "solutions.md",
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | o1 |\n",
        )
        reports_dir = self.root / ".attic" / "reports"
        before = sorted(p.name for p in reports_dir.glob("*")) if reports_dir.is_dir() else []

        res = migrate_ids(self.root, dry_run=True)
        self.assertEqual(res["status"], "DRY_RUN")
        self.assertEqual(
            res["books"]["experience/solutions.md"]["status"], "PLANNED"
        )
        self.assertIsNone(res["report_path"], "dry-run must not persist a report path")

        # A second dry-run inside the same second — the audit's overwrite class.
        res2 = migrate_ids(self.root, dry_run=True)
        self.assertEqual(res2["status"], "DRY_RUN")

        after = sorted(p.name for p in reports_dir.glob("*")) if reports_dir.is_dir() else []
        self.assertEqual(after, before, "dry-run wrote into .attic/reports/ (H19)")

    def test_h19_apply_report_unchanged_pin(self) -> None:
        """Pin (green pre- AND post-fix): the APPLY run still persists its
        report under ``.attic/reports/`` — non-dry-run behavior is UNCHANGED."""
        from scripts.record_exp import migrate_ids

        _write_text(
            self.root / "experience" / "solutions.md",
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | o1 |\n",
        )
        res = migrate_ids(self.root, dry_run=False)
        self.assertEqual(res["status"], "MIGRATED")
        self.assertIsNotNone(res["report_path"])
        reports = list((self.root / ".attic" / "reports").glob("migrate_ids_*.json"))
        self.assertTrue(reports, "apply-run report file expected under .attic/reports/")

    # ---- v1.4 Bug 6: CLI rc must reflect the library status (no rc-0 masking) ----

    def test_bug6_migrate_cli_refused_validation_exits_1(self) -> None:
        """RED for A9 item 6: the migrate-ids CLI masked library-level refusals
        — a hard-coded ``"rc": 0`` over the emitted status. REFUSED_VALIDATION
        (privacy) must exit 1 (refusal family), in JSON AND text mode, with the
        JSON rc field equal to the process rc."""
        from scripts.record_exp import main as record_main

        # Privacy refusal: a legacy book with an embedded fake secret trips the
        # migration re-sanitizer (same fixture family as the library-level
        # refusal test above).
        _write_text(
            self.root / "experience" / "failures.md",
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | token=abc" + _fake_bearer_tail() + " |\n",
        )

        out = io.StringIO()
        with redirect_stdout(out):
            rc_json = record_main(["migrate-ids", "--root", str(self.root), "--json"])
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["status"], "REFUSED_VALIDATION")
        self.assertEqual(rc_json, 1, "REFUSED_VALIDATION must exit 1, not be masked to 0")
        self.assertEqual(parsed["rc"], rc_json, "JSON rc field must equal the process rc")

        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc_text = record_main(["migrate-ids", "--root", str(self.root)])
        self.assertEqual(rc_text, 1, "text mode must exit 1 on the same refusal")

    def test_bug6_migrate_cli_refused_read_exits_1(self) -> None:
        """Companion refusal family: an undecodable book yields REFUSED_READ —
        also must exit 1 (fail-closed), never 0."""
        from scripts.record_exp import main as record_main

        (self.root / "experience" / "solutions.md").write_bytes(
            b"| Date | Category | Target | Problem | Verified Solution |\n"
            b"| --- | --- | --- | --- | --- |\n"
            b"| 2026-12-05 | [c1] | t1 | \xff\xfe | s1 |\n"
        )
        with redirect_stdout(io.StringIO()):
            rc = record_main(["migrate-ids", "--root", str(self.root), "--json"])
        self.assertEqual(rc, 1, "REFUSED_READ must exit 1, not be masked to 0")

    def test_bug6_migrate_cli_success_paths_exit_0(self) -> None:
        """Adversarial complement: the fix must not flip success/no-op statuses
        — DRY_RUN (JSON) and MIGRATED (--apply) stay rc 0 with a matching JSON
        rc field."""
        from scripts.record_exp import main as record_main

        _write_text(
            self.root / "experience" / "solutions.md",
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-05 | [c1] | t1 | s1 | o1 |\n",
        )
        out = io.StringIO()
        with redirect_stdout(out):
            rc_dry = record_main(["migrate-ids", "--root", str(self.root), "--json"])
        self.assertEqual(rc_dry, 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "DRY_RUN")

        out2 = io.StringIO()
        with redirect_stdout(out2):
            rc_apply = record_main(
                ["migrate-ids", "--root", str(self.root), "--apply", "--json"]
            )
        parsed2 = json.loads(out2.getvalue())
        self.assertEqual(rc_apply, 0)
        self.assertEqual(parsed2["status"], "MIGRATED")
        self.assertEqual(parsed2["rc"], 0)

    def test_bug6_record_cli_ok_path_rc_consistency(self) -> None:
        """Second masking site (record path JSON emission): the record CLI's
        only reachable status today is OK — pin rc 0 + JSON/process rc equality
        so the shared status→rc table cannot drift the success path."""
        from scripts.record_exp import main as record_main

        out = io.StringIO()
        with redirect_stdout(out):
            rc = record_main(
                [
                    "--root", str(self.root),
                    "--kind", "observation",
                    "--category", "rc",
                    "--target", "t",
                    "--summary", "s",
                    "--outcome", "o",
                    "--no-index", "--json",
                ]
            )
        self.assertEqual(rc, 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["status"], "OK")
        self.assertEqual(parsed["rc"], 0)

    def test_migrate_ids_detects_duplicate_ids_without_renumbering(self) -> None:
        from scripts.record_exp import migrate_ids

        _write_text(
            self.root / "archive" / "experience" / "solutions_202611.md",
            "| ID | Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| SOL-0005 | 2026-11-01 | [b] | tb | sb | ob |\n",
        )
        _write_text(
            self.root / "experience" / "solutions.md",
            "| ID | Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| SOL-0005 | 2026-12-01 | [a] | ta | sa | oa |\n"
            "| 2026-12-02 | [c] | tc | sc | oc |\n",
        )
        res = migrate_ids(self.root, dry_run=False)
        book = res["books"]["experience/solutions.md"]
        duplicates = book["duplicates"]
        self.assertEqual([d["id"] for d in duplicates], ["SOL-0005"])
        self.assertEqual(len(duplicates[0]["locations"]), 2)
        # Detection only — never auto-remap (H2 boundary: flagged, not solved).
        self.assertEqual(book["rows_assigned"], 1)  # only the ID-less row assigned
        live_text = (self.root / "experience" / "solutions.md").read_text(encoding="utf-8")
        arch_text = (self.root / "archive" / "experience" / "solutions_202611.md").read_text(encoding="utf-8")
        self.assertIn("| SOL-0005 | 2026-12-01 | [a] | ta | sa | oa |", live_text)
        self.assertIn("| SOL-0005 | 2026-11-01 | [b] | tb | sb | ob |", arch_text)
        self.assertIn("| SOL-0006 | 2026-12-02 | [c] | tc | sc | oc |", live_text)

    # ---- P4: runtime lookup index ----

    def test_runtime_index_maintained_on_record_and_rotation(self) -> None:
        from scripts.compact_memory import compact_experience
        from scripts.record_exp import record_entry

        index_path = self.root / ".attic" / "runtime" / "experience_ids.json"
        for i in (1, 2, 3):
            res = record_entry(
                self.root, kind="solution", category=f"c{i}", target=f"t{i}",
                summary=f"s{i}", outcome=f"o{i}", date_str=f"2026-12-0{i}",
                refresh_index=False,
            )
            self.assertEqual(res.get("id"), f"SOL-000{i}")
        entries = json.loads(index_path.read_text(encoding="utf-8"))["entries"]
        for i in (1, 2, 3):
            self.assertEqual(entries.get(f"SOL-000{i}"), "experience/solutions.md")

        applied = compact_experience(
            self.root, max_rows=2, keep_rows=1, dry_run=False, month_stamp="202612"
        )
        self.assertEqual(applied["status"], "COMPACTED")
        entries2 = json.loads(index_path.read_text(encoding="utf-8"))["entries"]
        self.assertEqual(entries2.get("SOL-0001"), "archive/experience/solutions_202612.md")
        self.assertEqual(entries2.get("SOL-0002"), "archive/experience/solutions_202612.md")
        self.assertEqual(entries2.get("SOL-0003"), "experience/solutions.md")


class TestIndexValidationC5(unittest.TestCase):
    """v1.4 A12 §1 (C5 — audit finding; operator scope «C3(a) + C5 + C2 +
    doc-fix», release h-83a61288a7ba): ``.attic/runtime/experience_ids.json``
    is Green-Zone writable, and ``_load_index`` must validate EVERY entry —
    str→str only, ``normalize_relpath`` normalization, and the experience-book
    allowlist (live ``experience/{solutions,failures,observations}.md`` +
    ``archive/experience/{...}_*.md``). Anything else is DROPPED (no crash —
    the bounded-scan fallback stays for the surviving entries; the index is a
    regenerable cache, so silent drop is the honest-visibility-neutral choice,
    disclosed). The three reproduced scenarios (A11 probes + guardian
    re-probes): traversal read outside the workspace · tasks/ push-exclusion
    bypass · non-string value TypeError. PIN HOME (disclosed): the fix lives
    in record_exp._load_index, the observable surface is recall — this module
    is record_exp's home; the battery stays 12.
    """

    MARKER = "OUTSIDE-LEAK-MARKER-a12"

    def _base(self, tmp: str) -> Path:
        base = Path(tmp)
        root = base / "attic"
        (root / ".attic" / "runtime").mkdir(parents=True)
        (root / "experience").mkdir(parents=True)
        (root / "experience" / "solutions.md").write_text(
            "| ID | Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- | --- |\n",
            encoding="utf-8",
        )
        return base, root

    def _poison(self, root: Path, entries: dict) -> None:
        idx = root / ".attic" / "runtime" / "experience_ids.json"
        idx.write_text(
            json.dumps({"schema": 1, "generated_utc": "2026-12-22T00:00:00Z",
                        "entries": entries}),
            encoding="utf-8",
        )

    def test_c5_traversal_entry_never_surfaces(self):
        """Scenario (a): an ``../outside`` entry must be DROPPED — content
        outside the workspace never surfaces through the index fast path."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            base, root = self._base(tmp)
            (base / "outside_secret.md").write_text(
                f"| SOL-0001 | 2026-12-01 | [c] | t | s | {self.MARKER} |\n",
                encoding="utf-8",
            )
            self._poison(root, {"SOL-0001": "../outside_secret.md"})
            out = recall_workspace(root, "SOL-0001")
            self.assertNotIn(
                self.MARKER, json.dumps(out, ensure_ascii=False),
                "traversal entry surfaced outside-workspace content",
            )

    def test_c5_tasks_bypass_entry_never_surfaces(self):
        """Scenario (b): a ``tasks/`` entry must be DROPPED — the push-
        exclusion lane stays out of recall even through a poisoned index."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            _base, root = self._base(tmp)
            self._poison(root, {"SOL-0002": "tasks/user.md"})
            (root / "tasks").mkdir(parents=True, exist_ok=True)
            (root / "tasks" / "user.md").write_text(
                f"| SOL-0002 | 2026-12-01 | [c] | t | s | {self.MARKER} |\n",
                encoding="utf-8",
            )
            out = recall_workspace(root, "SOL-0002")
            self.assertNotIn(
                self.MARKER, json.dumps(out, ensure_ascii=False),
                "tasks/ entry bypassed the push exclusion via the index",
            )

    def test_c5_non_string_value_never_crashes(self):
        """Scenario (c): a non-string value (int) must be DROPPED — no
        unhandled TypeError out of ``root_res / rel``."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            _base, root = self._base(tmp)
            self._poison(root, {"SOL-0003": 123})
            try:
                out = recall_workspace(root, "SOL-0003")
            except TypeError as exc:
                self.fail(f"unhandled TypeError from a poisoned index: {exc}")
            self.assertNotIn(self.MARKER, json.dumps(out, ensure_ascii=False))

    def test_c5_normal_entry_still_resolves(self):
        """Control (passes both eras): a canonical entry resolves exactly as
        before — the validation must not break legitimate indexes."""
        from scripts.recall import recall_workspace

        with tempfile.TemporaryDirectory() as tmp:
            _base, root = self._base(tmp)
            self._poison(root, {"SOL-0004": "experience/solutions.md"})
            (root / "experience" / "solutions.md").write_text(
                "| ID | Date | Category | Target | Problem | Verified Solution |\n"
                "| --- | --- | --- | --- | --- | --- |\n"
                f"| SOL-0004 | 2026-12-01 | [c] | t | s | {self.MARKER} |\n",
                encoding="utf-8",
            )
            out = recall_workspace(root, "SOL-0004")
            self.assertIn(self.MARKER, json.dumps(out, ensure_ascii=False))

    def test_c5_load_index_validation_unit(self):
        """Drop-behavior pin (design disclosed in the class docstring):
        the allowlist keeps live book paths + the archive ``_<month>.md``
        pattern (backslash-normalized, absolute-inside-root); it drops
        traversal, tasks/, personalization/, non-strings, absolute-OUTSIDE-
        root, and archive subdirectories. Case-variant casing is deliberately
        NOT pinned: Windows ``resolve()`` canonicalizes existing paths to the
        on-disk spelling (a case variant of a REAL book resolves to the
        canonical book — filesystem reflection, not a bypass), POSIX fails
        them closed — platform-dependent, so no pin encodes either side."""
        from scripts.record_exp import _load_index

        with tempfile.TemporaryDirectory() as tmp:
            base, root = self._base(tmp)
            outside_abs = str(base / "elsewhere.md")
            inside_abs = str(root / "experience" / "solutions.md")
            entries_in = {
                "SOL-0001": "experience/solutions.md",           # KEEP
                "FAIL-0001": "experience/failures.md",           # KEEP
                "OBS-0001": "archive/experience/observations_202611.md",  # KEEP
                "SOL-0009": "experience\\solutions.md",           # KEEP (normalized)
                "SOL-0010": inside_abs,                          # KEEP (abs inside)
                "SOL-0002": "../outside_secret.md",              # DROP traversal
                "SOL-0003": "tasks/user.md",                     # DROP allowlist
                "SOL-0004": 123,                                 # DROP non-str
                "SOL-0005": None,                                # DROP non-str
                "SOL-0006": outside_abs,                         # DROP abs outside
                "SOL-0007": "personalization/preferences.md",    # DROP privacy lane
                "SOL-0008": "archive/experience/solutions_sub/deep.md",  # DROP subdir
            }
            self._poison(root, entries_in)
            loaded = _load_index(root)
            self.assertEqual(loaded.get("SOL-0001"), "experience/solutions.md")
            self.assertEqual(loaded.get("FAIL-0001"), "experience/failures.md")
            self.assertEqual(
                loaded.get("OBS-0001"), "archive/experience/observations_202611.md"
            )
            self.assertEqual(loaded.get("SOL-0009"), "experience/solutions.md")
            self.assertEqual(loaded.get("SOL-0010"), "experience/solutions.md")
            for dropped in ("SOL-0002", "SOL-0003", "SOL-0004", "SOL-0005",
                            "SOL-0006", "SOL-0007", "SOL-0008"):
                self.assertNotIn(dropped, loaded, f"{dropped} must be dropped")
            self.assertEqual(len(loaded), 5)


# ---------------------------------------------------------------------------
# C2/H2 PHASE-2 (adjudicated packets h-6fab0e423f69 + Reading C ratification
# h-dda7583e5e06): instance codes + authorship metadata on the RECORD surface.
# PIN HOME (disclosed): experience-book issuance, identity gating, travel,
# detection, and the record-side invariance pins live HERE; the migration-
# family extensions pin in test_curate_tune_export_update.py and the recall
# extensions in test_recall.py — the battery stays 12 modules.
# ---------------------------------------------------------------------------

# Synthetic identity fixtures (privacy discipline: opaque synthetic literals).
# C2_CODE is the pinned derivation vector: sha256("inst-alpha-01")[:4].upper().
C2_LITERAL = "inst-alpha-01"
C2_CODE = "A4F0"
C2_LITERAL_BETA = "fixture-install-beta"
C2_CODE_BETA = "1879"  # sha256("fixture-install-beta")[:4].upper()

C2_HEADER6 = (
    "| ID | Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)
C2_HEADER9 = (
    "| ID | Date | Category | Target | Problem | Verified Solution "
    "| Created By | Subject | Derived From |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
)
C2_TITLE = "# Verified Solutions\n\n"


def _write_identity_page(
    root: Path,
    literal: str = C2_LITERAL,
    code: str | None = C2_CODE,
    status: str | None = "active",
    omit_code: bool = False,
) -> None:
    """Local-identity fixture page (personalization/ is gitignored — the page
    NEVER leaves the instance; F3 exclusion chain)."""
    lines = [
        "---",
        "kind: personalization",
        "last_verified: 2026-12-20",
        "---",
        "# Instance Identity — LOCAL ONLY (never leaves this workspace)",
        "",
        f"- installation_identity: {literal}",
    ]
    if not omit_code:
        lines.append(f"- instance_code: {code}")
    if status is not None:
        lines.append(f"- status: {status}")
    _write_text(root / "personalization" / "identity.md", "\n".join(lines) + "\n")


class TestC2InstanceCodesAndAuthorship(unittest.TestCase):
    """F1 compact instance codes prepend the B1 serial space without
    renumbering; F2 authorship trailing columns (created_by=code:role,
    subject, derived_from); Reading C — bare B1 issuance preserved, the CODE
    path fail-closed under IDENTITY_UNRESOLVED; F3 stamps travel with the
    data; F5 detection-only conflict reporting; R8/R9 boundaries."""

    def setUp(self) -> None:
        from scripts.init_attic import init_workspace

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _solutions_text(self) -> str:
        return (self.root / "experience" / "solutions.md").read_text(encoding="utf-8")

    @staticmethod
    def _row_cells(line: str) -> list[str]:
        stripped = line.strip()
        if stripped.startswith("|"):
            stripped = stripped[1:]
        if stripped.endswith("|"):
            stripped = stripped[:-1]
        return [c.strip() for c in stripped.split("|")]

    # ---- family (a): F1/F2 issuance stamping ----

    def test_c2_stamped_issuance_writes_composite_id_and_nine_cell_row(self) -> None:
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        res = record_entry(
            self.root, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        # F1: the instance code PREPENDS to the B1 bare serial — no renumbering.
        self.assertEqual(res["id"], f"{C2_CODE}-SOL-0001")
        self.assertIs(res["identity_unresolved"], False)
        # F2/R2: created_by = code+role (default role "agent" — task_ledger precedent).
        self.assertEqual(res["created_by"], f"{C2_CODE}:agent")
        text = self._solutions_text()
        row = next(ln for ln in text.splitlines() if f"{C2_CODE}-SOL-0001" in ln)
        cells = self._row_cells(row)
        self.assertEqual(len(cells), 9)
        # F2/R8: created_at = the EXISTING Date cell (date-only, no new column).
        self.assertEqual(cells[1], "2026-12-18")
        self.assertEqual(cells[6], f"{C2_CODE}:agent")
        self.assertEqual(cells[7], "")  # subject optional
        self.assertEqual(cells[8], "")  # derived_from optional
        # family (a): header-upgrade on stamped issuance.
        self.assertIn("| Created By | Subject | Derived From |", text)

    def test_c2_stamped_issuance_with_role_subject_and_derived_from(self) -> None:
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        res = record_entry(
            self.root, kind="solution", category="net", target="ws-01",
            summary="Problem A", outcome="Solution A",
            role="agent-dev-lead", subject="resolver-timeout",
            derived_from="SOL-0001, OBS-0002",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["created_by"], f"{C2_CODE}:agent-dev-lead")
        self.assertEqual(res["subject"], "resolver-timeout")
        self.assertEqual(res["derived_from"], "SOL-0001, OBS-0002")
        cells = self._row_cells(next(
            ln for ln in self._solutions_text().splitlines() if res["id"] in ln
        ))
        self.assertEqual(cells[6], f"{C2_CODE}:agent-dev-lead")
        self.assertEqual(cells[7], "resolver-timeout")
        self.assertEqual(cells[8], "SOL-0001, OBS-0002")

    def test_c2_header_upgrade_reaches_archives_and_bare_rows_stay_byte_stable(self) -> None:
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        bare_row = "| SOL-0042 | 2026-12-01 | [net] | ws-09 | Problem B | Solution B |\n"
        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER6 + bare_row,
        )
        _write_text(
            self.root / "archive" / "experience" / "solutions_202611.md",
            C2_TITLE + C2_HEADER6
            + "| SOL-0041 | 2026-11-15 | [net] | ws-09 | Old | Old fix |\n",
        )
        res = record_entry(
            self.root, kind="solution", category="net", target="ws-01",
            summary="Problem A", outcome="Solution A",
            date_str="2026-12-20", refresh_index=False,
        )
        # F1: the serial space is SHARED — the stamped row continues past the
        # bare max WITHOUT renumbering (SOL-0042 stays SOL-0042, byte-verbatim).
        self.assertEqual(res["id"], f"{C2_CODE}-SOL-0043")
        live = self._solutions_text()
        arch = (self.root / "archive" / "experience" / "solutions_202611.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(bare_row, live)  # P5 byte-verbatim ID row
        self.assertIn(
            "| SOL-0041 | 2026-11-15 | [net] | ws-09 | Old | Old fix |\n", arch
        )
        # R3: header-upgrade reaches live books AND archives.
        self.assertIn("| Created By | Subject | Derived From |", live)
        self.assertIn("| Created By | Subject | Derived From |", arch)

    def test_c2_no_authorship_fields_beyond_the_adjudicated_set(self) -> None:
        # family (a) NEGATIVE pins — the D2 boundary: updated_by/updated_at
        # REJECT (write-once P5); last_verified/ttl_days ADAPT-LATER (R4).
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        res = record_entry(
            self.root, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        text = self._solutions_text()
        for banned in ("updated_by", "updated_at", "last_verified", "ttl"):
            self.assertNotIn(banned, res)
            self.assertNotIn(banned, text)
        header = next(
            ln for ln in text.splitlines() if ln.startswith("| ID |")
        )
        self.assertEqual(len(self._row_cells(header)), 9)

    # ---- family (b): F1 prefix + fail-closed identity (Reading C) ----

    def test_c2_bare_issuance_without_identity_keeps_the_b1_contract(self) -> None:
        from scripts.record_exp import record_entry

        # No identity page — the B1 issuance contract holds EXACTLY
        # (ratified Reading C: row issuance never refuses for lack of identity).
        res = record_entry(
            self.root, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["id"], "SOL-0001")
        # Honest visibility — never a silent guess.
        self.assertIs(res["identity_unresolved"], True)
        self.assertIsNone(res.get("created_by"))
        row = "| SOL-0001 | 2026-12-18 | [dns] | resolver | Timeout on IPv6 | Prefer IPv4 |"
        self.assertIn(row, self._solutions_text())

    def test_c2_code_path_inputs_refuse_without_identity_zero_writes(self) -> None:
        from scripts.record_exp import IdentityUnresolved, record_entry

        before = self._solutions_text()
        with self.assertRaises(IdentityUnresolved):
            record_entry(
                self.root, kind="solution", category="dns", target="resolver",
                summary="Timeout on IPv6", outcome="Prefer IPv4",
                subject="resolver-timeout", date_str="2026-12-18", refresh_index=False,
            )
        self.assertEqual(self._solutions_text(), before)  # fail-closed: zero mutations

    def test_c2_corrupt_identity_page_fails_closed_never_guesses(self) -> None:
        from scripts.record_exp import IdentityUnresolved, record_entry

        # family (f): a tampered page (code != derivation) is CORRUPT — every
        # record call refuses; no guessing, no bare fallback over a corrupt page.
        _write_identity_page(self.root, code="FFFF")  # != sha256(C2_LITERAL)[:4]
        before = self._solutions_text()
        with self.assertRaises(IdentityUnresolved) as ctx:
            record_entry(
                self.root, kind="solution", category="dns", target="resolver",
                summary="Timeout on IPv6", outcome="Prefer IPv4",
                date_str="2026-12-18", refresh_index=False,
            )
        self.assertEqual(self._solutions_text(), before)
        # family (f): refusals name the defect — NEVER the local identity literal.
        self.assertNotIn(C2_LITERAL, str(ctx.exception))

    def test_c2_derived_code_used_when_page_omits_instance_code(self) -> None:
        from scripts.record_exp import record_entry

        _write_identity_page(self.root, omit_code=True)
        res = record_entry(
            self.root, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["id"], f"{C2_CODE}-SOL-0001")  # derived deterministically

    def test_c2_decommissioned_identity_marks_r9_gates_the_code_path(self) -> None:
        from scripts.record_exp import IdentityUnresolved, record_entry

        _write_identity_page(self.root, status="decommissioned")
        # R9: decommission = status marking — it never revokes the record path.
        # Bare B1 issuance continues; the CODE path refuses (fail-closed).
        res = record_entry(
            self.root, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertIs(res["identity_unresolved"], True)
        self.assertEqual(res["id"], "SOL-0001")
        with self.assertRaises(IdentityUnresolved):
            record_entry(
                self.root, kind="solution", category="dns", target="resolver",
                summary="Timeout again", outcome="Prefer IPv4",
                role="agent-dev-lead", date_str="2026-12-18", refresh_index=False,
            )

    def test_c2_derivation_is_deterministic_bounded_and_literal_free(self) -> None:
        from scripts.record_exp import derive_instance_code

        # F1-derivation (result-packet §4 disclosure surface): truncated sha256
        # hex, A7F3-class 4-char token; stable across runs; NO identity literal
        # embedded in the code.
        self.assertEqual(derive_instance_code(C2_LITERAL), "A4F0")  # pinned vector
        self.assertRegex(derive_instance_code(C2_LITERAL), r"^[0-9A-F]{4}$")
        self.assertEqual(
            derive_instance_code(C2_LITERAL), derive_instance_code(C2_LITERAL)
        )
        self.assertNotIn(C2_LITERAL, derive_instance_code(C2_LITERAL))
        self.assertNotEqual(
            derive_instance_code(C2_LITERAL), derive_instance_code(C2_LITERAL_BETA)
        )

    def test_c2_stamped_issuance_refuses_on_composite_collision(self) -> None:
        from scripts.record_exp import record_entry

        # F1-derivation collision handling: the bounded issuance-time scan (P4
        # pattern) refuses when the composite to be issued ALREADY exists —
        # the serial space diverging from book reality is a tamper/foreign-book
        # signal, never a silent overwrite. The mock simulates exactly that
        # divergent state (computed serial points at an existing composite).
        _write_identity_page(self.root)
        row1 = (f"| {C2_CODE}-SOL-0001 | 2026-12-01 | [net] | ws-A | A | SA "
                f"| {C2_CODE}:agent | s |  |\n")
        row2 = (f"| {C2_CODE}-SOL-0002 | 2026-12-02 | [net] | ws-A | A2 | SA2 "
                f"| {C2_CODE}:agent | s2 |  |\n")
        _write_text(self.root / "experience" / "solutions.md", C2_TITLE + C2_HEADER9 + row1 + row2)
        before = self._solutions_text()
        with mock.patch("scripts.record_exp._max_serial", return_value=1):
            with self.assertRaises(ValueError):
                record_entry(
                    self.root, kind="solution", category="net", target="ws-A",
                    summary="A3", outcome="SA3", date_str="2026-12-03", refresh_index=False,
                )
        self.assertEqual(self._solutions_text(), before)  # zero mutations

    def test_c2_cli_stamped_and_identity_refusal_paths(self) -> None:
        # CLI surface: IDENTITY_UNRESOLVED refusal rc 1 + stamped record JSON.
        script = REPO_ROOT / "scripts" / "record_exp.py"
        base_cmd = [
            sys.executable, str(script), "--root", str(self.root),
            "--kind", "solution", "--category", "dns", "--target", "resolver",
            "--summary", "Timeout on IPv6", "--outcome", "Prefer IPv4",
            "--date", "2026-12-18", "--no-index", "--json",
        ]
        # No identity yet: a code-path input refuses rc 1 with zero writes.
        proc = subprocess.run(
            base_cmd + ["--subject", "resolver-timeout"],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "IDENTITY_UNRESOLVED")
        # With identity: the stamped record lands rc 0 with the full payload.
        _write_identity_page(self.root)
        proc = subprocess.run(
            base_cmd + ["--role", "agent-dev-lead", "--subject", "resolver-timeout",
                        "--derived-from", "SOL-0001"],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["id"], f"{C2_CODE}-SOL-0001")
        self.assertEqual(payload["created_by"], f"{C2_CODE}:agent-dev-lead")
        self.assertEqual(payload["subject"], "resolver-timeout")
        self.assertEqual(payload["derived_from"], "SOL-0001")
        # family (f): a CORRUPT page refuses even a bare call — and the refusal
        # never echoes the local identity literal.
        _write_identity_page(self.root, code="FFFF")
        proc = subprocess.run(base_cmd, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "IDENTITY_UNRESOLVED")
        self.assertNotIn(C2_LITERAL, proc.stdout + proc.stderr)

    # ---- family (c): F3 travel (git exchange + copy-restore) ----

    def test_c2_stamps_survive_git_exchange_round_trip(self) -> None:
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        res = record_entry(
            self.root, kind="solution", category="net", target="ws-01",
            summary="Problem A", outcome="Solution A",
            role="agent-dev-lead", subject="resolver-timeout",
            derived_from="SOL-0001", date_str="2026-12-20", refresh_index=False,
        )
        stamped_line = next(
            ln for ln in self._solutions_text().splitlines() if res["id"] in ln
        )

        # Hive OFF: OS-temp local git fixtures ONLY — no network, no push machinery.
        def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
            return subprocess.run(
                ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@local",
                 "-c", "core.autocrlf=false", *args],
                cwd=str(cwd or self.root), capture_output=True, text=True, timeout=120,
            )

        self.assertEqual(_git("init", "-q").returncode, 0)
        self.assertEqual(_git("add", "-A").returncode, 0)
        self.assertEqual(_git("commit", "-q", "-m", "fixture").returncode, 0)
        clone = Path(self._tmp.name) / "clone"
        proc = _git("clone", "-q", str(self.root), str(clone), cwd=Path(self._tmp.name))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        clone_text = (clone / "experience" / "solutions.md").read_text(encoding="utf-8")
        # F3 «метки ездят с данными»: the stamps travel through the exchange.
        self.assertIn(stamped_line, clone_text)
        # Serials are not renumbered by the round-trip (the ID travels verbatim).
        self.assertIn(res["id"], clone_text)
        # F3 identity-page side: the LOCAL page NEVER leaves the instance.
        self.assertFalse((clone / "personalization" / "identity.md").exists())

    def test_c2_stamps_survive_copy_restore_serial_space_continues(self) -> None:
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        res = record_entry(
            self.root, kind="solution", category="net", target="ws-01",
            summary="Problem A", outcome="Solution A",
            role="agent-dev-lead", subject="resolver-timeout",
            date_str="2026-12-20", refresh_index=False,
        )
        stamped_line = next(
            ln for ln in self._solutions_text().splitlines() if res["id"] in ln
        )
        # Copy-restore: the book lands in a fresh identity-free workspace.
        restored = Path(self._tmp.name) / "restored"
        _write_text(restored / "experience" / "solutions.md", self._solutions_text())
        rec = record_entry(
            restored, kind="solution", category="net", target="ws-02",
            summary="Problem B", outcome="Solution B",
            date_str="2026-12-21", refresh_index=False,
        )
        self.assertEqual(rec["status"], "OK")
        self.assertIs(rec["identity_unresolved"], True)
        # The shared serial space continues past the restored composite max —
        # no renumbering, no duplicate serial.
        self.assertEqual(rec["id"], "SOL-0002")
        text = (restored / "experience" / "solutions.md").read_text(encoding="utf-8")
        self.assertIn(stamped_line, text)  # the stamp traveled through the copy
        self.assertIn(
            "| SOL-0002 | 2026-12-21 | [net] | ws-02 | Problem B | Solution B |", text
        )

    def test_c2_reimport_recognizes_composite_ids_does_not_duplicate_rows(self) -> None:
        from scripts.record_exp import migrate_ids

        # family (c) ID-keyed recognition: foreign stamped rows are recognized
        # BY ID and pass through VERBATIM (never re-serialized); only truly
        # ID-less legacy rows receive new local serials.
        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER6
            + f"| {C2_CODE}-SOL-0007 | 2026-12-01 | [net] | ws-A | Problem A "
            + f"| Solution A | {C2_CODE}:agent | subj-a |  |\n"
            + "| SOL-0008 | 2026-12-02 | [net] | ws-B | Problem B | Solution B |\n"
            + "| 2026-12-03 | [misc] | ws-C | Problem C | Solution C |\n",
        )
        res = migrate_ids(self.root, dry_run=False)
        book = res["books"]["experience/solutions.md"]
        self.assertEqual(book["rows_assigned"], 1)  # ONLY the ID-less row
        text = self._solutions_text()
        # The foreign composite keeps its ID — recognized, not re-serialized.
        self.assertIn(f"| {C2_CODE}-SOL-0007 | 2026-12-01 |", text)
        self.assertIn("| SOL-0008 | 2026-12-02 |", text)
        # The legacy row continues past the composite-aware serial space.
        self.assertIn("| SOL-0009 | 2026-12-03 |", text)

    # ---- family (d): F5 detection (detection-only) ----

    def test_c2_contradictory_claims_report_both_sources_never_resolve(self) -> None:
        from scripts.record_exp import migrate_ids

        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER9
            + f"| {C2_CODE}-SOL-0001 | 2026-12-01 | [net] | ws-01 | Problem A "
            + f"| Solution A | {C2_CODE}:agent | resolver-timeout |  |\n"
            + f"| {C2_CODE_BETA}-SOL-0002 | 2026-12-02 | [net] | ws-01 | Problem A "
            + f"| Solution B | {C2_CODE_BETA}:agent | resolver-timeout |  |\n",
        )
        before = self._solutions_text()
        res = migrate_ids(self.root, dry_run=False)
        book = res["books"]["experience/solutions.md"]
        contradictions = book["contradictions"]
        self.assertEqual(len(contradictions), 1)
        entry = contradictions[0]
        self.assertEqual(entry["subject"], "resolver-timeout")
        expected = sorted([f"{C2_CODE}-SOL-0001", f"{C2_CODE_BETA}-SOL-0002"])
        self.assertEqual(entry["sources"], expected)
        # «последняя правка ≠ истина» — both sources live; NOTHING auto-resolved.
        self.assertIn("detection", entry["resolution"])
        self.assertEqual(self._solutions_text(), before)  # byte-identical: no edits

    def test_c2_equal_serials_across_codes_normal_and_serial_space_sees_composites(self) -> None:
        from scripts.record_exp import migrate_ids, record_entry

        _write_identity_page(self.root)
        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER9
            + f"| {C2_CODE}-SOL-0042 | 2026-12-01 | [net] | ws-A | A | SA "
            + f"| {C2_CODE}:agent | s1 |  |\n"
            + f"| {C2_CODE_BETA}-SOL-0042 | 2026-12-02 | [net] | ws-B | B | SB "
            + f"| {C2_CODE_BETA}:agent | s2 |  |\n",
        )
        res = migrate_ids(self.root, dry_run=False)
        book = res["books"]["experience/solutions.md"]
        # F5(i): equal serials under DIFFERENT instance codes = normal honest
        # exchange — the equal-serial detector no longer misfires on merges.
        self.assertEqual(book["duplicates"], [])
        # The serial space spans composites: the next stamped issuance continues.
        nxt = record_entry(
            self.root, kind="solution", category="net", target="ws-A",
            summary="C", outcome="SC", date_str="2026-12-20", refresh_index=False,
        )
        self.assertEqual(nxt["id"], f"{C2_CODE}-SOL-0043")

    def test_c2_equal_composite_fires_the_regression_alarm(self) -> None:
        from scripts.record_exp import migrate_ids

        # F5(i): post-F1 an equal FULL composite is impossible from honest
        # issuance — its presence is a tampering/foreign-book regression alarm.
        dup = (f"| {C2_CODE}-SOL-0042 | 2026-12-01 | [net] | ws-A | A | SA "
               f"| {C2_CODE}:agent | s |  |\n")
        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER9 + dup + dup,
        )
        res = migrate_ids(self.root, dry_run=False)
        book = res["books"]["experience/solutions.md"]
        duplicates = book["duplicates"]
        self.assertEqual([d["id"] for d in duplicates], [f"{C2_CODE}-SOL-0042"])
        self.assertEqual(duplicates[0]["kind"], "composite")
        self.assertEqual(len(duplicates[0]["locations"]), 2)
        # Detection only — rows are never renumbered or edited (H2 boundary).
        self.assertEqual(self._solutions_text().count(f"{C2_CODE}-SOL-0042"), 2)

    def test_c2_bare_duplicates_keep_reporting_with_kind(self) -> None:
        from scripts.record_exp import migrate_ids

        _write_text(
            self.root / "archive" / "experience" / "solutions_202611.md",
            C2_TITLE + C2_HEADER6
            + "| SOL-0005 | 2026-11-01 | [b] | tb | sb | ob |\n",
        )
        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER6
            + "| SOL-0005 | 2026-12-01 | [a] | ta | sa | oa |\n"
            + "| 2026-12-02 | [c] | tc | sc | oc |\n",
        )
        res = migrate_ids(self.root, dry_run=False)
        book = res["books"]["experience/solutions.md"]
        duplicates = book["duplicates"]
        self.assertEqual([d["id"] for d in duplicates], ["SOL-0005"])
        self.assertEqual(duplicates[0]["kind"], "bare")
        self.assertEqual(book["rows_assigned"], 1)

    # ---- family (f): adversarial ----

    def test_c2_stamped_issuance_refuses_malformed_header_arity(self) -> None:
        from scripts.record_exp import record_entry

        malformed = (
            "| ID | Date | Category | Target | Problem | Verified Solution | Extra |\n"
            "| --- | --- | --- | --- | --- | --- | --- |\n"
        )
        _write_text(self.root / "experience" / "solutions.md", C2_TITLE + malformed)
        _write_identity_page(self.root)
        before = self._solutions_text()
        # Stamped issuance requires a well-formed 6- or 9-column header — a
        # malformed arity refuses fail-closed (the existing refuse-or-migrate
        # discipline extends, never weakens).
        with self.assertRaises(ValueError):
            record_entry(
                self.root, kind="solution", category="dns", target="resolver",
                summary="Timeout on IPv6", outcome="Prefer IPv4",
                date_str="2026-12-18", refresh_index=False,
            )
        self.assertEqual(self._solutions_text(), before)  # zero writes

    def test_c2_legacy_book_discipline_unchanged_and_advises(self) -> None:
        from scripts.record_exp import record_entry

        # family (f): the EXISTING legacy discipline holds under C2 — a 5-column
        # book keeps the 5-cell append + migrate_recommended advisory; the
        # identity_unresolved advisory rides along (honest visibility).
        legacy = Path(self._tmp.name) / "legacy"
        legacy.mkdir(parents=True)
        _write_text(
            legacy / "experience" / "solutions.md",
            "| Date | Category | Target | Problem | Verified Solution |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 2026-12-01 | [x] | t | s | o |\n",
        )
        res = record_entry(
            legacy, kind="solution", category="new", target="t2",
            summary="s2", outcome="o2", date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertTrue(res["migrate_recommended"])
        self.assertIs(res["identity_unresolved"], True)
        self.assertIsNone(res.get("id"))
        self.assertIn("| 2026-12-18 | [new] | t2 | s2 | o2 |\n",
                      (legacy / "experience" / "solutions.md").read_text(encoding="utf-8"))

    def test_c2_p5_id_rows_byte_verbatim_through_every_c2_operation(self) -> None:
        # family (f) P5: ID rows (bare AND composite) survive dry-run, apply,
        # and detection BYTE-VERBATIM; only ID-less legacy rows are assigned.
        from scripts.record_exp import migrate_ids

        bare_row = "| SOL-0042 | 2026-12-01 | [net] | ws-09 | Problem B | Solution B |\n"
        comp_row = (f"| {C2_CODE}-SOL-0043 | 2026-12-02 | [net] | ws-A | Problem A "
                    f"| Solution A | {C2_CODE}:agent | subj |  |\n")
        _write_text(
            self.root / "experience" / "solutions.md",
            C2_TITLE + C2_HEADER6 + comp_row + bare_row
            + "| 2026-12-03 | [misc] | ws-C | Problem C | Solution C |\n",
        )
        _write_text(
            self.root / "archive" / "experience" / "solutions_202611.md",
            C2_TITLE + C2_HEADER6
            + "| SOL-0041 | 2026-11-15 | [net] | ws-09 | Old | Old fix |\n",
        )
        dry = migrate_ids(self.root, dry_run=True)
        self.assertEqual(dry["books"]["experience/solutions.md"]["status"], "PLANNED")
        live = self._solutions_text()
        self.assertIn(bare_row, live)
        self.assertIn(comp_row.rstrip("\n"), live)
        done = migrate_ids(self.root, dry_run=False)
        book = done["books"]["experience/solutions.md"]
        self.assertEqual(book["rows_assigned"], 1)  # only the ID-less row
        live = self._solutions_text()
        self.assertIn(bare_row, live)  # P5: byte-verbatim
        self.assertIn(comp_row.rstrip("\n"), live)
        self.assertIn(
            "| SOL-0041 | 2026-11-15 | [net] | ws-09 | Old | Old fix |",
            (self.root / "archive" / "experience" / "solutions_202611.md")
            .read_text(encoding="utf-8"),
        )
        # The legacy row continues past the composite-aware serial space.
        self.assertIn("| SOL-0044 | 2026-12-03 |", live)

    # ---- family (g): R8 ----

    def test_c2_record_surface_adds_no_new_timestamp_fields(self) -> None:
        # R8: the Date cell stays date-only and the record surface gains NO new
        # timestamp column (created_at = the existing Date cell; the new UTC
        # ISO-8601 timestamps live on the migration side — pinned in the
        # migration-family module).
        from scripts.record_exp import record_entry

        _write_identity_page(self.root)
        res = record_entry(
            self.root, kind="solution", category="dns", target="resolver",
            summary="Timeout on IPv6", outcome="Prefer IPv4",
            date_str="2026-12-18", refresh_index=False,
        )
        self.assertEqual(res["id"], f"{C2_CODE}-SOL-0001")
        text = self._solutions_text()
        header = next(ln for ln in text.splitlines() if ln.startswith("| ID |"))
        self.assertNotIn("Created At", header)
        self.assertNotIn("created_at", header)
        cells = self._row_cells(
            next(ln for ln in text.splitlines() if res["id"] in ln)
        )
        self.assertRegex(cells[1], r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------------------
# D2/R2 PHASE-2 (adjudicated packet h-c21f0e2eb3b5): carry-over 1 (H6-C1 —
# _ROTATED_ID_RE composite-awareness + the canonical-key build) and the H4-B
# risk-#6 discipline (book frontmatter tolerated by ALL table parsers —
# pinned BEFORE any frontmatter-consuming surgery).
# ---------------------------------------------------------------------------

R2_BOOK_HDR = (
    "# Verified Solutions\n\n"
    "intro line\n\n"
    "| ID | Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)

R2_BOOK_FM = "---\nlast_verified: 2026-01-01\nttl_days: 7\n---\n"


class TestR2RotationCompositeSync(unittest.TestCase):
    """H6-C1: rotated COMPOSITE rows repoint their canonical index entries to
    the archive rel (the bare-key build drops the code today; index canonicals
    carry it). The BARE-row repoint is the green-through guard."""

    def test_rotation_repoints_composite_and_bare_index_entries(self):
        from scripts.compact_memory import compact_experience

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            (root / ".attic" / "runtime").mkdir(parents=True)
            rows = (
                "| A4F0-SOL-0001 | 2026-12-01 | [net] | ws-01 | Composite issue | Composite fix |\n"
                + "".join(
                    f"| SOL-{i:04d} | 2026-12-01 | [net] | ws-01 | Issue {i} | Fix {i} |\n"
                    for i in range(2, 7)
                )
            )
            (root / "experience" / "solutions.md").write_text(R2_BOOK_HDR + rows, encoding="utf-8")
            index_path = root / ".attic" / "runtime" / "experience_ids.json"
            index_path.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "entries": {
                            "A4F0-SOL-0001": "experience/solutions.md",
                            "SOL-0002": "experience/solutions.md",
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            result = compact_experience(
                root, max_rows=5, keep_rows=2, dry_run=False, month_stamp="202612"
            )
            self.assertEqual(result["status"], "COMPACTED")
            entries = json.loads(index_path.read_text(encoding="utf-8"))["entries"]
            arch_rel = "archive/experience/solutions_202612.md"
            self.assertEqual(entries["SOL-0002"], arch_rel)  # bare guard (works today)
            self.assertEqual(entries["A4F0-SOL-0001"], arch_rel)  # COMPOSITE — the fix
            archive = (root / arch_rel).read_text(encoding="utf-8")
            self.assertIn("| A4F0-SOL-0001 |", archive)  # P5: rows move VERBATIM
            live = (root / "experience" / "solutions.md").read_text(encoding="utf-8")
            self.assertNotIn("A4F0-SOL-0001", live)
            self.assertIn("SOL-0005", live)


class TestR2BookFrontmatterTolerance(unittest.TestCase):
    """H4-B risk #6: book frontmatter is IGNORED by every table parser —
    pinned BEFORE any frontmatter-consuming surgery. The hypothesis verifies
    TRUE by construction (green-from-start characterization guards by design;
    the RED side of the family lives in test_recall (freshness consumption))."""

    def test_table_parsers_ignore_book_frontmatter(self):
        from scripts.build_index import _iter_unfenced_lines
        from scripts.compact_memory import _parse_experience_table
        from scripts.recall import _collect_experience_candidates, _scan_book_file

        row = ("| SOL-0001 | 2026-12-01 | [net] | ws-01 | Timeout issue "
               "| Fix applied |\n")
        plain = R2_BOOK_HDR + row
        fm = R2_BOOK_FM + plain
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            book = root / "experience" / "solutions.md"

            book.write_text(fm, encoding="utf-8")
            skipped: list = []
            cands_fm = _collect_experience_candidates(root, skipped)
            book.write_text(plain, encoding="utf-8")
            cands_plain = _collect_experience_candidates(root, skipped)
            self.assertEqual(cands_fm, cands_plain)  # 1) candidate collection
            self.assertEqual(len(cands_fm), 1)

            book.write_text(fm, encoding="utf-8")
            c1, d1 = _scan_book_file(
                root, "experience/solutions.md", "SOL", "solution",
                "PREVIOUS SOLUTIONS", {("SOL", 1)}, skipped,
            )  # 2) bounded-scan path
            self.assertEqual(len(c1), 1)
            self.assertEqual(d1, {"SOL-0001": "experience/solutions.md"})

            h_plain, d_plain, _ = _parse_experience_table(plain)  # 3) compact parser
            h_fm, d_fm, _ = _parse_experience_table(fm)
            self.assertEqual(d_plain, d_fm)  # data rows identical
            self.assertIn("---", h_fm[0])  # fm rides header_lines (documented)

            self.assertIn("---", _iter_unfenced_lines(fm))  # 4) pass-through

    def test_compact_rotation_preserves_book_frontmatter(self):
        from scripts.compact_memory import compact_experience

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "experience").mkdir(parents=True)
            rows = "".join(
                f"| SOL-{i:04d} | 2026-12-01 | [net] | ws-01 | Issue {i} | Fix {i} |\n"
                for i in range(1, 7)
            )
            (root / "experience" / "solutions.md").write_text(
                R2_BOOK_FM + R2_BOOK_HDR + rows, encoding="utf-8"
            )
            result = compact_experience(
                root, max_rows=5, keep_rows=2, dry_run=False, month_stamp="202612"
            )
            self.assertEqual(result["status"], "COMPACTED")
            live = (root / "experience" / "solutions.md").read_text(encoding="utf-8")
            self.assertTrue(live.startswith("---\nlast_verified:"))  # fm survives
            self.assertNotIn("SOL-0001", live)  # rotation happened
            archive = (root / "archive" / "experience" / "solutions_202612.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("SOL-0001", archive)


class TestWritePolicyLibraryEnforcementA4(unittest.TestCase):
    """Assignment 4 (library enforcement; h-a4a3426c8e96 / A1 h-5254293b255a).

    s4 experience/triage/compact mutator gates are FAIL-CLOSED: a bare library
    call (no confirm, no env) under an ACTIVE deny ``policies/work.md`` is
    REFUSED before any mutation; the READ-ONLY dry-run paths stay open (nothing
    to refuse); an authorized posture carries the write-log fragment. Rides this
    existing module — the battery stays 12.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "attic"
        from scripts.init_attic import init_workspace

        init_workspace(self.root, harness="codex")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_entry_bare_refused_under_deny(self) -> None:
        from scripts.record_exp import record_entry

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = record_entry(
                self.root,
                kind="observation",
                category="c",
                target="t",
                summary="s",
                outcome="o",
            )
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_promote_probe_bare_refused_under_deny(self) -> None:
        from scripts.triage_incident import promote_probe

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = promote_probe(self.root, probe_id="DIAG-001", fix_plan="fix")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_migrate_ids_apply_bare_refused_under_deny(self) -> None:
        from scripts.record_exp import migrate_ids

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = migrate_ids(self.root, dry_run=False)
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_compact_experience_apply_bare_refused_under_deny(self) -> None:
        from scripts.compact_memory import compact_experience

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = compact_experience(self.root, dry_run=False, month_stamp="202612")
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_readonly_dry_run_paths_stay_open_under_deny(self) -> None:
        # Adversarial boundary: the read-only dry-run paths are NOT gated.
        from scripts.compact_memory import compact_experience
        from scripts.record_exp import migrate_ids

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            dry_mig = migrate_ids(self.root, dry_run=True)
            dry_compact = compact_experience(
                self.root, dry_run=True, month_stamp="202612"
            )
        self.assertNotEqual(dry_mig.get("status"), "REFUSED_WRITE_POLICY")
        self.assertNotEqual(dry_compact.get("status"), "REFUSED_WRITE_POLICY")

    def test_authorized_record_entry_carries_fragment(self) -> None:
        from scripts.record_exp import record_entry

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            res = record_entry(
                self.root,
                kind="observation",
                category="c",
                target="t",
                summary="s",
                outcome="o",
            )
        self.assertEqual(res["status"], "OK", res)
        self.assertEqual(res.get("write_authorization"), "env")

    # ---- A16 (wave 6, operator ruling (a)): the triage trio joins the s4 ----
    # gate family. JC-5-shape library enforcement: a bare call refuses BEFORE
    # any book read or mutation (the ordering pins below prove it — an
    # UNKNOWN_PROBE would mean the read ran first); confirm carries the
    # authorization (env deliberately empty); the CLI legs gate + pass
    # confirm through (two-layer, the promote branch precedent).

    def test_open_probe_bare_refused_under_deny(self) -> None:
        from scripts.triage_incident import open_probe

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = open_probe(
                self.root, hypothesis="A16 RED", discriminator="A16 disc"
            )
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_record_evidence_bare_refused_under_deny(self) -> None:
        # Gate-first ordering: the refusal precedes the probe-existence check
        # (UNKNOWN_PROBE would prove the book read ran ungated first).
        from scripts.triage_incident import record_evidence

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = record_evidence(
                self.root, probe_id="DIAG-999", evidence="A16 RED evidence"
            )
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_close_probe_bare_refused_under_deny(self) -> None:
        from scripts.triage_incident import close_probe

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            res = close_probe(
                self.root, probe_id="DIAG-999", resolution="A16 RED resolution"
            )
        self.assertEqual(res["status"], "REFUSED_WRITE_POLICY", res)

    def test_trio_authorized_legs_under_deny_env(self) -> None:
        # confirm=True carries the authorization (env deliberately empty):
        # the open -> evidence -> close lifecycle succeeds under deny.
        from scripts.triage_incident import close_probe, open_probe, record_evidence

        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            opened = open_probe(
                self.root, hypothesis="A16 authorized", discriminator="A16 disc",
                confirm=True,
            )
            self.assertEqual(opened["status"], "OK", opened)
            ev = record_evidence(
                self.root, probe_id=opened["probe_id"], evidence="A16 observed",
                confirm=True,
            )
            self.assertEqual(ev["status"], "OK", ev)
            closed = close_probe(
                self.root, probe_id=opened["probe_id"], resolution="A16 resolved",
                confirm=True,
            )
            self.assertEqual(closed["status"], "CLOSED", closed)

    def test_trio_cli_refusal_and_passthrough_under_deny(self) -> None:
        # CLI legs (two-layer): bare probe -> refusal rc=1 + zero mutations;
        # --confirm-write passes the gate through to the library (OK rc=0).
        # record-evidence/close-probe bare refusals carry the same
        # gate-first status (REFUSED_WRITE_POLICY, never UNKNOWN_PROBE).
        import scripts.triage_incident as triage_mod

        tasks_path = self.root / "experience" / "tasks.md"
        before_text = tasks_path.read_text(encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out), redirect_stderr(err):
                rc = triage_mod.main(
                    [
                        "probe", "--root", str(self.root),
                        "--hypothesis", "A16 CLI", "--discriminator", "A16 disc",
                        "--json",
                    ]
                )
        self.assertEqual(rc, 1, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(tasks_path.read_text(encoding="utf-8"), before_text)

        out_ev, err_ev = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out_ev), redirect_stderr(err_ev):
                rc_ev = triage_mod.main(
                    [
                        "record-evidence", "--root", str(self.root),
                        "--id", "DIAG-999", "--evidence", "A16 RED", "--json",
                    ]
                )
        self.assertEqual(rc_ev, 1, err_ev.getvalue())
        self.assertEqual(json.loads(out_ev.getvalue())["status"], "REFUSED_WRITE_POLICY")

        out_cl, err_cl = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out_cl), redirect_stderr(err_cl):
                rc_cl = triage_mod.main(
                    [
                        "close-probe", "--root", str(self.root),
                        "--id", "DIAG-999", "--resolution", "A16 RED", "--json",
                    ]
                )
        self.assertEqual(rc_cl, 1, err_cl.getvalue())
        self.assertEqual(json.loads(out_cl.getvalue())["status"], "REFUSED_WRITE_POLICY")

        # Authorized passthrough leg: the CLI gate opens, the library confirm
        # kwarg carries the same authorization -> OK rc=0.
        out_ok, err_ok = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            with redirect_stdout(out_ok), redirect_stderr(err_ok):
                rc_ok = triage_mod.main(
                    [
                        "probe", "--root", str(self.root),
                        "--hypothesis", "A16 CLI authorized",
                        "--discriminator", "A16 disc", "--confirm-write", "--json",
                    ]
                )
        self.assertEqual(rc_ok, 0, err_ok.getvalue())
        self.assertEqual(json.loads(out_ok.getvalue())["status"], "OK")


class TestIdentityPageParsing(unittest.TestCase):
    """A24 fold — v1.4 auditor finding #2 (HANDOFF.ru.md §2; operator word
    «делаем всё по отчету» 2026-12-24; citation rides the wave RESULT):
    the identity page is parsed LINE-BY-LINE. The auditor defect class: a
    MULTILINE regex whose whitespace class after the colon swallows the
    newline, so the NEXT line's text becomes the "identity literal" — an
    empty scaffold page therefore issues a STRUCTURAL pseudo-code (identical
    across independent books: two empty pages produced the SAME CODE-SOL-0001)
    and resets the identity_unresolved advisory. Folded from the external
    harness review_checks.py (meaning preserved; the auditor file stays
    untouched, outside the repo); the migration leg runs a fresh Python
    process through the real CLI (report acceptance step 1)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()

    def _book(self, label: str, identity: str | None = None) -> Path:
        from scripts.init_attic import init_workspace
        from scripts.record_exp import build_identity_scaffold, derive_instance_code

        root = self.base / label
        self.assertEqual(init_workspace(root, harness="codex")["status"], "OK")
        page = root / "personalization" / "identity.md"
        page.parent.mkdir(exist_ok=True, parents=True)
        text = build_identity_scaffold()
        if identity is not None:
            text = text.replace(
                "- installation_identity:", "- installation_identity: " + identity
            )
            text = text.replace(
                "- instance_code:",
                "- instance_code: " + derive_instance_code(identity),
            )
        page.write_text(text, encoding="utf-8")
        return root

    def _add_solution(self, root: Path, label: str) -> dict:
        from scripts.record_exp import record_entry

        data = record_entry(
            root, kind="solution", category="work", target="asset",
            summary="fixture " + label, outcome="fixture solved", confirm=True,
        )
        self.assertEqual(data["status"], "OK", data)
        return data

    def test_empty_identity_stays_unresolved(self) -> None:
        """Auditor fold #2a: two independent books carrying the SAME empty
        scaffold page must BOTH stay UNRESOLVED — no shared structural
        pseudo-code, no cleared advisory (harness: two empty books issued
        identical CODE-SOL-0001 pre-fix)."""
        from scripts.record_exp import resolve_identity

        a, b = self._book("A"), self._book("B")
        rows = [self._add_solution(w, w.name) for w in (a, b)]
        for w, row in zip((a, b), rows):
            with self.subTest(book=w.name, issued=row["id"]):
                self.assertIsNone(resolve_identity(w)[0], "empty page got a code")
                self.assertTrue(row["identity_unresolved"])

    def test_identity_after_real_migration(self) -> None:
        """Auditor fold #2b: the REAL migrate-plan/migrate-apply deploys the
        empty scaffold page — post-migration issuance must stay UNRESOLVED
        (no guessing, no foreign code/author, no cleared advisory)."""
        w = self.base / "book"
        from scripts.init_attic import init_workspace

        self.assertEqual(init_workspace(w, harness="codex")["status"], "OK")
        self._add_solution(w, "before")
        plan_path = self.base / "migration.json"
        program = REPO_ROOT / "scripts" / "update_attic.py"
        for cmd, extra in (
            ("migrate-plan", ["--out", str(plan_path)]),
            ("migrate-apply", ["--plan", str(plan_path), "--confirm-write"]),
        ):
            proc = subprocess.run(
                [sys.executable, "-B", str(program), cmd, "--target", str(w),
                 "--source", str(REPO_ROOT), "--json", *extra],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=str(REPO_ROOT), timeout=300,
            )
            result = json.loads(proc.stdout)
            if result["status"] == "UP_TO_DATE":
                break
            self.assertEqual(
                result["status"],
                "PLANNED" if cmd == "migrate-plan" else "MIGRATED",
                result,
            )
        row = self._add_solution(w, "after")
        self.assertTrue(row["identity_unresolved"], row["id"])

    def test_line_based_parsing_adversarial_cases(self) -> None:
        """Same-phase adversarial family (report §2 case list): the correct
        pair resolves; a mismatched instance_code FAILS CLOSED (corruption
        semantics unchanged); empty/missing/whitespace/duplicate/CRLF/
        inactive variants stay honest UNRESOLVED — never a guess, never the
        next line's content."""
        from scripts.record_exp import (
            IdentityUnresolved,
            build_identity_scaffold,
            derive_instance_code,
            resolve_identity,
        )

        counter = {"n": 0}

        def page_with(mutate) -> Path:
            counter["n"] += 1
            root = self._book(f"adv{counter['n']}")
            page = root / "personalization" / "identity.md"
            page.write_text(mutate(build_identity_scaffold()), encoding="utf-8")
            return root

        good = derive_instance_code("fixture-X")
        filled = (
            lambda t: t.replace(
                "- installation_identity:", "- installation_identity: fixture-X"
            ).replace("- instance_code:", f"- instance_code: {good}")
        )
        # (1) correct pair — the resolved path still works (invariant guard).
        r = page_with(filled)
        self.assertEqual(resolve_identity(r), (good, None))
        # (2) mismatched code — fail-closed corruption class (invariant guard).
        r = page_with(
            lambda t: t.replace(
                "- installation_identity:", "- installation_identity: fixture-X"
            ).replace("- instance_code:", "- instance_code: FFFF")
        )
        with self.assertRaises(IdentityUnresolved):
            resolve_identity(r)
        # (3) empty template — UNRESOLVED (the auditor's core case).
        r = page_with(lambda t: t)
        self.assertIsNone(resolve_identity(r)[0])
        # (4) missing field line entirely — UNRESOLVED (invariant guard).
        r = page_with(lambda t: t.replace("- installation_identity:\n", ""))
        self.assertIsNone(resolve_identity(r)[0])
        # (5) whitespace-only value — UNRESOLVED, never the next line.
        r = page_with(
            lambda t: t.replace(
                "- installation_identity:", "- installation_identity:    "
            )
        )
        self.assertIsNone(resolve_identity(r)[0], "whitespace value resolved")
        # (6) CRLF page — the correct pair still resolves (invariant guard).
        r = page_with(filled)
        crlf = r / "personalization" / "identity.md"
        crlf.write_bytes(crlf.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(resolve_identity(r), (good, None), "CRLF page misparsed")
        # (7) duplicate field lines — ambiguous, fail-closed UNRESOLVED.
        r = page_with(
            lambda t: t.replace(
                "- installation_identity:",
                "- installation_identity: fixture-X\n- installation_identity: fixture-Y",
            )
        )
        self.assertIsNone(resolve_identity(r)[0], "duplicate field guessed")
        # (8) inactive installation — UNRESOLVED with the status reason (the
        #     page carries a VALID identity so the status branch is reached).
        r = page_with(
            lambda t: filled(t).replace("- status: active", "- status: decommissioned")
        )
        code, reason = resolve_identity(r)
        self.assertIsNone(code)
        self.assertIn("not active", reason or "")
        # (9) identity present, code line EMPTY — the derivation still
        #     governs (existing contract preserved, invariant guard).
        r = page_with(
            lambda t: t.replace(
                "- installation_identity:", "- installation_identity: fixture-X"
            )
        )
        self.assertEqual(resolve_identity(r), (good, None))


if __name__ == "__main__":
    unittest.main()
