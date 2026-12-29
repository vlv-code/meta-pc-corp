import json
import re
import subprocess
import sys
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


class TestCommonHelpers(unittest.TestCase):
    def test_constants_and_time_helpers(self):
        from scripts._common import ATTIC_DIR, SCHEMA_VERSION, today_iso, utc_now_iso

        self.assertEqual(ATTIC_DIR, ".attic")
        self.assertEqual(SCHEMA_VERSION, 1)
        self.assertRegex(today_iso(), r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(utc_now_iso(), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_parse_frontmatter_extracts_scalars_lists_and_quotes(self):
        from scripts._common import parse_frontmatter

        raw = (
            "---\n"
            "kind: source-recipe\n"
            "read_only: true\n"
            "archived: false\n"
            "ttl_days: 30\n"
            "offset: -5\n"
            "last_verified: 2026-12-17\n"
            "quoted_bool: \"true\"\n"
            "quoted_int: '30'\n"
            "quoted_colon: \"a: b\"\n"
            "tags: [ad, inventory]\n"
            "empty_list: []\n"
            "---\n"
            "# Title\nBody\n"
        )
        meta, body = parse_frontmatter(raw)
        self.assertEqual(meta["kind"], "source-recipe")
        self.assertIs(meta["read_only"], True)
        self.assertIs(meta["archived"], False)
        self.assertEqual(meta["ttl_days"], 30)
        self.assertEqual(meta["offset"], -5)
        self.assertEqual(meta["last_verified"], "2026-12-17")
        self.assertEqual(meta["quoted_bool"], "true")
        self.assertEqual(meta["quoted_int"], "30")
        self.assertEqual(meta["quoted_colon"], "a: b")
        self.assertEqual(meta["tags"], ["ad", "inventory"])
        self.assertEqual(meta["empty_list"], [])
        self.assertTrue(body.startswith("# Title"))

    def test_parse_frontmatter_multiline_lists_and_crlf(self):
        from scripts._common import parse_frontmatter

        raw = (
            "---\r\n"
            "name: test-item\r\n"
            "items:\r\n"
            "  - first\r\n"
            "  - \"second: item\"\r\n"
            "  - 42\r\n"
            "---\r\n"
            "Body text\r\n"
        )
        meta, body = parse_frontmatter(raw)
        self.assertEqual(meta["name"], "test-item")
        self.assertEqual(meta["items"], ["first", "second: item", 42])
        self.assertEqual(body, "Body text\n")

    def test_parse_frontmatter_without_frontmatter(self):
        from scripts._common import parse_frontmatter

        raw = "# Plain Markdown\nNo frontmatter here.\n"
        meta, body = parse_frontmatter(raw)
        self.assertEqual(meta, {})
        self.assertEqual(body, raw)

    def test_normalize_relpath_normalizes_backslashes_and_rejects_traversal(self):
        from scripts._common import normalize_relpath

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(normalize_relpath("inbox\\note.md", root), "inbox/note.md")
            self.assertEqual(normalize_relpath("sub/../inbox/note.md", root), "inbox/note.md")
            with self.assertRaises(ValueError):
                normalize_relpath("../outside.txt", root)
            outside_abs = root.parent / "outside.txt"
            with self.assertRaises(ValueError):
                normalize_relpath(outside_abs, root)

    def test_atomic_write_text_creates_parents_and_writes_lf(self):
        from scripts._common import atomic_write_text

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "dir" / "note.md"
            atomic_write_text(target, "line1\nline2\n")
            raw_bytes = target.read_bytes()
            self.assertEqual(raw_bytes, b"line1\nline2\n")
            atomic_write_text(target, "updated\n")
            self.assertEqual(target.read_bytes(), b"updated\n")
            leftovers = [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_find_attic_root(self):
        from scripts._common import ATTIC_DIR, find_attic_root

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            # Mode 1: .attic/attic.json
            attic1 = base / "attic1"
            (attic1 / ATTIC_DIR).mkdir(parents=True)
            (attic1 / ATTIC_DIR / "attic.json").write_text("{}", encoding="utf-8")
            nested1 = attic1 / "knowledge" / "org"
            nested1.mkdir(parents=True)
            self.assertEqual(find_attic_root(nested1), attic1)

            # Mode 2: policies/boundaries.md + .attic/
            attic2 = base / "attic2"
            (attic2 / ATTIC_DIR).mkdir(parents=True)
            (attic2 / "policies").mkdir(parents=True)
            (attic2 / "policies" / "boundaries.md").write_text("# Boundaries\n", encoding="utf-8")
            nested2 = attic2 / "inbox"
            nested2.mkdir(parents=True)
            self.assertEqual(find_attic_root(nested2), attic2)

            # Outside any attic
            outside = base / "plain"
            outside.mkdir()
            self.assertIsNone(find_attic_root(outside))


class TestDualProfilePrivacy(unittest.TestCase):
    def test_corp_attic_allows_internal_infra_but_marks_review_categories(self):
        from scripts._privacy import classify, sanitize_or_refuse

        corp_ip = "10." + "20.30.40"
        corp_dns = "dc01." + "corp." + "local"
        unc_path = "\\\\" + "filesrv01\\it\\scripts"
        win_user = "C:\\" + "Users\\jdoe\\work"
        posix_user = "/ho" + "me/jdoe/work"
        temp_path = "/tm" + "p/tmpAbCdEf12"
        host = "DESKTOP" + "-AB12CD3"

        corp_text = (
            f"DC {corp_dns} at {corp_ip} share {unc_path} "
            f"from {win_user} or {posix_user} tmp {temp_path} on {host}"
        )
        findings = classify(corp_text, profile="corp-attic")
        blocking = [f for f in findings if f.severity == "BLOCK"]
        self.assertEqual(blocking, [])

        acct = "CORP" + "\\jdoe"
        email = "jdoe@" + "corp-domain.org"
        sess = "sess" + "_abc123def"
        review_text = f"Owner {acct} ({email}) session {sess}"
        review_findings = classify(review_text, profile="corp-attic")
        self.assertEqual(
            {f.category for f in review_findings},
            {"DOMAIN_ACCOUNT", "EMAIL", "SESSION_ID"},
        )
        self.assertTrue(all(f.severity == "REVIEW" for f in review_findings))

        out_text, out_findings = sanitize_or_refuse(corp_text, profile="corp-attic")
        self.assertEqual(out_text, corp_text)
        self.assertEqual(out_findings, [])

    def test_corp_attic_refuses_secrets_without_echo(self):
        from scripts._privacy import PrivacyRefusal, sanitize_or_refuse

        secret = "ghp_" + "1234567890abcdef1234567890abcdef1234"
        with self.assertRaises(PrivacyRefusal) as ctx:
            sanitize_or_refuse(f"{'api'}_token = '{secret}'\n", profile="corp-attic")
        self.assertIsInstance(ctx.exception, ValueError)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertTrue(any(f.category == "CREDENTIAL" for f in ctx.exception.findings))

        pem_secret = "AAAA" + "FAKEKEYDATA12345"
        pem = (
            "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n"
            f"{pem_secret}\n"
            "-----END " + "OPENSSH PRIVATE KEY-----\n"
        )
        with self.assertRaises(PrivacyRefusal) as pem_ctx:
            sanitize_or_refuse(pem, profile="corp-attic")
        self.assertNotIn(pem_secret, str(pem_ctx.exception))
        self.assertTrue(any(f.category == "PRIVATE_KEY" for f in pem_ctx.exception.findings))

    def test_portable_export_blocks_and_redacts_deterministically(self):
        from scripts._privacy import classify, redact, sanitize_or_refuse

        ip1 = "10." + "20.30.40"
        dns1 = "dc01." + "corp." + "local"
        acct1 = "CORP" + "\\jdoe"
        win_path = "C:\\" + "Users\\jdoe\\work"
        temp_path = "C:\\" + "Users\\jdoe\\App" + "Data\\Local\\Temp\\build1"
        unc = "\\\\" + "filesrv01\\it\\scripts"
        email1 = "jdoe@" + "corp-domain.org"
        sess1 = "sess" + "_xyz987654"

        corp_text = (
            f"Connect to {ip1} ({dns1}) and repeat {ip1} "
            f"using {acct1} from {win_path} temp {temp_path} "
            f"share {unc} host filesrv01 mail {email1} id {sess1}"
        )
        findings = classify(corp_text, profile="portable-export")
        blocking_cats = {f.category for f in findings if f.severity == "BLOCK"}
        self.assertTrue(
            {
                "INTERNAL_IP",
                "INTERNAL_DNS",
                "DOMAIN_ACCOUNT",
                "LOCAL_USER_PATH",
                "LOCAL_TEMP_PATH",
                "UNC_PATH",
                "HOSTNAME",
            }.issubset(blocking_cats)
        )
        review_cats = {f.category for f in findings if f.severity == "REVIEW"}
        self.assertEqual(review_cats, {"EMAIL", "SESSION_ID"})

        redacted, _ = redact(corp_text, profile="portable-export")
        for sensitive in (ip1, dns1, acct1, "C:\\" + "Users\\jdoe", unc, "filesrv01", email1, sess1):
            self.assertNotIn(sensitive, redacted)
        self.assertEqual(redacted.count("<SERVER_01>"), 2)
        self.assertIn("<USER_01>", redacted)
        self.assertIn("<LOCAL_USER_HOME>", redacted)
        self.assertIn("<LOCAL_TEMP>", redacted)
        self.assertIn("<UNC_SHARE>", redacted)
        self.assertIn("<EMAIL_01>", redacted)
        self.assertIn("<SESSION_01>", redacted)

        sanitized, _ = sanitize_or_refuse(corp_text, profile="portable-export")
        self.assertEqual(sanitized, redacted)

    def test_portable_export_redact_refuses_secrets(self):
        from scripts._privacy import PrivacyRefusal, redact

        token = "sk-" + "proj1234567890abcdef1234567890"
        with self.assertRaises(PrivacyRefusal) as ctx:
            redact(f"OpenAI key {token}", profile="portable-export")
        self.assertNotIn(token, str(ctx.exception))

    def test_allowlist_and_code_fp_resistance(self):
        from scripts._privacy import classify

        safe_text = (
            "Doc IPs 192.0.2.10, 198.51.100.20, 203.0.113.30 and loopback 127.0.0.1\n"
            "Emails: user@example.com, ci@sub.example.org, qa@dummy.test, x@a.invalid\n"
            "Code: token = hashlib.sha256(x)\n"
            "Const: secret = __ZERO_DEPTH__\n"
            "Attr: self.LOCAL = True\n"
        )
        self.assertEqual(classify(safe_text, profile="portable-export"), [])

    def test_unknown_profile_fails_closed(self):
        from scripts._privacy import classify

        with self.assertRaises(ValueError):
            classify("hello", profile="unknown-profile")

    def test_internal_dns_email_does_not_leak_local_part(self):
        from scripts._privacy import classify, redact

        corp_email = "ivan.petrov@" + "dc01." + "corp." + "local"
        corp_email2 = "jdoe@" + "company." + "corp"

        attic_findings = classify(corp_email, profile="corp-attic")
        self.assertEqual(len(attic_findings), 1)
        self.assertEqual(attic_findings[0].category, "EMAIL")
        self.assertEqual(attic_findings[0].severity, "REVIEW")

        redacted, export_findings = redact(
            f"{corp_email} and {corp_email2}", profile="portable-export"
        )
        self.assertEqual(redacted, "<EMAIL_01> and <EMAIL_02>")
        self.assertNotIn("ivan.petrov", redacted)
        self.assertNotIn("jdoe", redacted)
        self.assertEqual([f.category for f in export_findings], ["EMAIL", "EMAIL"])

    def test_url_with_port_and_at_in_path_not_flagged_as_credential(self):
        from scripts._privacy import classify

        safe_url1 = "https://api.example.com:8443/users/user@example.com"
        safe_url2 = "http://localhost:3000/@scope/pkg"
        self.assertEqual(classify(f"{safe_url1} {safe_url2}", profile="portable-export"), [])

        cred_url = "https://" + "svc_user:" + "s3cr3tPass@" + "api.example.com/v1"
        cred_findings = classify(cred_url, profile="corp-attic")
        self.assertEqual([f.category for f in cred_findings], ["CREDENTIAL"])

    def test_local_user_path_does_not_swallow_prose_or_punctuation(self):
        from scripts._privacy import redact

        p_jdoe = "C:\\" + "Users\\jdoe"
        prose_out, _ = redact(f"{p_jdoe} or C:\\Temp\\x", profile="portable-export")
        self.assertEqual(prose_out, "<LOCAL_USER_HOME> or C:\\Temp\\x")

        punct_in = f"({p_jdoe}), [{p_jdoe}]; \"{p_jdoe}\": '{p_jdoe}'"
        punct_out, _ = redact(punct_in, profile="portable-export")
        self.assertEqual(
            punct_out,
            "(<LOCAL_USER_HOME>), [<LOCAL_USER_HOME>]; \"<LOCAL_USER_HOME>\": '<LOCAL_USER_HOME>'",
        )

        multi_word = "C:\\" + "Users\\John Doe\\Documents"
        multi_out, _ = redact(multi_word, profile="portable-export")
        self.assertEqual(multi_out, "<LOCAL_USER_HOME>\\Documents")

    def test_domain_account_wrapper_parity_exclusion_class_with_documented_misses(self):
        """Wrapper-1.0.1 parity contract (adjudicated 2026-12-18, packet h-cb5023c835c3).

        The post-backslash exclusion is the wrapper's letter-escape class
        ``[nrtux'"0_]``: a user part starting with any of those characters is
        treated as an escape (or markdown ``\\_``), not an account, and PASSES
        the rule. This is a DOCUMENTED MISS CLASS (honest-security-boundaries
        North Star): real accounts such as CORP\\root or CORP\\netops are
        invisible to product DOMAIN_ACCOUNT detection under parity; the
        wrapper-side corpus and human review remain the backstop. Canonical
        accounts (user part starting with any other character) still block
        and redact.
        """
        from scripts._privacy import classify, redact

        # Wrapper illustrative literal shapes (wrapper scripts/_privacy.py
        # L162/L173 comment prose) pass the product rule in both profiles.
        for literal in (r"DOMAIN\user", r"DOMAIN\name", r"DOMAIN\txt"):
            self.assertEqual(classify(literal, profile="corp-attic"), [], literal)
            self.assertEqual(classify(literal, profile="portable-export"), [], literal)

        # Escape false-positive class keeps passing (pre-existing assertion).
        escapes = r'ERR\n ERR\r\n ERR\t" ERR\x0a ERR\u0020'
        self.assertEqual(classify(escapes, profile="portable-export"), [])

        # Documented miss class: user part starting with each excluded char.
        misses = [
            "CORP" + "\\user01",  # u
            "CORP" + "\\root",  # r
            "CORP" + "\\tadmin",  # t
            "CORP" + "\\rsmith",  # r
            "CORP" + "\\netops",  # n
            "CORP" + "\\xport",  # x
            "CORP" + "\\'svcacct",  # '
            "CORP" + '\\"nameacct',  # "
            "CORP" + "\\_svc",  # _
            "CORP" + "\\01adm",  # 0
        ]
        for acct in misses:
            for profile in ("corp-attic", "portable-export"):
                cats = {f.category for f in classify(acct, profile=profile)}
                self.assertNotIn("DOMAIN_ACCOUNT", cats, f"{acct!r} in {profile}")

        # Negatives STILL block: canonical account class.
        acct = "CORP" + "\\jdoe"
        attic_f = classify(acct, profile="corp-attic")
        self.assertEqual([(f.category, f.severity) for f in attic_f], [("DOMAIN_ACCOUNT", "REVIEW")], acct)
        export_f = classify(acct, profile="portable-export")
        self.assertEqual([(f.category, f.severity) for f in export_f], [("DOMAIN_ACCOUNT", "BLOCK")], acct)
        redacted, _ = redact(acct, profile="portable-export")
        self.assertEqual(redacted, "<USER_01>", acct)

        # Adversarial boundaries: other non-excluded user-part starts block.
        for other in ("CORP" + "\\svc-backup", "ACME" + "\\Adm01", "WORKGROUP" + "\\j.doe"):
            export_other = classify(other, profile="portable-export")
            self.assertIn("DOMAIN_ACCOUNT", {f.category for f in export_other}, other)

        # One-letter user parts still never match ({2,}).
        for short in ("CORP" + "\\j", "ACME" + "\\a"):
            short_f = classify(short, profile="portable-export")
            self.assertNotIn("DOMAIN_ACCOUNT", {f.category for f in short_f}, short)

        # Lowercase-domain path fragments still never match.
        for frag in ("cache\\meta-project", "resources\\glm", "workgroup\\steve"):
            frag_f = classify(frag, profile="portable-export")
            self.assertNotIn("DOMAIN_ACCOUNT", {f.category for f in frag_f}, frag)


class TestCheckPrivacyCLI(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"), *args],
            capture_output=True,
            text=True,
        )

    def test_cli_json_blocks_secret_and_never_echoes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "leak.md"
            secret_body = "AAAA" + "FAKEKEYDATA12345"
            secret = (
                "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n"
                f"{secret_body}\n"
                "-----END " + "OPENSSH PRIVATE KEY-----\n"
            )
            p.write_text(secret, encoding="utf-8")
            proc = self._run_cli("--profile", "corp-attic", "--path", str(p), "--json")
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn(secret_body, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "BLOCK")
            self.assertEqual(payload["profile"], "corp-attic")
            self.assertEqual(payload["scanned_files"], 1)
            self.assertTrue(any(f["category"] == "PRIVATE_KEY" for f in payload["findings"]))

    def test_cli_clean_file_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "clean.md"
            p.write_text("# Clean doc\nNo secrets or internal infra.\n", encoding="utf-8")
            proc = self._run_cli("--profile", "portable-export", "--path", str(p), "--json")
            self.assertEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(payload["scanned_files"], 1)

    def test_cli_privacy_waive_works_for_non_secret_and_never_waives_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            waived_ip = Path(tmp) / "waived_ip.md"
            ip = "10." + "20.30.40"
            waived_ip.write_text(
                f"Host {ip}  # PRIVACY-WAIVE: INTERNAL_IP\n", encoding="utf-8"
            )
            proc_ok = self._run_cli(
                "--profile", "portable-export", "--path", str(waived_ip), "--json"
            )
            self.assertEqual(proc_ok.returncode, 0)
            payload_ok = json.loads(proc_ok.stdout)
            self.assertEqual(payload_ok["status"], "CLEAN")
            self.assertEqual(payload_ok["findings"][0]["severity"], "INFO")

            waived_secret = Path(tmp) / "waived_secret.md"
            secret = "ghp_" + "1234567890abcdef1234567890abcdef1234"
            waived_secret.write_text(
                f"{'api'}_token = '{secret}'  # PRIVACY-WAIVE: CREDENTIAL\n",
                encoding="utf-8",
            )
            proc_block = self._run_cli(
                "--profile", "corp-attic", "--path", str(waived_secret), "--json"
            )
            self.assertEqual(proc_block.returncode, 1)
            self.assertNotIn(secret, proc_block.stdout + proc_block.stderr)
            payload_block = json.loads(proc_block.stdout)
            self.assertEqual(payload_block["status"], "BLOCK")

    def test_cli_binary_file_skipped_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_file = Path(tmp) / "data.bin"
            bin_file.write_bytes(b"\x00\x01\x02\xff\xfehello")
            proc = self._run_cli(
                "--profile", "portable-export", "--path", str(bin_file), "--json"
            )
            self.assertEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(payload["scanned_files"], 0)

    def test_cli_audit_tree_non_git_skips_workspace_and_superpowers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "knowledge").mkdir()
            (root / "workspace").mkdir()
            (root / ".superpowers").mkdir()
            ip = "192." + "168.10.20"
            (root / "knowledge" / "clean.md").write_text("Clean note\n", encoding="utf-8")
            (root / "workspace" / "scratch.md").write_text(f"IP {ip}\n", encoding="utf-8")
            (root / ".superpowers" / "brief.md").write_text(f"IP {ip}\n", encoding="utf-8")

            proc = self._run_cli(
                "--profile", "portable-export", "--audit-tree", "--root", str(root), "--json"
            )
            self.assertEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(payload["scanned_files"], 1)

    def test_cli_staged_in_git_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            ip = "10." + "11.12.13"
            target = root / "note.md"
            target.write_text(f"Server {ip}\n", encoding="utf-8")
            subprocess.run(["git", "add", "note.md"], cwd=str(root), check=True, capture_output=True)

            proc = self._run_cli(
                "--profile", "portable-export", "--staged", "--root", str(root), "--json"
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "BLOCK")

    def test_cli_missing_path_exits_two(self):
        proc = self._run_cli("--path", "/nonexistent/path/for/privacy_test.md")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("PRIVACY-ERROR", proc.stderr)


class TestExportVerificationGate(unittest.TestCase):
    """Step 15 (backlog §5): the export-verification gate posture.

    Final export verification must NOT honor PRIVACY-WAIVE markers and must
    treat REVIEW categories (EMAIL, SESSION_ID, DOMAIN_ACCOUNT) as blocking —
    the stricter posture for external transmission. Repo-internal audit
    waiver behavior stays unchanged. ``--include-untracked`` complements
    tracked audit mode with non-gitignored untracked files; walk mode ignores
    .gitignore entirely (documented distinction).
    """

    REPO = Path(__file__).resolve().parents[1]

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        cmd = [sys.executable, str(self.REPO / "scripts" / "check_privacy.py"), *args]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(self.REPO),
        )

    def test_export_verification_ignores_waiver_and_blocks_review_categories(self):
        with tempfile.TemporaryDirectory() as tmp:
            ip = "192." + "168.55.66"
            email = "probe" + "@acme-internal.org"
            session = "sess_" + "ion_gate01"
            dom_user = "CORP" + "\\" + "gateuser"
            candidate = Path(tmp) / "export_candidate.md"
            candidate.write_text(
                f"Host {ip}  # PRIVACY-WAIVE: INTERNAL_IP\n"
                f"Mail {email}  # PRIVACY-WAIVE: EMAIL\n"
                f"Token {session}  # PRIVACY-WAIVE: SESSION_ID\n"
                f"Owner {dom_user}  # PRIVACY-WAIVE: DOMAIN_ACCOUNT\n",
                encoding="utf-8",
            )

            # Repo-internal audit posture: waivers honored (legacy behavior kept)
            proc = self._run_cli(
                "--profile", "portable-export", "--path", str(candidate), "--json"
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(len(payload["findings"]), 4)
            self.assertTrue(all(f.get("waived") for f in payload["findings"]))

            # Final export verification posture: waivers disabled, REVIEW blocking
            proc_ev = self._run_cli(
                "--profile",
                "portable-export",
                "--export-verification",
                "--path",
                str(candidate),
                "--json",
            )
            self.assertEqual(proc_ev.returncode, 1)
            payload_ev = json.loads(proc_ev.stdout)
            self.assertEqual(payload_ev["status"], "BLOCK")
            self.assertEqual(len(payload_ev["findings"]), 4)
            for f in payload_ev["findings"]:
                self.assertEqual(f["severity"], "BLOCK", f)
                self.assertNotIn("waived", f)
                self.assertNotEqual(f["action"], "WAIVED-INLINE")
            cats = {f["category"] for f in payload_ev["findings"]}
            self.assertEqual(
                cats, {"INTERNAL_IP", "EMAIL", "SESSION_ID", "DOMAIN_ACCOUNT"}
            )
            self.assertTrue(payload_ev["export_verification"])

    def test_include_untracked_covers_untracked_but_respects_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(
                ["git", "init"], cwd=str(root), check=True, capture_output=True
            )
            ip = "10." + "99.88.77"
            (root / ".gitignore").write_text("ignored.md\n", encoding="utf-8")
            (root / "tracked.md").write_text("Clean tracked note\n", encoding="utf-8")
            (root / "notes.md").write_text(f"Untracked IP {ip}\n", encoding="utf-8")
            (root / "ignored.md").write_text(f"Ignored IP {ip}\n", encoding="utf-8")
            subprocess.run(
                ["git", "add", ".gitignore", "tracked.md"],
                cwd=str(root),
                check=True,
                capture_output=True,
            )

            proc = self._run_cli(
                "--profile", "portable-export", "--audit-tree", "--root", str(root), "--json"
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["audit_mode"], "tracked")
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(payload["scanned_files"], 2)

            proc_u = self._run_cli(
                "--profile",
                "portable-export",
                "--audit-tree",
                "--include-untracked",
                "--root",
                str(root),
                "--json",
            )
            self.assertEqual(proc_u.returncode, 1, proc_u.stderr)
            payload_u = json.loads(proc_u.stdout)
            self.assertEqual(payload_u["audit_mode"], "tracked+untracked")
            self.assertEqual(payload_u["status"], "BLOCK")
            finding_files = {f["file"] for f in payload_u["findings"]}
            self.assertIn("notes.md", finding_files)
            self.assertNotIn("ignored.md", finding_files)

    def test_walk_mode_ignores_gitignore_include_untracked_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)  # NOT a git repo -> walk fallback
            ip = "172." + "16.44.33"
            (root / ".gitignore").write_text("ignored.md\n", encoding="utf-8")
            (root / "notes.md").write_text(f"Walk IP {ip}\n", encoding="utf-8")
            (root / "ignored.md").write_text(f"Ignored IP {ip}\n", encoding="utf-8")

            proc = self._run_cli(
                "--profile",
                "portable-export",
                "--audit-tree",
                "--include-untracked",
                "--root",
                str(root),
                "--json",
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["audit_mode"], "walk")
            self.assertEqual(proc.returncode, 1)
            finding_files = {f["file"] for f in payload["findings"]}
            self.assertEqual(finding_files, {"notes.md", "ignored.md"})


class TestPrivatePIITwoTier(unittest.TestCase):
    """v1.2 §A (s1): two-tier PII ethics + secret-coverage extension.

    Binding intent (operator annotation 1, anonymized per privacy rule 16):
    BUSINESS context (roles, departments, office addresses) is legitimate
    attic knowledge and push-eligible; PRIVATE-tier forms (home address with
    apartment, private mobile numbers) are absolutely inadmissible → new
    category ``PRIVATE_PII`` with BLOCK / REFUSE-WRITE posture in BOTH
    profiles. REVIEW tiers (DOMAIN_ACCOUNT, EMAIL, SESSION_ID) keep their
    posture — no escalation.

    Fixture discipline: every private-form literal is SPLIT at its detection
    adjacency so this test source never contains a contiguous matchable form
    (the product gate scans the tracked tree — same convention as the
    existing split corp-data fixtures).
    """

    # -- fixtures (runtime values; sources are split-concatenated) ----------

    @staticmethod
    def addr_street_form() -> str:
        # Full residential address: street + house number + apartment.
        return "адрес: ул. " + "Центр" + "альная, д. " + "7, кв. " + "12"

    @staticmethod
    def addr_residence_verb_form() -> str:
        # Residence-verb form: «живёт/проживает на …» + street + house + apartment.
        return "проживает на " + "улице " + "Лугов" + "ой, дом " + "3, кв. " + "14"

    @staticmethod
    def phone_prefixed() -> str:
        # Private mobile form: +7 trunk prefix, 9XX area code, spaced separators.
        return "+7 916 " + "123-45-67"

    @staticmethod
    def phone_bare() -> str:
        # Private mobile form: 8 trunk prefix, compact 11-digit shape.
        return "8" + "9161234567"

    @staticmethod
    def business_guard_text() -> str:
        # BUSINESS tier: role prose + OFFICE address (no apartment) +
        # quarterly-report prose + corporate LANDLINE. Must NOT trip
        # PRIVATE_PII in either profile.
        return (
            "Начальник отдела ведёт складской учёт; офис на пр-те "
            + "Тверская, д. "
            + "12; ежеквартальный отчёт за 1-й "
            + "квартал 2026; приёмная +7 "
            + "495 123-45-67"
        )

    @staticmethod
    def env_secret_prefix_form() -> str:
        # .env-style SECRET_-prefixed name assignment (quoted value).
        return "SECRET_" + "SALT = '" + "value123" + "456'"

    @staticmethod
    def env_secret_suffix_form() -> str:
        # .env-style underscore-suffix name (SIGNING + _KEY), quoted value.
        return "SIGNING_" + "KEY = '" + "abc123" + "def456" + "ghi'"

    @staticmethod
    def env_secret_plain_form() -> str:
        # .env-style plain secret name assignment (quoted value).
        return "MY_" + "SECRET = '" + "abc123" + "def456'"

    @staticmethod
    def benign_slug_group_key_constant() -> str:
        # Code constant: ACL group-name key assignment with a quoted
        # lowercase slug value — identifier-shaped, NOT secret material
        # (the s1 gate-run false-positive class).
        return "AG_" + "GROUP_KEY = " + "\"meta-pc-corp-" + "guard\""

    @staticmethod
    def benign_slug_secret_label_constant() -> str:
        # Code constant: SECRET_-prefixed display label with a slug value.
        return "SECRET_" + "DISPLAY = \"attic-" + "marker\""

    @staticmethod
    def opaque_single_word_secret_form() -> str:
        # Control: opaque single-word quoted value — must stay refused
        # (the slug exclusion is narrow: multi-segment labels only).
        return "SIGNING_" + "KEY = 'sword" + "fish'"

    # -- PRIVATE_PII: refusal in corp-attic ---------------------------------

    def test_private_pii_address_forms_refuse_write_in_corp_attic(self):
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        for label, text in (
            ("street", self.addr_street_form()),
            ("residence-verb", self.addr_residence_verb_form()),
        ):
            with self.subTest(form=label):
                findings = classify(text, profile="corp-attic")
                pii = [f for f in findings if f.category == "PRIVATE_PII"]
                self.assertTrue(pii, f"no PRIVATE_PII finding for {label} form")
                self.assertTrue(all(f.severity == "BLOCK" for f in pii))
                self.assertTrue(all(f.action == "REFUSE-WRITE" for f in pii))
                self.assertTrue(all(len(f.digest8) == 8 for f in pii))
                with self.assertRaises(PrivacyRefusal) as ctx:
                    sanitize_or_refuse(text, profile="corp-attic")
                self.assertTrue(
                    any(f.category == "PRIVATE_PII" for f in ctx.exception.findings)
                )
                # Never-echo discipline: the raw form never appears in the refusal.
                self.assertNotIn("Лугов", str(ctx.exception))
                self.assertNotIn("Центр", str(ctx.exception))

    def test_private_pii_mobile_forms_refuse_write_in_corp_attic(self):
        from scripts._privacy import PrivacyRefusal, sanitize_or_refuse

        for label, text in (
            ("prefixed", self.phone_prefixed()),
            ("bare", self.phone_bare()),
        ):
            with self.subTest(form=label):
                with self.assertRaises(PrivacyRefusal) as ctx:
                    sanitize_or_refuse(f"личный контакт: {text}\n", profile="corp-attic")
                self.assertTrue(
                    any(f.category == "PRIVATE_PII" for f in ctx.exception.findings)
                )

    # -- PRIVATE_PII: block in portable-export -------------------------------

    def test_private_pii_blocks_in_portable_export(self):
        from scripts._privacy import PrivacyRefusal, classify, redact, sanitize_or_refuse

        text = self.addr_street_form()
        findings = classify(text, profile="portable-export")
        pii = [f for f in findings if f.category == "PRIVATE_PII"]
        self.assertTrue(pii)
        self.assertTrue(all(f.severity == "BLOCK" for f in pii))
        with self.assertRaises(PrivacyRefusal):
            redact(text, profile="portable-export")
        with self.assertRaises(PrivacyRefusal):
            sanitize_or_refuse(text, profile="portable-export")

    # -- BUSINESS tier false-positive guards (adversarial) -------------------

    def test_business_tier_prose_passes_both_profiles(self):
        from scripts._privacy import classify, sanitize_or_refuse

        text = self.business_guard_text()
        for profile in ("corp-attic", "portable-export"):
            with self.subTest(profile=profile):
                findings = classify(text, profile=profile)
                self.assertEqual(
                    [f for f in findings if f.category == "PRIVATE_PII"],
                    [],
                    "business prose must not trip PRIVATE_PII",
                )
        out_text, out_findings = sanitize_or_refuse(text, profile="corp-attic")
        self.assertEqual(out_text, text)
        self.assertEqual(out_findings, [])

    def test_office_address_landline_and_quarter_prose_not_flagged(self):
        from scripts._privacy import classify

        guards = (
            "офис на пр-те Тверская, д. " + "12",
            "приёмная +7 " + "495 123-45-67",
            "отчёт за 1-й " + "квартал 2026 года",
            "заказ " + "art. 916-123-45-67 отдел" + "а склада",
        )
        for text in guards:
            with self.subTest(guard=text[:24]):
                findings = classify(text, profile="corp-attic")
                self.assertEqual([f for f in findings if f.category == "PRIVATE_PII"], [])

    # -- secret coverage extension -------------------------------------------

    def test_env_style_secret_names_and_provider_prefixes_refuse(self):
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        for label, text, category in (
            ("secret-prefix-name", self.env_secret_prefix_form(), "CREDENTIAL"),
            ("underscore-suffix-name", self.env_secret_suffix_form(), "CREDENTIAL"),
            ("plain-secret-name", self.env_secret_plain_form(), "CREDENTIAL"),
            ("sk-prefix", "sk-" + "projAbCdEf123456XyZ78901", "CREDENTIAL"),
            ("akia-prefix", "AKIA" + "IOSFODNN7EXAMPLE", "CREDENTIAL"),
        ):
            with self.subTest(form=label):
                findings = classify(text, profile="corp-attic")
                self.assertTrue(
                    any(f.category == category for f in findings),
                    f"no {category} finding for {label}",
                )
                with self.assertRaises(PrivacyRefusal):
                    sanitize_or_refuse(text, profile="corp-attic")

    def test_identifier_shaped_slug_values_not_credentialed(self):
        # s1 gate-run false-positive class: code constants whose NAME ends
        # in a secret-family suffix but whose quoted value is an
        # identifier-shaped slug (multi-segment lowercase label — group
        # names, display labels) are NOT secret material; the curated S1/S2
        # families exclude that value shape at pattern level. Control:
        # opaque single-word quoted values stay refused (exclusion is
        # narrow — multi-segment labels only).
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        for label, text in (
            ("group-key constant", self.benign_slug_group_key_constant()),
            ("secret-label constant", self.benign_slug_secret_label_constant()),
        ):
            with self.subTest(form=label):
                findings = classify(text, profile="corp-attic")
                self.assertEqual(
                    [f for f in findings if f.category == "CREDENTIAL"],
                    [],
                    f"CREDENTIAL false positive for {label}",
                )
        with self.subTest(form="opaque-control"):
            control = self.opaque_single_word_secret_form()
            findings = classify(control, profile="corp-attic")
            self.assertTrue(
                any(f.category == "CREDENTIAL" for f in findings),
                "opaque single-word secret value must stay refused",
            )
            with self.assertRaises(PrivacyRefusal):
                sanitize_or_refuse(control, profile="corp-attic")

    def test_refuse_categories_semantics(self):
        from scripts._privacy import REFUSE_CATEGORIES, SECRET_CATEGORIES

        # Secrets keep their exact identity; PRIVATE_PII joins the refusal
        # set WITHOUT becoming a "secret" category (ethics distinction).
        self.assertEqual(SECRET_CATEGORIES, frozenset({"PRIVATE_KEY", "CREDENTIAL"}))
        self.assertIn("PRIVATE_PII", REFUSE_CATEGORIES)
        self.assertNotIn("PRIVATE_PII", SECRET_CATEGORIES)
        self.assertTrue(SECRET_CATEGORIES <= REFUSE_CATEGORIES)

    # -- deliverable surfaces -------------------------------------------------

    def test_privacy_policy_page_exists_with_two_tier_content(self):
        page = REPO_ROOT / "templates" / "policies" / "privacy.md"
        self.assertTrue(page.is_file(), "templates/policies/privacy.md missing")
        text = page.read_text(encoding="utf-8")
        self.assertIn("PRIVATE_PII", text)
        self.assertIn("BUSINESS", text)
        self.assertIn("PRIVATE", text)
        self.assertIn("corporate ethics", text)
        # Honest-boundary statement present (regex detects forms, not biography).
        self.assertRegex(text.lower(), r"honest boundary")

    def test_both_manuals_carry_the_principle(self):
        product = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("PRIVATE_PII", product)
        self.assertRegex(product, r"Zero secrets")
        deployed = (REPO_ROOT / "templates" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("PRIVATE_PII", deployed)


class TestHivePushProfile(unittest.TestCase):
    """v1.2 §D (s4, packet h-d6812b999686): the ``hive-push`` THIRD profile —
    the push-stage second filter inside the EXISTING engine (no parallel
    scanner). Posture (spec §4.3 + annotation 1): the refusal set (secrets +
    PRIVATE_PII) BLOCKs exactly like corp-attic; business context is ALLOWED
    (it is the point of the hive push — «внутрянка» base); REVIEW tiers stay
    non-blocking (reported, never blocking)."""

    def test_hive_push_joins_the_profile_tuple(self):
        from scripts._privacy import PROFILES

        self.assertEqual(PROFILES, ("corp-attic", "portable-export", "hive-push"))

    def test_private_tier_blocks_in_hive_push(self):
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        for label, text in (
            ("street-address", TestPrivatePIITwoTier.addr_street_form()),
            ("private-mobile", TestPrivatePIITwoTier.phone_prefixed()),
        ):
            with self.subTest(label=label):
                findings = classify(text, profile="hive-push")
                self.assertTrue(
                    any(
                        f.category == "PRIVATE_PII"
                        and f.severity == "BLOCK"
                        and f.action == "REFUSE-WRITE"
                        for f in findings
                    ),
                )
                with self.assertRaises(PrivacyRefusal):
                    sanitize_or_refuse(text, profile="hive-push")

    def test_secret_prefixes_block_in_hive_push(self):
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        ghp = "ghp_" + "secretTokenValue1234567890abcdef1234"
        for label, text in (
            ("ghp-prefix", ghp),
            ("env-secret", TestPrivatePIITwoTier.env_secret_suffix_form()),
            ("private-key", "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAtest\n-----END " + "RSA PRIVATE KEY-----"),
        ):
            with self.subTest(label=label):
                findings = classify(text, profile="hive-push")
                self.assertTrue(
                    any(f.severity == "BLOCK" for f in findings),
                )
                with self.assertRaises(PrivacyRefusal):
                    sanitize_or_refuse(text, profile="hive-push")

    def test_business_context_allowed_and_never_redacted(self):
        from scripts._privacy import classify, sanitize_or_refuse

        biz = (
            "DC dc01." + "corp." + "local at 10." + "20.30.40 share "
            + "\\\\" + "filesrv01\\it\\scripts; "
            + TestPrivatePIITwoTier.business_guard_text()
        )
        findings = classify(biz, profile="hive-push")
        self.assertEqual(findings, [], "business context is the point of the push")
        out_text, out_findings = sanitize_or_refuse(biz, profile="hive-push")
        self.assertEqual(out_text, biz, "hive-push REFUSES — it never redacts")
        self.assertEqual(out_findings, [])

    def test_review_tier_non_blocking_in_hive_push(self):
        from scripts._privacy import classify, sanitize_or_refuse

        acct = "CORP" + "\\jdoe"
        email = "jdoe@" + "corp-domain.org"
        sess = "sess" + "_abc123def"
        review_text = f"Owner {acct} ({email}) session {sess}"
        findings = classify(review_text, profile="hive-push")
        self.assertEqual(
            {f.category for f in findings},
            {"DOMAIN_ACCOUNT", "EMAIL", "SESSION_ID"},
        )
        self.assertTrue(
            all(f.severity == "REVIEW" and f.action == "REVIEW-HUMAN" for f in findings),
            "REVIEW tiers never block a push (item 1 posture preserved)",
        )
        out_text, _ = sanitize_or_refuse(review_text, profile="hive-push")
        self.assertEqual(out_text, review_text)

    def test_posture_matrix_three_profiles(self):
        from scripts._privacy import classify

        biz = "DC dc01." + "corp." + "local at 10." + "20.30.40 share " + "\\\\" + "filesrv01\\it\\scripts"
        attic_blocks = [f for f in classify(biz, profile="corp-attic") if f.severity == "BLOCK"]
        export_blocks = [f for f in classify(biz, profile="portable-export") if f.severity == "BLOCK"]
        push_blocks = [f for f in classify(biz, profile="hive-push") if f.severity == "BLOCK"]
        self.assertEqual(attic_blocks, [], "business invisible in the internal posture")
        self.assertTrue(export_blocks, "business BLOCKs the export redactor")
        self.assertEqual(push_blocks, [], "business is the point of the hive push")


class TestHivePushExclusions(unittest.TestCase):
    """v1.2 §D (s4): push-scope path exclusions — fail-closed VISIBLE refusal
    (design choice; rationale in the result packet): a push-stage scan whose
    target set contains ``tasks/``, ``tools/drafts/``, ``inbox/``,
    ``archive/inbox/``, ``personalization/`` content REFUSES with an honest
    report (paths listed, never content) instead of silently skipping. The
    tracked sweep (the canonical pushed set for gitignored books) never
    false-positives, so a refusal means pushed-set construction is wrong."""

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"), *args],
            capture_output=True,
            text=True,
        )

    def _excluded_tree(self, root: Path) -> None:
        marker = "zzqx-exclusion-body-marker"
        (root / "tasks").mkdir()
        (root / "tasks" / "agent.md").write_text(f"# book\n{marker}\n", encoding="utf-8")
        (root / "tools" / "drafts").mkdir(parents=True)
        (root / "tools" / "drafts" / "x.py").write_text("print('draft')\n", encoding="utf-8")
        (root / "inbox").mkdir()
        (root / "inbox" / "a.md").write_text("# inbox note\n", encoding="utf-8")
        (root / "archive" / "inbox").mkdir(parents=True)
        (root / "archive" / "inbox" / "b.md").write_text("# old inbox\n", encoding="utf-8")
        (root / "personalization").mkdir()
        (root / "personalization" / "p.md").write_text("# prefs\n", encoding="utf-8")
        (root / "knowledge").mkdir()
        (root / "knowledge" / "clean.md").write_text("# Clean knowledge page.\n", encoding="utf-8")

    def test_excluded_paths_refuse_push_scan_visibly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._excluded_tree(root)
            proc = self._run_cli(
                "--profile", "hive-push", "--root", str(root), "--path", ".", "--json"
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "REFUSED_PUSH_SCOPE")
            self.assertEqual(payload["profile"], "hive-push")
            self.assertEqual(payload["scanned_files"], 0, "refused BEFORE scanning")
            self.assertEqual(payload["findings"], [])
            self.assertEqual(
                sorted(payload["excluded_paths"]),
                sorted(
                    [
                        "tasks/agent.md",
                        "tools/drafts/x.py",
                        "inbox/a.md",
                        "archive/inbox/b.md",
                        "personalization/p.md",
                    ]
                ),
            )
            self.assertEqual(
                sorted(payload["push_exclusions"]),
                sorted(["tasks", "tools/drafts", "inbox", "archive/inbox", "personalization"]),
            )
            # Never-echo discipline: paths yes, CONTENT never.
            self.assertNotIn("zzqx-exclusion-body-marker", proc.stdout + proc.stderr)

    def test_exclusion_prefix_precision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "drafts" / "deep").mkdir(parents=True)
            (root / "tools" / "drafts" / "deep" / "x.py").write_text("x = 1\n", encoding="utf-8")
            proc = self._run_cli(
                "--profile", "hive-push", "--root", str(root), "--path", ".", "--json"
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "REFUSED_PUSH_SCOPE")
            self.assertEqual(payload["excluded_paths"], ["tools/drafts/deep/x.py"])

    def test_lookalike_dirs_not_excluded_scan_proceeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (
                "archive/other.md",
                "inboxx/a.md",
                "tasksx/b.md",
                "tools/scripts/ok.py",
                "knowledge/clean.md",
            ):
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("# clean\n", encoding="utf-8")
            proc = self._run_cli(
                "--profile", "hive-push", "--root", str(root), "--path", ".", "--json"
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(payload["scanned_files"], 5)
            self.assertEqual(
                payload["push_exclusions"],
                ["tasks", "tools/drafts", "inbox", "archive/inbox", "personalization"],
                "the exclusion declaration is self-describing in every hive-push report",
            )

    def test_waivers_never_apply_under_hive_push(self):
        # External transmission: PRIVACY-WAIVE markers are repo-internal;
        # the push filter auto-ignores them (corp-attic contrast pinned).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "knowledge").mkdir()
            phone = TestPrivatePIITwoTier.phone_prefixed()
            (root / "waived.md").write_text(
                f"Contact {phone}  # PRIVACY-WAIVE: PRIVATE_PII\n", encoding="utf-8"
            )
            # A11 C1 re-adjudication (§1.5 of release h-86ed7b5f3d32): the
            # corp-attic contrast leg used to pin the C1 DEFECT (marked
            # PRIVATE_PII waivable inline — rc 0 CLEAN). The operator word
            # «Верифицировать остаток + фикс C1» makes this an INTENTIONAL
            # behavior change: the refusal family is never waivable inline, in
            # ANY internal profile. Semantics preserved-and-strengthened:
            # markers never apply under hive-push (the leg below, UNCHANGED)
            # and now never apply to PRIVATE_PII internally either. No
            # assertion silently deleted — the contrast leg now pins the fix.
            proc_attic = self._run_cli("--profile", "corp-attic", "--path", str(root / "waived.md"), "--json")
            self.assertEqual(proc_attic.returncode, 1, "corp-attic never waives PRIVATE_PII (REFUSE_CATEGORIES)")
            payload_attic = json.loads(proc_attic.stdout)
            self.assertEqual(payload_attic["status"], "BLOCK")
            self.assertTrue(any(f["category"] == "PRIVATE_PII" for f in payload_attic["findings"]))
            proc_push = self._run_cli("--profile", "hive-push", "--path", str(root / "waived.md"), "--json")
            self.assertEqual(proc_push.returncode, 1, "hive-push auto-ignores waivers")
            payload = json.loads(proc_push.stdout)
            self.assertEqual(payload["status"], "BLOCK")
            self.assertTrue(any(f["category"] == "PRIVATE_PII" for f in payload["findings"]))

    # -- v1.4 A11 C1 family: the inline PRIVACY-WAIVE marker must NOT demote
    # REFUSE_CATEGORIES (operator word «Верифицировать остаток + фикс C1»,
    # release packet h-86ed7b5f3d32 §1; audit finding C1). RED-first: the
    # carrier FAILS pre-fix (marked PRIVATE_PII demotes to INFO WAIVED-INLINE
    # under the SECRET_CATEGORIES-only guard); the two guard tests pass
    # pre-fix BY DESIGN — they pin the semantics that must SURVIVE the fix
    # (no over-fixing). Fixtures: the v1.2 split-concatenated family helpers.

    def test_c1_marked_private_pii_stays_blocked_in_internal_profiles(self):
        """RED carrier (A11 C1): PRIVATE_PII ∈ REFUSE_CATEGORIES — a marked
        PRIVATE_PII line must REMAIN BLOCK / REFUSE-WRITE in BOTH internal
        profiles (corp-attic + portable-export). Pre-fix the guard exempted
        only SECRET_CATEGORIES, so PRIVATE_PII demoted to INFO WAIVED-INLINE.
        Fixture shape = the dispatcher's probe (address-form, v1.2 family)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            address = TestPrivatePIITwoTier.addr_street_form()
            marked = root / "marked_pii.md"
            marked.write_text(
                f"Контакт: {address}  # PRIVACY-WAIVE: PRIVATE_PII\n", encoding="utf-8"
            )
            for profile in ("corp-attic", "portable-export"):
                with self.subTest(profile=profile):
                    proc = self._run_cli(
                        "--profile", profile, "--path", str(marked), "--json"
                    )
                    self.assertEqual(
                        proc.returncode, 1,
                        "marked PRIVATE_PII must stay BLOCK — REFUSE_CATEGORIES "
                        "are never waivable inline",
                    )
                    payload = json.loads(proc.stdout)
                    self.assertEqual(payload["status"], "BLOCK")
                    pii = [f for f in payload["findings"]
                           if f["category"] == "PRIVATE_PII"]
                    self.assertTrue(pii, payload["findings"])
                    for f in pii:
                        self.assertEqual(f["severity"], "BLOCK")
                        self.assertNotIn("waived", f)

    def test_c1_overfix_guards_export_gate_and_secrets_unchanged(self):
        """Over-fix guards (a)+(b) — pass PRE-fix and must stay green:
        (a) marked secrets were already non-waivable (the SECRET_CATEGORIES
        leg of the old guard); (b) the external postures (--export-
        verification / hive-push) already auto-ignored markers. The fix must
        neither weaken nor alter either."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = "ghp_" + "1234567890abcdef1234567890abcdef1234"
            phone = TestPrivatePIITwoTier.phone_prefixed()
            (root / "marked_secret.md").write_text(
                f"{'api'}_token = '{secret}'  # PRIVACY-WAIVE: CREDENTIAL\n",
                encoding="utf-8",
            )
            (root / "marked_pii.md").write_text(
                f"Contact {phone}  # PRIVACY-WAIVE: PRIVATE_PII\n", encoding="utf-8"
            )
            # (a) the marked secret stays BLOCK in the internal profile
            proc_sec = self._run_cli(
                "--profile", "corp-attic",
                "--path", str(root / "marked_secret.md"), "--json",
            )
            self.assertEqual(proc_sec.returncode, 1)
            self.assertEqual(json.loads(proc_sec.stdout)["status"], "BLOCK")
            self.assertNotIn(secret, proc_sec.stdout + proc_sec.stderr)
            # (b) the final export gate ignores markers (external posture)
            proc_ev = self._run_cli(
                "--profile", "portable-export", "--export-verification",
                "--path", str(root / "marked_pii.md"), "--json",
            )
            self.assertEqual(proc_ev.returncode, 1)
            payload_ev = json.loads(proc_ev.stdout)
            self.assertEqual(payload_ev["status"], "BLOCK")
            for f in payload_ev["findings"]:
                self.assertNotIn("waived", f)

    def test_c1_review_tier_stays_waivable_in_internal_profiles(self):
        """Over-fix guard (c) — passes PRE-fix and MUST stay green post-fix:
        REVIEW-tier categories (DOMAIN_ACCOUNT) remain waivable in the
        internal profiles. Pins the live tracked-sweep baseline mechanic —
        the repo's own sole standing finding is a waived INFO DOMAIN_ACCOUNT
        (digest af19fb81, observations.md); the C1 fix must not break it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dom_user = "CORP" + "\\" + "audituser"
            marked = root / "marked_review.md"
            marked.write_text(
                f"Owner {dom_user}  # PRIVACY-WAIVE: DOMAIN_ACCOUNT\n", encoding="utf-8"
            )
            for profile in ("corp-attic", "portable-export"):
                with self.subTest(profile=profile):
                    proc = self._run_cli(
                        "--profile", profile, "--path", str(marked), "--json"
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    payload = json.loads(proc.stdout)
                    self.assertEqual(payload["status"], "CLEAN")
                    dom = [f for f in payload["findings"]
                           if f["category"] == "DOMAIN_ACCOUNT"]
                    self.assertTrue(dom, payload["findings"])
                    for f in dom:
                        self.assertEqual(f["severity"], "INFO")
                        self.assertEqual(f["action"], "WAIVED-INLINE")
                        self.assertTrue(f.get("waived"))

    def test_export_verification_combination_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "clean.md"
            p.write_text("# clean\n", encoding="utf-8")
            proc = self._run_cli("--profile", "hive-push", "--export-verification", "--path", str(p))
            self.assertEqual(proc.returncode, 2, "gate postures are profile-scoped")
            self.assertIn("hive-push", proc.stderr)

    def test_business_infra_file_clean_under_hive_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "infra.md"
            p.write_text(
                "DC dc01." + "corp." + "local at 10." + "20.30.40\n", encoding="utf-8"
            )
            proc = self._run_cli("--profile", "hive-push", "--path", str(p), "--json")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "CLEAN")


class TestC2RefuseFirst(unittest.TestCase):
    """v1.4 A12 §3 (C2 — audit finding; operator scope «C3(a) + C5 + C2 +
    doc-fix», release h-83a61288a7ba): ``_resolve()`` must order candidates
    REFUSE-FIRST — ``(category not in REFUSE_CATEGORIES, priority, -length,
    start)`` — so an overlapping non-refuse candidate can NEVER drop a
    refuse-category candidate. Pre-fix the pattern-index order let
    INTERNAL_IP/INTERNAL_DNS/LOCAL_USER_PATH (@8-16) suppress the S1/S2
    CREDENTIAL (@21-22) and PRIVATE_PII (@18-20) matches below them. The
    named reproduced shapes come from the A11 probes + the guardian's
    re-probes; the audit's ORIGINAL ``DB_PASSWORD``×RFC1918 example is
    REFUTED-at-HEAD (the primary CREDENTIAL family @2-5 sits ABOVE the infra
    band) — pinned here as a CONTROL per the release, NOT chased. Fixture
    discipline: every source literal is split at detection adjacency so the
    tracked tree carries NO contiguous matchable form (the findings-==1
    baseline forbids waived extras). Adversarial family per release §3
    (MEDIUM blast radius).

    Re-adjudication (this wave, evidence-based): A11 labeled the DNS shape
    ``SECRET_*`` × lowercase-FQDN a genuine ORDER suppression. The
    candidate-level dump refutes the mechanism — the S1/S2 patterns carry a
    negative lookahead excluding lowercase-FQDN values BY DESIGN (DNS names
    belong to INTERNAL_DNS), so no CREDENTIAL candidate ever exists and no
    ordering key can promote one. The pin is re-adjudicated into (i) a
    reachable overlap carrier (UPPERCASE ``DC01.``: INTERNAL_DNS@16 is
    IGNORECASE while the lookahead is lowercase-anchored, so the CREDENTIAL
    candidate exists and overlaps) and (ii) a characterization pin of the
    real lowercase boundary. Carrier RED evidence: old-key selection
    simulation (INTERNAL_DNS-only) vs post-fix (CREDENTIAL), OS-temp
    ``a12-c2-dns-carrier-evidence.txt``. The lookahead case-sensitivity
    gap is recorded for adjudication — NOT fixed this wave (detection-
    policy surface, outside the ordering contract).

    A14 Phase-3 addendum: the lookahead case-sensitivity gap recorded above
    is RESOLVED by refined C2 (ii) (adjudicated design h-f6b7095bb6be §3) —
    the S1/S2 exclusion became a case-SENSITIVE INTERNAL_DNS fullmatch +
    hyphen-only slug filter scoped by pattern identity, so the mixed-case
    carrier converged into the lowercase boundary (pin re-adjudicated in
    place, count 1). The refuse-first ordering proof now rides the RFC1918
    carrier + index-5-reachable overlaps; the matrix family is
    TestC2RefinedII."""

    def _assert_credential_refusal(self, text: str) -> None:
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        for profile in ("corp-attic", "portable-export"):
            with self.subTest(profile=profile):
                findings = classify(text, profile=profile)
                cred = [f for f in findings if f.category == "CREDENTIAL"]
                self.assertTrue(
                    cred,
                    "CREDENTIAL suppressed — findings: "
                    f"{[(f.category, f.severity) for f in findings]}",
                )
                for f in cred:
                    self.assertEqual(f.severity, "BLOCK")
                try:
                    sanitize_or_refuse(text, profile=profile)
                    self.fail("sanitize_or_refuse did not refuse the credential text")
                except PrivacyRefusal:
                    pass

    def test_c2_s1s2_credential_rfc1918_refusal_survives(self):
        """Named reproduced shape (a): S1/S2 ``SECRET_*`` × RFC1918 value —
        pre-fix INTERNAL_IP@14 wins the overlap and the refusal vanishes."""
        self._assert_credential_refusal("SECRET" + "_DB_PASS=10." + "20.30.40\n")

    def test_c2_s1s2_credential_dns_carrier_converges_fullmatch(self):
        """Reachable DNS overlap carrier — RE-ADJUDICATED (v1.4 A14
        Phase-3, refined C2 (ii); count 1, pre-declared in the adjudicated
        design h-f6b7095bb6be §3): the S1/S2 exclusion became a
        case-SENSITIVE INTERNAL_DNS fullmatch filter, so this mixed-case
        value (UPPERCASE first label, lowercase TLDs) now ALIGNS with the
        lowercase boundary — excluded at pattern level, no CREDENTIAL
        candidate, INTERNAL_DNS carries the finding (portable-export BLOCK;
        corp-attic infra posture). The refuse-first ordering proof rides the
        RFC1918 carrier (a numeric value can never fullmatch a DNS shape)
        + index-5-reachable overlaps; the UPPERCASE-TLD boundary
        (``DC01.CORP.LOCAL``) does NOT fullmatch (TLD list lowercase-only,
        condition (b)) and stays CREDENTIAL BLOCK — pinned in
        TestC2RefinedII."""
        from scripts._privacy import _raw_candidates, classify

        text = "SECRET" + "_DB_PASS=DC01." + "corp." + "local\n"
        cands = [c[3] for c in _raw_candidates(text)]
        self.assertNotIn("CREDENTIAL", cands)
        pe = classify(text, profile="portable-export")
        dns = [f for f in pe if f.category == "INTERNAL_DNS"]
        self.assertTrue(dns, "portable-export lost the INTERNAL_DNS finding")
        for f in dns:
            self.assertEqual(f.severity, "BLOCK")
        self.assertEqual(classify(text, profile="corp-attic"), [])

    def test_c2_dns_fqdn_value_pattern_excluded_not_order_suppressed(self):
        """Characterization of the real lowercase-FQDN boundary (A11 shape
        (b) re-adjudication): the S1/S2 lookahead excludes lowercase FQDN
        values at CANDIDATE level — no CREDENTIAL candidate exists, so no
        ordering fix can surface one (the A11 «genuine suppression»
        attribution is corrected here; see class docstring). The actual
        boundary: portable-export stays fail-closed via INTERNAL_DNS BLOCK;
        corp-attic permits the infra category by posture."""
        from scripts._privacy import _raw_candidates, classify

        text = "SECRET" + "_DB_PASS=dc01." + "corp." + "local\n"
        cands = [c[3] for c in _raw_candidates(text)]
        self.assertNotIn("CREDENTIAL", cands)
        pe = classify(text, profile="portable-export")
        dns = [f for f in pe if f.category == "INTERNAL_DNS"]
        self.assertTrue(dns, "portable-export lost the INTERNAL_DNS finding")
        for f in dns:
            self.assertEqual(f.severity, "BLOCK")
        self.assertEqual(classify(text, profile="corp-attic"), [])

    def test_c2_private_pii_userhome_refusal_survives(self):
        """Named reproduced shape (c): residence-verb PRIVATE_PII with an
        embedded user-home path — pre-fix LOCAL_USER_PATH@8-10 wins the
        overlap. Fixtures split at detection adjacency (verb / home path /
        digit adjacency) per the module fixture discipline."""
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        verb = "прожив" + "ает в "
        home = "C:" + "\\" + "Users" + "\\" + "vlad" + "\\" + "flat"
        tail = ", кв. " + "14\n"
        text = verb + home + tail
        for profile in ("corp-attic", "portable-export"):
            with self.subTest(profile=profile):
                findings = classify(text, profile=profile)
                pii = [f for f in findings if f.category == "PRIVATE_PII"]
                self.assertTrue(
                    pii,
                    "PRIVATE_PII suppressed — findings: "
                    f"{[(f.category, f.severity) for f in findings]}",
                )
                for f in pii:
                    self.assertEqual(f.severity, "BLOCK")
                try:
                    sanitize_or_refuse(text, profile=profile)
                    self.fail("sanitize_or_refuse did not refuse the PII text")
                except PrivacyRefusal:
                    pass

    def test_c2_refuted_shape_primary_family_control(self):
        """CONTROL (passes pre- AND post-fix — pinned per the release, NOT
        chased): the audit's original ``DB_PASSWORD``×RFC1918 example. The
        primary CREDENTIAL family (@2-5) sits ABOVE INTERNAL_IP, so the
        refusal already survives at current HEAD (the guardian's candidate-
        level dump proves it; their initial probe landed in this shape —
        INFO-2). This pin guards the already-correct behavior against a
        future regression."""
        self._assert_credential_refusal("DB_" + "PASSWORD=10." + "20.30.40\n")

    def test_c2_controls_non_overlap_unchanged(self):
        """Controls (pass both eras): the plain secret refuses; the IP-alone
        follows the posture maps (corp-attic permits infra — no finding;
        portable-export BLOCKs INTERNAL_IP); the addr-form PII refuses alone.
        The fix must not alter any non-overlap outcome."""
        from scripts._privacy import classify

        plain = [
            f.category
            for f in classify("DB_" + "PASSWORD=xK9" + "mZ2wQ7pL4v\n", profile="corp-attic")
        ]
        self.assertIn("CREDENTIAL", plain)
        ip_ca = [f.category for f in classify("10." + "20.30.40\n", profile="corp-attic")]
        self.assertNotIn("INTERNAL_IP", ip_ca)
        ip_pe = [f.category for f in classify("10." + "20.30.40\n", profile="portable-export")]
        self.assertIn("INTERNAL_IP", ip_pe)
        pii = [
            f.category
            for f in classify(
                TestPrivatePIITwoTier.addr_street_form() + "\n", profile="corp-attic"
            )
        ]
        self.assertIn("PRIVATE_PII", pii)


class TestC2RefinedII(unittest.TestCase):
    """v1.4 A14 Phase-3 — refined C2 (ii) detection-core change (adjudicated
    design h-f6b7095bb6be §3; operator bundle word «делай», kickoff
    h-15d70984f1d3 §3): the S1/S2 inline lowercase-anchored FQDN lookahead
    (dual contract: C2-gap exclusion + v1.2 §A s1 slug FP class) is replaced
    by two explicit fullmatch filters scoped to S1/S2 BY PATTERN IDENTITY in
    ``_raw_candidates``:
      - INTERNAL_DNS fullmatch, case-SENSITIVE (condition (b): labels allow
        uppercase via the character class; the TLD list stays lowercase-only
        — a case-insensitive fullmatch would under-block uppercase-TLD
        values);
      - hyphen-only slug fullmatch (condition (a): the s1 FP class — quoted
        identifier-shaped slugs — stays excluded).
    Disclosed tightening: DOTTED quoted slug constants now BLOCK (stricter
    side; pre-fix the lookahead's [-.] separator class excluded them).
    48-cell quantification harness (OS-temp a14-c2-ii-{baseline,post}.json):
    12 observed asymmetries — 8 carrier convergence (S1/S2 × bare/quoted ×
    both profiles: CREDENTIAL → corp-attic infra posture / portable-export
    INTERNAL_DNS BLOCK, a replacement finding, not a loss) + 4 dotted-quoted
    tightening ([] → CREDENTIAL BLOCK) — and 0 unadjudicated under-blocks;
    the other 36 cells are neutral. The grouped primary-name family @5
    shares the groups>=2 heuristic branch but is NOT S1/S2 — its semantics
    are untouched (scope guard pinned below)."""

    def test_c2_ii_hyphen_slug_stays_excluded(self) -> None:
        """Condition (a) pin (green pre- AND post-fix): quoted AND bare
        hyphen-only slugs stay excluded from S1/S2 — the v1.2 §A s1 FP
        class (production consumer: the AG_GROUP_KEY gate-run shape)."""
        from scripts._privacy import _raw_candidates

        for name in ("SIGNING_KEY", "SECRET_DB_PASS"):
            for value in ("meta-pc-corp-guard", "attic-marker"):
                for quoted in (f'"{value}"', value):
                    text = f"{name} = {quoted}\n"
                    with self.subTest(name=name, value=value, quoted=quoted != value):
                        cands = [c[3] for c in _raw_candidates(text)]
                        self.assertNotIn("CREDENTIAL", cands, text)

    def test_c2_ii_uppercase_tld_stays_blocked(self) -> None:
        """Condition (b) pin (green pre- AND post-fix): case-SENSITIVE
        fullmatch — uppercase-TLD values never match the exclusion and stay
        CREDENTIAL BLOCK (the under-block a case-insensitive variant would
        have created)."""
        from scripts._privacy import classify

        for name in ("SIGNING_KEY", "SECRET_DB_PASS"):
            for quoted in (False, True):
                value = "DC01.CORP.LOCAL"
                text = f'{name} = "{value}"\n' if quoted else f"{name} = {value}\n"
                with self.subTest(name=name, quoted=quoted):
                    findings = classify(text, profile="corp-attic")
                    cred = [f for f in findings if f.category == "CREDENTIAL"]
                    self.assertTrue(
                        cred,
                        f"uppercase-TLD value must stay blocked: {name} {quoted}",
                    )
                    self.assertTrue(all(f.severity == "BLOCK" for f in cred))

    def test_c2_ii_dotted_quoted_slug_now_blocks(self) -> None:
        """Disclosed tightening — RED driver (fails pre-fix): a DOTTED
        quoted slug value on S1/S2 no longer matches the hyphen-only
        exclusion and is not an internal-DNS fullmatch → CREDENTIAL BLOCK +
        refusal (pre-fix the lookahead's [-.] class excluded it silently —
        the C2 under-block hole the refinement plugs)."""
        from scripts._privacy import PrivacyRefusal, classify, sanitize_or_refuse

        for name in ("SIGNING_KEY", "SECRET_DB_PASS"):
            text = f'{name} = "attic.marker"\n'
            with self.subTest(name=name):
                findings = classify(text, profile="corp-attic")
                cred = [f for f in findings if f.category == "CREDENTIAL"]
                self.assertTrue(cred, f"dotted quoted slug must BLOCK post-fix: {name}")
                self.assertTrue(all(f.severity == "BLOCK" for f in cred))
                with self.assertRaises(PrivacyRefusal):
                    sanitize_or_refuse(text, profile="corp-attic")

    def test_c2_ii_primary_name_family_scope_guard(self) -> None:
        """Locality pin (condition (d); green pre- AND post-fix): the
        grouped primary-name family @5 (password/token/...) shares the
        groups>=2 heuristic branch but is NOT S1/S2 — slug values on it
        stay CREDENTIAL BLOCK exactly as pre-fix (no scope leak)."""
        from scripts._privacy import classify

        for value in ("meta-pc-corp-guard", "attic.marker"):
            text = f'password = "{value}"\n'
            with self.subTest(value=value):
                findings = classify(text, profile="corp-attic")
                cred = [f for f in findings if f.category == "CREDENTIAL"]
                self.assertTrue(cred, f"index-5 family must stay blocked: {value}")


class TestNoHardcodedRemoteURL(unittest.TestCase):
    """§4.2 intent, future-proofed (packet deliverable 6): NO hardcoded git
    remote URL anywhere in the product tree (skill, scripts, docs, fixtures).
    Guard-green by design: the current tree passes — the pin exists to FAIL
    the moment a remote-URL literal is introduced (s6 promise). Pattern
    fragments are split so this test source never contains a matchable form."""

    def test_no_remote_url_literals_in_product_tree(self):
        patterns = (
            # scp-style SSH remote form (user-at-host colon path); comments
            # below avoid contiguous matchable forms — this pin scans its own
            # source like every other file (split-concatenation discipline).
            re.compile("git" + "@" + r"[\w.\-]+:"),
            re.compile("ssh" + r"://"),                      # generic ssh transport
            re.compile("git" + r"\+\w+://"),                 # git-wrapped ssh transport
            re.compile(r"https?://" + r"[^\s/@:]+:[^\s/@]+@"),  # user-at-host credential URL
        )
        skip_parts = {".git", "__pycache__", ".superpowers"}
        skip_suffixes = {".pyc", ".png", ".ico", ".pdf", ".zip", ".jpg", ".gif"}
        violations: list[str] = []
        for path in sorted(REPO_ROOT.rglob("*")):
            if not path.is_file():
                continue
            if skip_parts & set(path.parts):
                continue
            if path.suffix.lower() in skip_suffixes:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for pattern in patterns:
                for m in pattern.finditer(text):
                    line = text.count("\n", 0, m.start()) + 1
                    violations.append(f"{path.relative_to(REPO_ROOT).as_posix()}:{line}")
        self.assertEqual(
            violations,
            [],
            "hardcoded remote URL literals found: " + ", ".join(violations),
        )


class TestPushVerdictLane(unittest.TestCase):
    """v1.3 Wave C / C1-H1 (packet h-adb0d5607abe): the git-mode push-verdict
    lane in check_privacy.py.

    The lane answers "what would this push actually publish?" over the COMMIT
    RANGE (git objects read via plumbing), never the worktree: G1 transfer-range
    enumeration (first push = full history, renames via -M), G2 raw-blob reads
    with R4 commit-message scan and R5 binary refusal, G3 sealed verdict
    artifact under .attic/runtime/ (R3) with push-time re-judgment (expect-hash
    handoff, stale-ref and composition-drift refusals, push-gate re-run), G5
    explicit allowlist composition with a per-file blob-hash map, G3/G5
    REFUSED_UNKNOWN_COMPOSITION as the fail-closed default (fact 4).

    Boundary attestation (scope): local-audit modes (--audit-tree / --path) keep
    their disk-read semantics UNCHANGED — the verdict lane is additive, not a
    rewrite. R8: fixtures use local bare repos ONLY — NO network, NO real
    remote anywhere in this class.
    """

    # Synthetic opaque marker — split concatenation (privacy fixture
    # discipline: no contiguous credential literal in test source; the value
    # is fake by construction and exists only inside OS-temp fixtures).
    _SECRET_VALUE = "x7Kq" + "9mZ2pLwR4tYvB3"
    _SECRET_LINE = "API_" + "TOKEN = " + '"' + _SECRET_VALUE + '"'

    # -- helpers ----------------------------------------------------------

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_privacy.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )

    def _verdict(self, root: Path, *extra: str) -> dict:
        proc = self._run_cli(
            "--profile", "hive-push", "--root", str(root),
            "--push-verdict", "--json", *extra,
        )
        try:
            payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        except json.JSONDecodeError:
            payload = {}
        if "status" not in payload:
            payload["status"] = f"<no-json rc={proc.returncode}>"
            payload["_stderr_head"] = proc.stderr[:300]
        payload["_rc"] = proc.returncode
        payload["_stdout"] = proc.stdout
        payload["_stderr"] = proc.stderr
        return payload

    def _git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )

    def _fixture(self, root: Path) -> Path:
        """Git fixture workspace + local bare "origin" (NO network) +
        .attic/runtime/ home for verdict artifacts. Returns the bare path."""
        root.mkdir(parents=True, exist_ok=True)
        bare = root.parent / "remote.git"
        self._git(root, "init", "-q", "-b", "main")
        self._git(root, "config", "user.name", "verdict-test")
        self._git(root, "config", "user.email", "verdict-test@example.invalid")
        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", str(bare)],
            capture_output=True, timeout=60,
        )
        self._git(root, "remote", "add", "origin", str(bare))
        (root / ".attic" / "runtime").mkdir(parents=True, exist_ok=True)
        return bare

    def _commit(self, root: Path, message: str) -> str:
        proc = self._git(root, "commit", "-qm", message)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sha = self._git(root, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(len(sha), 40)
        return sha

    def _blob_bytes(self, root: Path, rev_path: str) -> bytes:
        sha = self._git(root, "rev-parse", rev_path).stdout.strip()
        proc = subprocess.run(
            ["git", "cat-file", "blob", sha],
            cwd=str(root), capture_output=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0)
        return proc.stdout

    def _write_access_policy(
        self,
        root: Path,
        *,
        push_policy: str,
        remotes: list[str] | None = None,
        grp: str = "allowlist",
    ) -> None:
        # v1.4 Bug 2b: the fixture policy can now carry a git-remote posture
        # (grp + allowed_git_remotes) — the verdict lane consults it. The
        # defaults preserve the historical shape (allowlist + EMPTY remotes).
        pol = root / "policies"
        pol.mkdir(parents=True, exist_ok=True)
        (pol / "access.md").write_text(
            "---\n"
            'allowed_harnesses: ["zcode"]\n'
            'allowed_models: ["local/*"]\n'
            "unknown_model_policy: deny\n"
            'allowed_endpoints: ["http://127.0.0.1:*"]\n'
            f"git_remote_policy: {grp}\n"
            f"allowed_git_remotes: {json.dumps(remotes or [])}\n"
            f"push_policy: {push_policy}\n"
            "---\n"
            "# Fixture access policy (verdict-lane tests only)\n",
            encoding="utf-8",
        )

    def _clean_workspace(self, root: Path, rel: str, body: str = "# Clean\n") -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")

    # -- (a) fact 1: committed-secret BLOCK survives the dirty worktree ----

    def test_fact1_committed_secret_blocks_despite_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            notes = root / "experience" / "notes.md"
            self._clean_workspace(root, "experience/notes.md",
                                  "# Ops notes\n\n" + self._SECRET_LINE + "\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: ops notes with marker")
            # dirty worktree edit (uncommitted) — the committed blob still
            # carries the marker; the verdict lane reads GIT OBJECTS, not disk
            notes.write_text("# Ops notes\n\n(cleaned working copy)\n", encoding="utf-8")

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "BLOCK")  # the flip is DEAD here
            self.assertEqual(payload["_rc"], 1)
            files = [f["file"] for f in payload["findings"]]
            self.assertIn("experience/notes.md", files)
            # no content echo: the secret VALUE never appears in output streams
            self.assertNotIn(self._SECRET_VALUE, payload["_stdout"])
            self.assertNotIn(self._SECRET_VALUE, payload["_stderr"])

            # BOUNDARY ATTESTATION: local-audit modes keep disk-read semantics
            # (the worktree edit still flips --audit-tree CLEAN — unchanged)
            proc = self._run_cli("--profile", "hive-push", "--root", str(root),
                                 "--audit-tree", "--json")
            self.assertEqual(json.loads(proc.stdout)["status"], "CLEAN")
            proc2 = self._run_cli("--profile", "hive-push", "--root", str(root),
                                  "--path", str(notes), "--json")
            self.assertEqual(json.loads(proc2.stdout)["status"], "CLEAN")

    # -- (b) fact 2: deleted-in-range secret is still scanned from history --

    def test_fact2_secret_added_then_deleted_in_range_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/record.md",
                                  "# Record\n\n" + self._SECRET_LINE + "\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: add record with marker")
            self._git(root, "rm", "-q", "experience/record.md")
            self._commit(root, "commit B: delete record")
            # worktree clean; the secret exists ONLY in commit A's blob

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "BLOCK")
            self.assertEqual(payload["_rc"], 1)
            files = [f["file"] for f in payload["findings"]]
            self.assertIn("experience/record.md", files)
            # the deleted file is NOT in the published composition (absent at tip)
            self.assertNotIn("experience/record.md", payload["composition_map"])
            # boundary attestation: local audit of the clean worktree stays CLEAN
            proc = self._run_cli("--profile", "hive-push", "--root", str(root),
                                 "--audit-tree", "--json")
            self.assertEqual(json.loads(proc.stdout)["status"], "CLEAN")

    # -- (d) fact 4: undeterminable/empty composition refuses, never CLEAN --

    def test_fact4_undeterminable_composition_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            # leg 1: empty history — nothing to judge
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "REFUSED_UNKNOWN_COMPOSITION")
            self.assertEqual(payload["_rc"], 1)
            # leg 2: remote configured, no commits, no tracking ref — R8 fail-closed
            payload2 = self._verdict(root, "--remote", "origin", "--ref", "main")
            self.assertEqual(payload2["status"], "REFUSED_UNKNOWN_COMPOSITION")
            self.assertEqual(payload2["_rc"], 1)
            # leg 3: EMPTY transfer range (tracking == ref) — never CLEAN-of-nothing
            self._clean_workspace(root, "experience/clean.md",
                                  "# Clean knowledge\n\nNothing sensitive here.\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: clean knowledge")
            self._git(root, "push", "-q", "-u", "origin", "main")
            self._git(root, "fetch", "-q", "origin")
            payload3 = self._verdict(root, "--remote", "origin", "--ref", "main")
            self.assertEqual(payload3["status"], "REFUSED_UNKNOWN_COMPOSITION")
            self.assertEqual(payload3["_rc"], 1)
            # control leg: a real transfer range is judged normally
            self._clean_workspace(root, "experience/clean.md",
                                  "# Clean knowledge\n\nSecond revision, still clean.\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit B: second revision")
            payload4 = self._verdict(root, "--remote", "origin", "--ref", "main")
            self.assertEqual(payload4["status"], "ALLOWED")
            self.assertEqual(payload4["_rc"], 0)
            self.assertEqual(payload4["range_kind"], "transfer")

    # -- (e) G3: sealed verdict artifact shape + canonical seal ------------

    def test_g3_sealed_verdict_artifact_shape_and_seal(self):
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/clean.md",
                                  "# Clean knowledge\n\nStable content.\n")
            self._git(root, "add", "-A")
            sha_a = self._commit(root, "commit A: clean knowledge")

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "ALLOWED")
            self.assertEqual(payload["_rc"], 0)
            # R3: the artifact lives under .attic/runtime/ (gitignored transient)
            vpath = Path(payload["verdict_path"])
            # the CLI resolves --root (Windows case-normalisation): compare
            # against the RESOLVED runtime home
            self.assertTrue(
                vpath.is_relative_to((root / ".attic" / "runtime").resolve())
            )
            self.assertTrue(vpath.is_file())
            vhash = payload["verdict_hash"]
            self.assertRegex(vhash, r"^[0-9a-f]{64}$")
            self.assertEqual(payload["commit_sha"], sha_a)
            self.assertEqual(payload["remote"], "origin")

            artifact = json.loads(vpath.read_text(encoding="utf-8"))
            self.assertEqual(artifact["status"], "ALLOWED")
            self.assertEqual(artifact["remote"], "origin")
            self.assertEqual(artifact["commit_sha"], sha_a)
            self.assertTrue(artifact["rules_version"])
            self.assertTrue(artifact["created_at"])
            tip_blob = self._blob_bytes(root, "HEAD:experience/clean.md")
            self.assertEqual(
                artifact["composition_map"],
                {"experience/clean.md": hashlib.sha256(tip_blob).hexdigest()},
            )
            # the seal: canonical JSON of the artifact minus the hash field
            sealed = {k: v for k, v in artifact.items() if k != "verdict_hash"}
            canonical = json.dumps(
                sealed, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            )
            self.assertEqual(
                hashlib.sha256(canonical.encode("utf-8")).hexdigest(), vhash
            )

    # -- (e) G3: recheck happy path + push-gate re-run at push time --------

    def test_g3_recheck_happy_path_and_push_gate_rerun(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/clean.md", "# Clean\n\nStable.\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A")
            # the policy file lands AFTER the commit and stays UNTRACKED: the
            # verdict lane reads git objects only (an untracked policies/ page
            # is outside every range), while the push-gate reads it from disk —
            # exactly the real-workspace posture
            # v1.4 Bug 2b re-adjudication: the creation lane now consults the
            # policy — the fixture's own origin remote is admitted explicitly
            # (the test's INTENT stays the push-gate dimension, not remotes).
            self._write_access_policy(
                root, push_policy="enabled",
                remotes=[str(root.parent / "remote.git")],
            )
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "ALLOWED")
            vpath, vhash = payload["verdict_path"], payload["verdict_hash"]

            # happy recheck with the --expect hash handoff
            ok = self._verdict(root, "--recheck", vpath, "--expect", vhash)
            self.assertEqual(ok["status"], "PUSH_ALLOWED")
            self.assertEqual(ok["_rc"], 0)
            self.assertEqual(ok["push_gate"]["decision"], "allow")

            # the push-gate is RE-VERIFIED at push time, not cached: policy
            # flipped to disabled AFTER the verdict was sealed -> refusal
            self._write_access_policy(root, push_policy="disabled")
            denied = self._verdict(root, "--recheck", vpath, "--expect", vhash)
            self.assertEqual(denied["status"], "REFUSED_PUSH_POLICY")
            self.assertEqual(denied["_rc"], 1)

    # -- (e) G3: tamper + expect-mismatch refusals --------------------------

    def test_g3_recheck_tamper_and_expect_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/clean.md", "# Clean\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "ALLOWED")
            vpath = Path(payload["verdict_path"])
            vhash = payload["verdict_hash"]
            original = vpath.read_text(encoding="utf-8")

            # tampered composition -> the seal check fails first
            artifact = json.loads(original)
            key = next(iter(artifact["composition_map"]))
            old = artifact["composition_map"][key]
            artifact["composition_map"][key] = ("0" if old[0] != "0" else "1") + old[1:]
            vpath.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
            tampered = self._verdict(root, "--recheck", str(vpath), "--expect", vhash)
            self.assertEqual(tampered["status"], "REFUSED_VERDICT_HASH")
            self.assertEqual(tampered["_rc"], 1)

            # intact artifact + wrong expect hash -> expect-mismatch refusal
            vpath.write_text(original, encoding="utf-8")
            wrong = self._verdict(root, "--recheck", str(vpath), "--expect", "0" * 64)
            self.assertEqual(wrong["status"], "REFUSED_EXPECT_MISMATCH")
            self.assertEqual(wrong["_rc"], 1)

            # recheck without --expect -> usage error (rc 2)
            noexpect = self._verdict(root, "--recheck", str(vpath))
            self.assertEqual(noexpect["_rc"], 2)

            # missing artifact file -> usage error (rc 2)
            missing = self._verdict(
                root, "--recheck", str(root / ".attic" / "runtime" / "nope.json"),
                "--expect", vhash,
            )
            self.assertEqual(missing["_rc"], 2)

    # -- (e) G3: moved ref -> stale-ref refusal (re-plan, never re-pin) -----

    def test_g3_recheck_stale_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/first.md", "# First\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: first")
            self._git(root, "push", "-q", "origin", "main")
            self._git(root, "fetch", "-q", "origin")
            self._clean_workspace(root, "experience/second.md", "# Second\n")
            self._git(root, "add", "-A")
            sha_b = self._commit(root, "commit B: second")
            # policy lands after the commits, UNTRACKED (verdict lane reads git
            # objects only; the push-gate reads the file from disk)
            # v1.4 Bug 2b re-adjudication: the creation lane now consults the
            # policy — the fixture's own origin remote is admitted explicitly
            # (the test's INTENT stays the push-gate dimension, not remotes).
            self._write_access_policy(
                root, push_policy="enabled",
                remotes=[str(root.parent / "remote.git")],
            )

            payload = self._verdict(root, "--remote", "origin", "--ref", "main")
            self.assertEqual(payload["status"], "ALLOWED")
            self.assertEqual(payload["range_kind"], "transfer")
            self.assertEqual(payload["commit_sha"], sha_b)
            vpath, vhash = payload["verdict_path"], payload["verdict_hash"]

            # the ref moves after sealing -> stale-ref refusal (re-plan)
            self._clean_workspace(root, "experience/third.md", "# Third\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit C: third")
            stale = self._verdict(root, "--recheck", vpath, "--expect", vhash)
            self.assertEqual(stale["status"], "REFUSED_STALE_REV")
            self.assertEqual(stale["_rc"], 1)

    # -- (e) G3: composition drift -> re-plan refusal -----------------------

    def test_g3_recheck_composition_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/first.md", "# First\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: first")
            self._git(root, "push", "-q", "origin", "main")
            self._git(root, "fetch", "-q", "origin")
            self._clean_workspace(root, "experience/second.md", "# Second\n")
            self._git(root, "add", "-A")
            sha_b = self._commit(root, "commit B: second")
            # policy lands after the commits, UNTRACKED (verdict lane reads git
            # objects only; the push-gate reads the file from disk)
            # v1.4 Bug 2b re-adjudication: the creation lane now consults the
            # policy — the fixture's own origin remote is admitted explicitly
            # (the test's INTENT stays the push-gate dimension, not remotes).
            self._write_access_policy(
                root, push_policy="enabled",
                remotes=[str(root.parent / "remote.git")],
            )

            payload = self._verdict(root, "--remote", "origin", "--ref", "main")
            self.assertEqual(payload["status"], "ALLOWED")
            vpath, vhash = payload["verdict_path"], payload["verdict_hash"]

            # tracking moves forward onto the pinned ref -> the recomputed
            # range collapses to empty; composition != sealed map -> re-plan.
            # HEAD is untouched, so the pin check passes and the drift leg is
            # isolated.
            self._git(root, "update-ref", "refs/remotes/origin/main", sha_b)
            drift = self._verdict(root, "--recheck", vpath, "--expect", vhash)
            self.assertEqual(drift["status"], "REFUSED_STALE_COMPOSITION")
            self.assertEqual(drift["_rc"], 1)

    # -- (f) G5: allowlist refusal + operator-declared additions ------------

    def test_g5_allowlist_unknown_path_refuses_then_declared_addition_admits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/clean.md", "# Clean\n")
            self._clean_workspace(root, "docs/readme.md", "# Docs\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: mixed tree")

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "REFUSED_UNKNOWN_COMPOSITION")
            self.assertEqual(payload["_rc"], 1)
            self.assertIn("docs/readme.md", payload["outside_allowlist"])

            # operator-declared addition admits the path
            allowed = self._verdict(
                root, "--remote", "origin", "--first-push", "--allow", "docs"
            )
            self.assertEqual(allowed["status"], "ALLOWED")
            self.assertEqual(allowed["_rc"], 0)
            self.assertRegex(allowed["composition_map"]["docs/readme.md"],
                             r"^[0-9a-f]{64}$")

            # push-excluded prefixes are NEVER admissible, even when declared
            self._clean_workspace(root, "inbox/note.md", "raw capture\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit B: inbox note")
            refused = self._verdict(
                root, "--remote", "origin", "--first-push",
                "--allow", "docs", "--allow", "inbox",
            )
            self.assertEqual(refused["status"], "REFUSED_UNKNOWN_COMPOSITION")
            self.assertIn("inbox/note.md", refused["outside_allowlist"])

    def test_g5_base_prefixes_admitted_drafts_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/clean.md", "# Clean\n")
            self._clean_workspace(root, "knowledge/topic.md", "# Topic\n")
            self._clean_workspace(root, "workflows/step.md", "# Step\n")
            self._clean_workspace(root, "tools/scripts/helper.py", "print('ok')\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: base-prefix tree")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "ALLOWED")
            self.assertEqual(
                sorted(payload["composition_map"]),
                ["experience/clean.md", "knowledge/topic.md",
                 "tools/scripts/helper.py", "workflows/step.md"],
            )
            # tools/drafts is NOT part of the tools/ publication base
            self._clean_workspace(root, "tools/drafts/wip.py", "# status: draft\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit B: draft script")
            refused = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(refused["status"], "REFUSED_UNKNOWN_COMPOSITION")
            self.assertIn("tools/drafts/wip.py", refused["outside_allowlist"])

    # -- (f) G5: composition map carries per-file blob hashes ---------------

    def test_g5_composition_map_carries_per_file_blob_hashes(self):
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "knowledge/topic.md", "# Topic v1\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: v1")
            self._clean_workspace(root, "knowledge/topic.md", "# Topic v2\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit B: v2")

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "ALLOWED")
            cmap = payload["composition_map"]
            self.assertEqual(list(cmap), ["knowledge/topic.md"])
            # the map binds the TIP version's blob BYTES (sha256), not git's
            # blob sha — the hash is the content binding recheck verifies
            tip_blob = self._blob_bytes(root, "HEAD:knowledge/topic.md")
            self.assertEqual(
                cmap["knowledge/topic.md"], hashlib.sha256(tip_blob).hexdigest()
            )
            # both historical versions were scanned (versions >= blobs deduped)
            self.assertGreaterEqual(payload["versions_scanned"], 2)

    # -- (g) R2: rename ambiguity scans BOTH old and new paths --------------

    def test_r2_rename_scans_both_old_and_new_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/old-name.md",
                                  "# Old name\n\n" + self._SECRET_LINE + "\n")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: old name with marker")
            self._git(root, "mv", "experience/old-name.md", "experience/new-name.md")
            self._commit(root, "commit B: rename")

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "BLOCK")
            self.assertEqual(payload["_rc"], 1)
            files = {f["file"] for f in payload["findings"]}
            # fail-closed R2: the OLD path's historical version is scanned too
            self.assertIn("experience/old-name.md", files)
            # the published composition carries the NEW path (tip state)
            self.assertIn("experience/new-name.md", payload["composition_map"])

    # -- (g) R4: message BLOCK refuses, NO override path ---------------------

    def test_r4_message_block_refuses_with_no_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, "experience/clean.md", "# Clean\n")
            self._git(root, "add", "-A")
            self._commit(root, "release notes: " + self._SECRET_LINE)

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "BLOCK")
            self.assertEqual(payload["_rc"], 1)
            self.assertTrue(payload["message_findings"])
            self.assertIn("commit", payload["message_findings"][0])
            # file content is clean — only the MESSAGE carries the secret
            self.assertEqual(payload["findings"], [])
            # R4: no override path — allowlist declarations change nothing
            forced = self._verdict(
                root, "--remote", "origin", "--first-push", "--allow", "experience"
            )
            self.assertEqual(forced["status"], "BLOCK")

    # -- (g) R5: binary in range refuses in verdict mode ---------------------

    def test_r5_binary_in_range_refuses_in_verdict_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            blob = root / "experience" / "data.bin"
            blob.parent.mkdir(parents=True)
            blob.write_bytes(b"\x00\x01\x02 opaque fixture binary \x00\xfe\xff")
            self._git(root, "add", "-A")
            self._commit(root, "commit A: binary asset")

            payload = self._verdict(root, "--remote", "origin", "--first-push")
            self.assertEqual(payload["status"], "REFUSED_BINARY")
            self.assertEqual(payload["_rc"], 1)
            self.assertIn("experience/data.bin", payload["binary_paths"])

            # boundary attestation: local audit still SKIPS binaries (unchanged)
            proc = self._run_cli("--profile", "hive-push", "--root", str(root),
                                 "--audit-tree", "--json")
            local = json.loads(proc.stdout)
            self.assertEqual(local["status"], "CLEAN")
            self.assertTrue(
                any(s["file"] == "experience/data.bin" and s["reason"] == "BINARY"
                    for s in local["skipped"])
            )

    # -- usage fail-closed legs ----------------------------------------------

    def test_usage_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            # the verdict lane is hive-push only (disclosed judgment call:
            # portable-export verdicts are meaningless for a send)
            proc = self._run_cli("--profile", "portable-export", "--root", str(root),
                                 "--push-verdict", "--json")
            self.assertEqual(proc.returncode, 2)
            # --remote is mandatory (the addressee is part of the sealed verdict)
            proc2 = self._run_cli("--profile", "hive-push", "--root", str(root),
                                  "--push-verdict", "--first-push", "--json")
            self.assertEqual(proc2.returncode, 2)
            # --push-verdict outside a git repo -> usage error
            plain = Path(tmp) / "plain"
            plain.mkdir()
            proc3 = self._run_cli("--profile", "hive-push", "--root", str(plain),
                                  "--push-verdict", "--remote", "origin",
                                  "--first-push", "--json")
            self.assertEqual(proc3.returncode, 2)

    # -- Bug 1 (h-31050a5808cf): non-ASCII (Cyrillic) paths in the lane ----

    def test_bug1_nonascii_paths_resolve_in_verdict_lane(self):
        # The G1 enumeration reads paths from `git log -M --name-status`;
        # WITHOUT core.quotepath=false git C-quotes non-ASCII paths, the
        # `<sha>:<path>` blob spec never resolves and the whole lane
        # fail-closes REFUSED_READ_ERROR. The product ships RU docs: this
        # broke the hive-push lane for real content.
        cyr = "experience/отчёт-заметок.md"
        cyr2 = "experience/новая-запись.md"
        ascii_rel = "experience/clean-notes.md"
        clean = "# Clean knowledge\n\nNothing sensitive here.\n"

        # (a) pure-Cyrillic path, first-push full-history range
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, cyr, clean)
            self._git(root, "add", "-A")
            self._commit(root, "commit A: cyrillic notes")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="cyrillic"):
                self.assertEqual(payload["status"], "ALLOWED", payload)
                artifact = json.loads(
                    Path(payload["verdict_path"]).read_text(encoding="utf-8")
                )
                self.assertIn(cyr, artifact["composition_map"])

        # (b) adversarial: mixed ASCII + Cyrillic in ONE commit
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, ascii_rel, clean)
            self._clean_workspace(root, cyr, clean)
            self._git(root, "add", "-A")
            self._commit(root, "commit A: mixed ASCII + Cyrillic")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="mixed"):
                self.assertEqual(payload["status"], "ALLOWED", payload)
                artifact = json.loads(
                    Path(payload["verdict_path"]).read_text(encoding="utf-8")
                )
                self.assertIn(ascii_rel, artifact["composition_map"])
                self.assertIn(cyr, artifact["composition_map"])

        # (c) adversarial: non-ASCII AND renamed inside the range (-M line)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            self._clean_workspace(root, cyr, clean)
            self._git(root, "add", "-A")
            self._commit(root, "commit A: cyrillic original")
            self._git(root, "mv", cyr, cyr2)
            self._commit(root, "commit B: rename")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="renamed"):
                self.assertEqual(payload["status"], "ALLOWED", payload)
                artifact = json.loads(
                    Path(payload["verdict_path"]).read_text(encoding="utf-8")
                )
                # the old path is deleted at the tip -> absent from the
                # composition; the new path binds the tip blob
                self.assertIn(cyr2, artifact["composition_map"])
                self.assertNotIn(cyr, artifact["composition_map"])

    # -- v1.4 Bug 2a (h-453151f67faf): --allow entries are COMPONENT PREFIXES

    def test_bug2a_nested_allow_entries_match_by_prefix(self):
        # The dead-first-component matcher (`parts[0] in allowed`) made every
        # nested allow-entry unreachable. Operator adjudication: PREFIX-MATCH
        # — an entry matches when the path's components START WITH the entry's
        # components; single-component entries keep covering their subtree
        # (backward-compatible superset).
        clean = "# Clean knowledge\n\nNothing sensitive here.\n"

        def one_commit(root: Path, rel: str) -> None:
            self._clean_workspace(root, rel, clean)
            self._git(root, "add", "-A")
            self._commit(root, "commit A: " + rel)

        # (a) nested EXACT entry outside the base prefixes: dead today
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            one_commit(root, "reports/weekly.md")
            payload = self._verdict(root, "--remote", "origin", "--first-push",
                                    "--allow", "reports/weekly.md")
            with self.subTest(scenario="nested-exact"):
                self.assertEqual(payload["status"], "ALLOWED", payload)

        # (b) nested SUBTREE entry covers everything beneath it
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            one_commit(root, "reports/drafts/x.md")
            payload = self._verdict(root, "--remote", "origin", "--first-push",
                                    "--allow", "reports/drafts")
            with self.subTest(scenario="nested-subtree"):
                self.assertEqual(payload["status"], "ALLOWED", payload)

        # (c) backward-compat pin: a single-component entry still covers its
        #     whole subtree (unchanged behavior before/after the fix)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            one_commit(root, "reports/deep/page.md")
            payload = self._verdict(root, "--remote", "origin", "--first-push",
                                    "--allow", "reports")
            with self.subTest(scenario="single-component"):
                self.assertEqual(payload["status"], "ALLOWED", payload)

        # (d) G5 invariant pin: push-excluded prefixes are NEVER admissible
        #     even when explicitly declared via --allow (unchanged)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            one_commit(root, "tasks/x.md")
            payload = self._verdict(root, "--remote", "origin", "--first-push",
                                    "--allow", "tasks")
            with self.subTest(scenario="g5-override"):
                self.assertEqual(payload["status"], "REFUSED_UNKNOWN_COMPOSITION", payload)
                self.assertIn("tasks/x.md", payload["outside_allowlist"])

    # -- v1.4 Bug 2b (h-453151f67faf): the verdict lane consults the policy

    def test_bug2b_verdict_consults_access_policy(self):
        # The sealed ALLOWED verdict recorded `remote_url` but NOTHING ever
        # compared it against `allowed_git_remotes`. The lane now consults
        # <root>/policies/access.md (root = the pushed tree) through the
        # EXISTING check_access push-segment semantics: absent -> no
        # constraint + the artifact records the posture; present -> the
        # policy decides, fail-closed (malformed policy refuses).
        clean = "# Clean knowledge\n\nNothing sensitive here.\n"

        def committed(root: Path) -> None:
            self._clean_workspace(root, "experience/clean.md", clean)
            self._git(root, "add", "-A")
            self._commit(root, "commit A: clean knowledge")

        # (a) allowlist + EMPTY allowed_git_remotes: the destination is not
        #     admissible (today: seals ALLOWED — no enforcement at all)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            committed(root)
            # The DEFAULT helper shape: allowlist + EMPTY allowed_git_remotes
            # — the destination is not admissible under the consulted policy.
            self._write_access_policy(root, push_policy="enabled")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="allowlist-empty"):
                self.assertEqual(payload["status"], "REFUSED_ACCESS_POLICY", payload)
                self.assertEqual(payload["_rc"], 1)

        # (b) allowlist + the ACTUAL remote URL -> ALLOWED, artifact carries
        #     the enforced posture (sealed under the verdict_hash)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            committed(root)
            bare = root.parent / "remote.git"
            self._write_access_policy(
                root, push_policy="enabled", remotes=[str(bare)]
            )
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="allowlist-match"):
                self.assertEqual(payload["status"], "ALLOWED", payload)
                artifact = json.loads(
                    Path(payload["verdict_path"]).read_text(encoding="utf-8")
                )
                self.assertEqual(artifact["access_policy"], "enforced")

        # (b2) adversarial: allowlist + a NON-matching remote -> REFUSED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            committed(root)
            self._write_access_policy(
                root, push_policy="enabled",
                remotes=["https://example.invalid/other.git"],
            )
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="allowlist-mismatch"):
                self.assertEqual(payload["status"], "REFUSED_ACCESS_POLICY", payload)
                self.assertEqual(payload["_rc"], 1)

        # (c) forbid + ANY remote -> REFUSED (consistent with the shell-guard
        #     semantics for git push)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            committed(root)
            self._write_access_policy(root, push_policy="enabled", grp="forbid")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="forbid"):
                self.assertEqual(payload["status"], "REFUSED_ACCESS_POLICY", payload)

        # (d) malformed policy -> fail-closed REFUSED (check_access doctrine)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            committed(root)
            self._write_access_policy(root, push_policy="enabled", grp="maybe")
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="malformed"):
                self.assertEqual(payload["status"], "REFUSED_ACCESS_POLICY", payload)

        # (e) ABSENT policy -> ALLOWED + the artifact records «absent»
        #     (backward-compatible; the disclosed judgment of the design)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._fixture(root)
            committed(root)
            payload = self._verdict(root, "--remote", "origin", "--first-push")
            with self.subTest(scenario="absent"):
                self.assertEqual(payload["status"], "ALLOWED", payload)
                artifact = json.loads(
                    Path(payload["verdict_path"]).read_text(encoding="utf-8")
                )
                self.assertEqual(artifact["access_policy"], "absent")


# ---------------------------------------------------------------------------
# D2/R2 PHASE-2 (adjudicated packet h-c21f0e2eb3b5, H1-A/H2-B/H3/H8): the
# _realstate primitive — verdict matrix + facts + NEVER-execute boundary +
# freshness vocabulary + remediation gate. HOME CHOICE DISCLOSED: infra-
# primitive module home (the battery stays 12 — no new test module).
# ---------------------------------------------------------------------------

class TestRealStateUnits(unittest.TestCase):
    def _root(self) -> Path:
        root = Path(tempfile.mkdtemp(prefix="r2-units-"))
        (root / "tools" / "scripts").mkdir(parents=True)
        return root

    def test_verdict_matrix(self):
        import hashlib

        from scripts._realstate import inspect_script

        root = self._root()
        body = '"""Ok tool."""\nprint("ok")\n'
        (root / "tools" / "scripts" / "ok.py").write_text(body, encoding="utf-8")
        (root / "tools" / "scripts" / "empty.py").write_text("", encoding="utf-8")
        (root / "tools" / "scripts" / "ws.py").write_text("  \n\t\n", encoding="utf-8")
        (root / "tools" / "scripts" / "bin.py").write_bytes(b"\x00\x01\x02")
        (root / "tools" / "scripts" / "undecodable.py").write_bytes(b"\xff\xfe garbage")
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()

        v = inspect_script(root, "tools/scripts/absent.py", None)
        self.assertEqual(v["real_state"], "missing")
        self.assertIsNone(v["hash"])
        self.assertIsNone(v["syntax_ok"])
        self.assertFalse(v["non_empty"])

        self.assertEqual(
            inspect_script(root, "tools/scripts/bin.py", None)["real_state"],
            "unreadable-corrupt",
        )
        self.assertEqual(
            inspect_script(root, "tools/scripts/undecodable.py", None)["real_state"],
            "unreadable-corrupt",
        )

        v = inspect_script(root, "tools/scripts/empty.py", None)
        self.assertEqual(v["real_state"], "empty")
        self.assertFalse(v["non_empty"])
        # whitespace-only counts as empty
        self.assertEqual(
            inspect_script(root, "tools/scripts/ws.py", None)["real_state"], "empty"
        )
        # fact-1 honesty: "empty" wins over a hash baseline that matches empty
        empty_digest = hashlib.sha256(b"").hexdigest()
        self.assertEqual(
            inspect_script(root, "tools/scripts/empty.py", {"sha256": empty_digest})["real_state"],
            "empty",
        )

        # no baseline → honest gap (NO verdict), facts still ride
        v = inspect_script(root, "tools/scripts/ok.py", None)
        self.assertIsNone(v["real_state"])
        self.assertTrue(v["non_empty"])
        self.assertTrue(v["syntax_ok"])
        self.assertEqual(v["hash"], digest)

        # card baseline → matching / changed
        self.assertEqual(
            inspect_script(root, "tools/scripts/ok.py", {"sha256": digest})["real_state"],
            "present-matching",
        )
        self.assertEqual(
            inspect_script(root, "tools/scripts/ok.py", {"sha256": "ab" * 32})["real_state"],
            "present-changed",
        )

    def test_facts_syntax_and_crlf_stability(self):
        from scripts._realstate import inspect_script

        root = self._root()
        (root / "tools" / "scripts" / "bad.py").write_text("def bad(:\n", encoding="utf-8")
        (root / "tools" / "scripts" / "note.md").write_text("# Plain\n", encoding="utf-8")
        self.assertFalse(inspect_script(root, "tools/scripts/bad.py", None)["syntax_ok"])
        # non-Python: syntax fact is None (parse is .py-only)
        self.assertIsNone(inspect_script(root, "tools/scripts/note.md", None)["syntax_ok"])
        # canonical hash: CRLF == LF
        (root / "tools" / "scripts" / "crlf.py").write_bytes(b'"""X."""\r\nprint(1)\r\n')
        (root / "tools" / "scripts" / "lf.py").write_bytes(b'"""X."""\nprint(1)\n')
        self.assertEqual(
            inspect_script(root, "tools/scripts/crlf.py", None)["hash"],
            inspect_script(root, "tools/scripts/lf.py", None)["hash"],
        )

    def test_hash_matches_toolcards_canonical(self):
        """Divergence pin: _realstate hashes byte-identically to the card
        canonical (the two must never drift)."""
        from scripts._realstate import inspect_script
        from scripts._toolcards import canonical_sha256, canonical_sha256_text

        root = self._root()
        text = '"""Zg."""\r\nprint("x")\r\n'
        path = root / "tools" / "scripts" / "zg.py"
        path.write_bytes(text.encode("utf-8"))
        v = inspect_script(root, "tools/scripts/zg.py", None)
        self.assertEqual(v["hash"], canonical_sha256(path))
        self.assertEqual(v["hash"], canonical_sha256_text(text.replace("\r\n", "\n")))

    def test_never_execute_adversarial(self):
        """H3 security boundary: a script with import-time side effects is
        NEVER auto-executed by any consumer (inspect / recall / index)."""
        import scripts.recall as recall_mod  # noqa: F401
        from scripts._realstate import inspect_script
        from scripts.build_index import collect_book_state

        root = self._root()
        marker = root / "RAN_MARKER.txt"
        script = (
            "from pathlib import Path\n"
            f"Path({marker.as_posix()!r}).write_text('RAN', encoding='utf-8')\n"
            "print('side effect')\n"
        )
        (root / "tools" / "scripts" / "evil.py").write_text(script, encoding="utf-8")
        (root / "tools" / "catalog.md").write_text(
            "# Tools Catalog\n\n"
            "| Name | Path | Purpose | Safety | Status |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| evil-tool | `tools/scripts/evil.py` | Evil probe | read-only | verified |\n",
            encoding="utf-8",
        )
        v = inspect_script(root, "tools/scripts/evil.py", None)
        self.assertTrue(v["syntax_ok"])  # valid syntax — but NEVER run
        self.assertFalse(marker.exists())
        recall_mod.recall_workspace(root, "evil", budget=4000)
        self.assertFalse(marker.exists(), "recall must never execute a recalled script")
        collect_book_state(root)
        self.assertFalse(marker.exists(), "indexing must never execute a catalog script")

    def test_realstate_source_has_no_exec_imports(self):
        """Parse-only attestation: the module source carries zero exec sites."""
        import scripts._realstate as realstate_mod

        src = Path(realstate_mod.__file__).read_text(encoding="utf-8")
        for forbidden in (
            "import subprocess",
            "import os",
            "os.system",
            "os.popen",
            "runpy",
            "__import__",
            "eval(",
            "exec(",
        ):
            self.assertNotIn(forbidden, src, f"forbidden construct in _realstate: {forbidden}")

    def test_freshness_verdict_mirrors_index_rule(self):
        import datetime as _dt

        from scripts._realstate import freshness_verdict

        today = _dt.date(2026, 12, 20)
        # stale: missing/invalid date, missing/negative ttl, expired
        self.assertTrue(freshness_verdict(None, 30, today)["stale"])
        self.assertTrue(freshness_verdict("not-a-date", 30, today)["stale"])
        self.assertTrue(freshness_verdict("2020-01-01", None, today)["stale"])
        self.assertTrue(freshness_verdict("2020-01-01", -1, today)["stale"])
        self.assertTrue(freshness_verdict("2026-11-01", 14, today)["stale"])
        # fresh: boundary == ttl is NOT stale; zero ttl same-day is fresh
        self.assertFalse(freshness_verdict("2026-12-06", 14, today)["stale"])
        self.assertFalse(freshness_verdict("2026-12-20", 0, today)["stale"])
        # shape
        v = freshness_verdict("2026-12-06", 14, today)
        self.assertEqual(v, {"stale": False, "ttl_days": 14, "last_verified": "2026-12-06"})

    def test_remediation_gate_unknown_safety_refused(self):
        """H8: unknown update safety → auto-remediation REFUSED (the mark
        surfaces instead; operator confirms via the existing primitives)."""
        from scripts._realstate import remediation_gate

        card_ok = {"status": "verified", "sha256": "ab" * 32}
        self.assertEqual(remediation_gate(card_ok, "read-only", "present-matching"), (True, None))
        self.assertEqual(remediation_gate(card_ok, "read-only", "missing"), (True, None))
        self.assertEqual(remediation_gate(card_ok, "read-only", "empty"), (True, None))
        refused = [
            remediation_gate(None, "read-only", "missing"),
            remediation_gate({"status": "verified"}, "read-only", "missing"),
            remediation_gate(card_ok, "state-changing", "present-matching"),
            remediation_gate(card_ok, None, "present-matching"),
            remediation_gate(card_ok, "read-only", "present-changed"),
            remediation_gate(card_ok, "read-only", "unreadable-corrupt"),
        ]
        for allowed, reason in refused:
            self.assertFalse(allowed)
            self.assertTrue(reason)

    def test_vocabulary_constants_wire_compatible(self):
        from scripts._realstate import REAL_STATES
        from scripts._toolcards import LIFECYCLE_STATUSES

        self.assertEqual(
            REAL_STATES,
            ("present-matching", "present-changed", "missing", "unreadable-corrupt", "empty"),
        )
        # the declared layer stays wire-compatible (pins/skills/docs unbroken)
        self.assertEqual(
            LIFECYCLE_STATUSES,
            ("draft", "syntax_checked", "tested", "verified", "deprecated"),
        )


class TestUserBookPrivacyBoundary(unittest.TestCase):
    """D3/O1 family (e) privacy pin (R6 HARD boundary, adjudicated F5-A/F6-A,
    packet h-adea16f97d7b): user-book content NEVER reaches shared surfaces
    (index render, inspect metrics/issues, repair report/checkpoint).
    Synthetic literals, split-concatenated per the privacy fixture discipline."""

    # Decoy literals — neutral names + synthetic values (the CREDENTIAL rule
    # fires on SECRET_*-style NAMES; split-concatenation discipline kept).
    DECOY_TITLE = "synthetic-" + "operator-note"
    DECOY_GOAL = "synthetic-" + "plan-goal"

    def _books_root(self, root: Path) -> None:
        (root / "tasks").mkdir(parents=True, exist_ok=True)
        (root / "tasks" / "agent.md").write_text(
            "# Agent Task Book\n\n"
            "- [ ] [agent @ 2026-12-20 10:00] Agent recovery task\n"
            "  - goal: ship the recovery surface\n"
            "  - next: run the demo\n",
            encoding="utf-8",
        )
        (root / "tasks" / "user.md").write_text(
            "# User Task Book\n\n"
            f"- [ ] [user @ 2026-12-20 11:00] {self.DECOY_TITLE}\n"
            f"  - goal: {self.DECOY_GOAL}\n"
            f"  - next: {self.DECOY_GOAL}\n"
            "- [ ] [user @ 2026-12-20 11:05] Personal item two\n"
            "- [>] [user @ 2026-12-20 11:10] Personal item three\n",
            encoding="utf-8",
        )

    def test_index_render_has_no_user_content(self):
        from scripts.build_index import collect_book_state, render_index_markdown

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._books_root(root)
            state = collect_book_state(root)
            self.assertEqual(state["open_tasks"], 1)  # agent row only
            text = render_index_markdown(state)
            self.assertNotIn(self.DECOY_TITLE, text)
            self.assertNotIn(self.DECOY_GOAL, text)
            self.assertNotIn("Personal item", text)

    def test_inspect_surfaces_have_no_user_content(self):
        from scripts.inspect_attic import inspect_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._books_root(root)
            res = inspect_workspace(root)
            dumped = json.dumps(res, ensure_ascii=False)
            self.assertNotIn(self.DECOY_TITLE, dumped)
            self.assertNotIn(self.DECOY_GOAL, dumped)
            self.assertNotIn("Personal item", dumped)
            agent = res["metrics"]["agent_tasks"]
            self.assertEqual(agent["open"], 1)  # user rows leak nowhere
            self.assertEqual(agent["in_flight"], 0)
            self.assertEqual(
                agent["checkpoint"],
                {"goal": "ship the recovery surface", "next": "run the demo"},
            )

    def test_repair_report_checkpoint_is_agent_only(self):
        from scripts.repair_attic import repair_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._books_root(root)
            source = Path(tmp) / "source"
            (source / "scripts").mkdir(parents=True)
            (source / "scripts" / "_common.py").write_text("# stub\n", encoding="utf-8")
            res = repair_workspace(root, source_repo=source)
            self.assertEqual(res["status"], "OK")
            report_text = (root / res["report_path"]).read_text(encoding="utf-8")
            self.assertNotIn(self.DECOY_TITLE, report_text)
            self.assertNotIn(self.DECOY_GOAL, report_text)
            self.assertNotIn("Personal item", report_text)
            report = json.loads(report_text)
            self.assertEqual(
                report["checkpoint"],
                {"goal": "ship the recovery surface", "next": "run the demo"},
            )


class TestTrackedDirtWarning(unittest.TestCase):
    """A19 / T1.2(b) (packet h-a506c684fcc7; design authority h-35cbafbf69aa
    §1 item-2 option (b); execution rulings h-43f7cdf00e99 §1 J3/J4): the
    dirt-aware honesty signal of tracked mode.

    Tracked mode judges the WORKTREE bytes of the tracked set while the
    push-verdict lane judges committed content — the flip class: a worktree
    edit makes the tracked verdict silently non-representative of HEAD. The
    signal reports, in the JSON payload, how many tracked paths differ from
    HEAD (staged + unstaged + deleted). Informational only: status / counts
    / findings never change because of it (zero verdict change), and the key
    is STRICT to audit_mode == "tracked" — the tracked+untracked sweep lane
    and the walk fallback keep their exact shapes (J3). Present-with-0 when
    determinable and clean; ABSENT when git cannot answer, e.g. unborn HEAD
    (J4).

    Fixture discipline: local git repos ONLY — NO network, NO real remote
    anywhere in this class (R8 attestation, same as TestPushVerdictLane).
    """

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "check_privacy.py"),
                "--profile", "portable-export",
                *args,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )

    def _audit(self, root: Path, *extra: str) -> dict:
        proc = self._run_cli("--audit-tree", "--root", str(root), "--json", *extra)
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        payload["_rc"] = proc.returncode
        return payload

    def _git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    def _repo(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self._git(root, "init", "-q", "-b", "main")
        self._git(root, "config", "user.name", "dirt-test")
        self._git(root, "config", "user.email", "dirt-test@example.invalid")
        (root / "note.md").write_text("# Clean note\n", encoding="utf-8")
        self._git(root, "add", "note.md")
        proc = self._git(root, "commit", "-qm", "fixture")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_clean_tree_reports_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._repo(root)
            payload = self._audit(root)
            self.assertEqual(payload["status"], "CLEAN")
            self.assertEqual(payload["audit_mode"], "tracked")
            self.assertEqual(payload["dirty_tracked_files"], 0)

    def test_dirty_worktree_reports_count_verdict_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._repo(root)
            clean = self._audit(root)
            # The flip class: a worktree edit while the committed content
            # stays judged CLEAN — the signal must make the divergence
            # visible WITHOUT touching any verdict field.
            (root / "note.md").write_text(
                "# Clean note\n# worktree edit\n", encoding="utf-8"
            )
            dirty = self._audit(root)
            self.assertEqual(dirty["dirty_tracked_files"], 1)
            for key in ("status", "counts", "findings", "scanned_files", "audit_mode"):
                self.assertEqual(
                    dirty[key], clean[key], f"verdict field {key} changed with dirt"
                )
            self.assertEqual(dirty["status"], "CLEAN")
            self.assertEqual(dirty["counts"], {"BLOCK": 0, "REVIEW": 0})

    def test_verdict_follows_content_not_git_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._repo(root)
            (root / "note.md").write_text(
                "# Clean note\n# worktree edit\n", encoding="utf-8"
            )
            dirty = self._audit(root)
            self._git(root, "add", "note.md")
            self._git(root, "commit", "-qm", "land the edit")
            landed = self._audit(root)
            # Same worktree content, different git state: the verdict is
            # identical; only the dirt signal moves (1 -> 0).
            for key in ("status", "counts", "findings", "scanned_files"):
                self.assertEqual(
                    dirty[key], landed[key],
                    f"verdict field {key} moved with git state",
                )
            self.assertEqual(dirty["dirty_tracked_files"], 1)
            self.assertEqual(landed["dirty_tracked_files"], 0)

    def test_staged_dirt_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._repo(root)
            (root / "note.md").write_text(
                "# Clean note\n# staged edit\n", encoding="utf-8"
            )
            self._git(root, "add", "note.md")
            payload = self._audit(root)
            self.assertEqual(payload["dirty_tracked_files"], 1)
            self.assertEqual(payload["status"], "CLEAN")

    def test_deletion_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._repo(root)
            (root / "second.md").write_text("# second\n", encoding="utf-8")
            self._git(root, "add", "second.md")
            self._git(root, "commit", "-qm", "two files")
            (root / "second.md").unlink()
            payload = self._audit(root)
            self.assertEqual(payload["dirty_tracked_files"], 1)
            self.assertEqual(payload["status"], "CLEAN")

    def test_unborn_head_omits_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            root.mkdir(parents=True)
            self._git(root, "init", "-q", "-b", "main")
            (root / "note.md").write_text("# Clean note\n", encoding="utf-8")
            self._git(root, "add", "note.md")
            # No commit: HEAD does not exist, git diff cannot answer —
            # the key is absent (J4), the audit itself works unchanged.
            payload = self._audit(root)
            self.assertEqual(payload["audit_mode"], "tracked")
            self.assertNotIn("dirty_tracked_files", payload)
            self.assertEqual(payload["status"], "CLEAN")

    def test_walk_and_untracked_modes_omit_key(self):
        # J3 strict scope: the key belongs to audit_mode == "tracked" only —
        # the walk fallback and the tracked+untracked sweep lane keep their
        # exact pre-A19 JSON shapes.
        with tempfile.TemporaryDirectory() as tmp:
            walk_root = Path(tmp) / "plain"
            walk_root.mkdir()
            (walk_root / "note.md").write_text("# Clean note\n", encoding="utf-8")
            payload = self._audit(walk_root)
            self.assertEqual(payload["audit_mode"], "walk")
            self.assertNotIn("dirty_tracked_files", payload)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            self._repo(root)
            payload = self._audit(root, "--include-untracked")
            self.assertEqual(payload["audit_mode"], "tracked+untracked")
            self.assertNotIn("dirty_tracked_files", payload)


class TestAuditorDestinationLane(unittest.TestCase):
    """A24 fold — v1.4 auditor finding #1 (HANDOFF.ru.md §1; adjudicated
    citation = operator word «делаем всё по отчету» 2026-12-24 + report §1,
    A24 kickoff h-0d6055185d39): ONE actual-destination resolver
    (push-URL-aware: `git remote get-url --push` semantics per remote,
    absent → fallback fetch-URL) gates BOTH plan creation AND the recheck;
    absence / ambiguity / destination change STOP (REFUSED) before any
    write; the CURRENT allowlist policy is re-matched at recheck time
    (withdrawal must refuse the old seal). Harness discipline preserved:
    tempdir books, GIT_ALLOW_PROTOCOL=file (ZERO network), empty hooks
    path, isolated GIT_CONFIG_GLOBAL/SYSTEM, fresh subprocess through the
    INSTALLED book CLI (report acceptance step 1). NOT weakened: the
    name-remote deny (A20/H4) and the sealed-verdict happy path are
    re-asserted alongside the report-table cases."""

    def setUp(self) -> None:
        import os

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        # Auditor harness env discipline: no inherited GIT_* state, file
        # protocol ONLY (zero network), no terminal prompts, no bytecode.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="file",
            GIT_TERMINAL_PROMPT="0",
            PYTHONDONTWRITEBYTECODE="1",
        )
        self.hooks = self.base / "empty-hooks"
        self.hooks.mkdir()

    def _book(self, identity: str = "fixture-A") -> Path:
        from scripts.init_attic import init_workspace
        from scripts.record_exp import build_identity_scaffold, derive_instance_code

        w = self.base / "A"
        self.assertEqual(init_workspace(w, harness="codex")["status"], "OK")
        page = w / "personalization" / "identity.md"
        page.parent.mkdir(exist_ok=True, parents=True)
        text = build_identity_scaffold()
        text = text.replace(
            "- installation_identity:", "- installation_identity: " + identity
        )
        text = text.replace(
            "- instance_code:", "- instance_code: " + derive_instance_code(identity)
        )
        page.write_text(text, encoding="utf-8")
        return w

    def _git(self, w: Path, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "core.hooksPath=" + str(self.hooks),
             "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid",
             *args],
            cwd=str(w), env=self.env, check=True, capture_output=True, timeout=120,
        )

    def _policy(self, w: Path, remotes: list) -> str:
        policy = w / "policies/access.md"
        s = policy.read_text(encoding="utf-8")
        s = s.replace("push_policy: disabled", "push_policy: enabled")
        s = s.replace("git_remote_policy: forbid", "git_remote_policy: allowlist")
        s = s.replace(
            "allowed_git_remotes: []", "allowed_git_remotes: " + json.dumps(remotes)
        )
        policy.write_text(s, encoding="utf-8")
        return s

    def _verdict(self, w: Path, *args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, "-B",
             str(w / ".attic" / "scripts" / "check_privacy.py"),
             "--root", ".", "--profile", "hive-push", "--push-verdict",
             "--json", *args],
            cwd=str(w), env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )
        self.assertTrue(proc.stdout.strip(), proc.stderr[-400:])
        return json.loads(proc.stdout)

    def test_recheck_requires_same_approved_destination(self) -> None:
        from scripts.check_access import check_shell_command, parse_access_policy
        from scripts.record_exp import record_entry

        w = self._book()
        url_a = (self.base / "A.git").as_uri()
        url_b = (self.base / "B.git").as_uri()
        s = self._policy(w, [url_a])
        self.assertIn(url_a, s)
        self._git(w, "init", "--initial-branch=main")
        self._git(w, "remote", "add", "origin", url_a)
        # One committed solution so the first-push range is non-empty.
        data = record_entry(
            w, kind="solution", category="work", target="asset",
            summary="fixture example", outcome="fixture solved", confirm=True,
        )
        self.assertEqual(data["status"], "OK", data)
        self._git(w, "add", "experience/solutions.md")
        self._git(w, "commit", "-qm", "Synthetic example")
        sealed = self._verdict(w, "--remote", "origin", "--ref", "main", "--first-push")
        self.assertEqual(sealed["status"], "ALLOWED", sealed)
        args = ("--recheck", sealed["verdict_path"], "--expect", sealed["verdict_hash"])
        self.assertEqual(self._verdict(w, *args)["status"], "PUSH_ALLOWED")
        # NOT weakened: the name-remote deny (A20/H4) still holds.
        self.assertEqual(
            check_shell_command(
                parse_access_policy(w / "policies/access.md"), "git push origin main"
            )["decision"],
            "deny",
        )
        with self.subTest(case="permission withdrawn"):
            (w / "policies/access.md").write_text(
                s.replace(json.dumps([url_a]), "[]"), encoding="utf-8"
            )
            self.assertRegex(self._verdict(w, *args)["status"], "^REFUSED_")
        (w / "policies/access.md").write_text(s, encoding="utf-8")
        with self.subTest(case="changing destination"):
            self._git(w, "remote", "set-url", "origin", url_b)
            self.assertRegex(self._verdict(w, *args)["status"], "^REFUSED_")
        with self.subTest(case="new plan after changing destination"):
            self.assertRegex(
                self._verdict(w, "--remote", "origin", "--ref", "main",
                              "--first-push")["status"],
                "^REFUSED_",
            )
        self._git(w, "remote", "set-url", "origin", url_a)
        with self.subTest(case="distinct destination for writing"):
            self._git(w, "remote", "set-url", "--push", "origin", url_b)
            self.assertRegex(
                self._verdict(w, "--remote", "origin", "--ref", "main",
                              "--first-push")["status"],
                "^REFUSED_",
            )
        with self.subTest(case="removed remote"):
            self._git(w, "remote", "remove", "origin")
            self.assertRegex(
                self._verdict(w, "--remote", "origin", "--ref", "main",
                              "--first-push")["status"],
                "^REFUSED_",
            )


if __name__ == "__main__":
    unittest.main()
