"""Offline credential contract. Only fake prompts, synthetic data and a private registry."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import credentials as cli
from scripts import _credential_io as native
from scripts._delivery import register_trusted_attic
from scripts._toolcards import canonical_sha256

MARK = "fictitious-" + " /%+! Ё"
SAMPLE = MARK.encode()
PROGRAM = """import os, sys
data = sys.stdin.buffer.read()
assert data == %r
assert not any(data in arg.encode() for arg in sys.argv)
assert not any(data in v.encode() for v in os.environ.values())
assert 'SHOULD_NOT_INHERIT' not in os.environ
sys.stdout.buffer.write(data)
sys.stderr.buffer.write(data)
""" % (SAMPLE,)


class Credentials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.enter(mock.patch.dict(os.environ, {
            "META_PC_CORP_TRUST_REGISTRY": str(home / "user" / "trusted.json"),
            "SHOULD_NOT_INHERIT": "test",
        }))
        self.root = home / "A"
        self.prepare(self.root)
        self.records = {}
        self.capabilities = self.enter(mock.patch.object(native, "capabilities",
                                                         return_value={"storage_candidate": "test"}))
        self.ask = self.enter(mock.patch.object(native, "ask", return_value=SAMPLE))
        self.vault = self.enter(mock.patch.object(native, "vault", side_effect=self.fake_vault))

    def enter(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def prepare(self, root):
        (root / ".attic").mkdir(parents=True)
        (root / ".attic/attic.json").write_text('{"created_at":"test-start"}', encoding="utf-8")
        (root / "policies").mkdir()
        (root / "policies/work.md").write_text("Write Policy: deny\n", encoding="utf-8")
        (root / "tools/scripts").mkdir(parents=True)
        self.tool(root, PROGRAM)
        register_trusted_attic(root)

    def tool(self, root, source, **fields):
        path = root / "tools/scripts/audit.py"
        path.write_text(source, encoding="utf-8")
        card = dict(status="verified", safety="read-only", sha256=canonical_sha256(path))
        card.update(fields)
        path.with_suffix(".meta.json").write_text(json.dumps(card), encoding="utf-8")
        return path

    def fake_vault(self, action, key, data=None):
        if action == "store":
            self.records[key] = data
        elif action == "lookup":
            return self.records[key]
        elif action == "clear":
            del self.records[key]
        else:
            self.fail("unexpected action")

    def call(self, words, expected=0, root=None):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            rc = cli.main(words.split() + ["--root", str(root or self.root), "--json"])
        self.assertNotIn(MARK, stream.getvalue())
        payload = json.loads(stream.getvalue())
        self.assertEqual(expected, rc, payload)
        return payload

    request = "request --profile demo --tool audit.py"
    remember = request + " --remember --confirm-write"

    def test_once_passes_only_private_stdin_and_never_relays_child_output(self):
        self.assertEqual(self.call(self.request)["status"], "OK")
        self.vault.assert_not_called()
        self.assertEqual(self.call("status --profile demo")["status"], "NOT_CONFIGURED")

    def test_lifecycle_and_two_independent_roots(self):
        self.call(self.remember)
        self.call("run --profile demo")
        self.assertEqual(self.ask.call_count, 1)
        other = self.root.with_name("B")
        self.prepare(other)
        self.call("run --profile demo", 1, root=other)
        self.call(self.remember, root=other)
        self.assertEqual(len(self.records), 2)
        self.ask.return_value = b"changed"
        self.call("rotate --profile demo --confirm-write")
        self.assertCountEqual(self.records.values(), [SAMPLE, b"changed"])
        self.call("forget --profile demo --confirm-write")
        self.assertEqual(list(self.records.values()), [SAMPLE])
        self.call("run --profile demo", 1)
        self.call("run --profile demo", root=other)
        for f in (self.root.parent / "user").rglob("*"):
            if f.is_file():
                self.assertNotIn(SAMPLE, f.read_bytes())

    def test_new_card_does_not_authorize_changed_source(self):
        self.call(self.remember)
        self.vault.reset_mock()
        self.tool(self.root, PROGRAM + "\n# new version")
        self.call("run --profile demo", 1)
        self.call("rotate --profile demo --confirm-write", 1)
        self.vault.assert_not_called()
        self.call("forget --profile demo --confirm-write")

    def test_bad_card_or_path_never_prompts(self):
        for fields in ({"sha256": None}, {"safety": "write"}, {"status": "tested"}):
            self.tool(self.root, PROGRAM, **fields)
            self.call(self.request, 1)
        self.call(self.request.replace("audit.py", "../audit.py"), 1)
        self.ask.assert_not_called()

    def test_symlink_rejected_even_with_matching_hash(self):
        p = self.tool(self.root, PROGRAM)
        original = p.rename(self.root.parent / "other.py")
        try:
            p.symlink_to(original)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.call(self.request, 1)
        self.ask.assert_not_called()

    def test_no_trust_no_prompt_and_no_vault(self):
        (self.root.parent / "user/trusted.json").unlink()
        self.call(self.request, 1)
        self.ask.assert_not_called()
        self.vault.assert_not_called()

    def test_write_needs_explicit_confirmation_even_with_env(self):
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
            self.call(self.request + " --remember", 1)
        self.ask.assert_not_called()
        self.vault.assert_not_called()

    def test_failures_do_not_echo_or_reprompt(self):
        self.ask.side_effect = OSError(MARK)
        self.call(self.request, 2)
        self.assertEqual(self.ask.call_count, 1)
        self.vault.assert_not_called()
        self.ask.side_effect = None
        self.vault.side_effect = OSError(MARK)
        self.call(self.remember, 2)
        self.call("run --profile demo", 1)
        self.assertEqual(self.ask.call_count, 2)

    def test_unknown_options_never_echo_values(self):
        self.call(self.request + " --unexpected " + MARK, 2)

    def test_missing_backend_refused_before_dialog_once_stays_available(self):
        self.capabilities.return_value = {"storage_candidate": None}
        self.assertEqual(self.call(self.remember, 1)["status"], "NO_OS_STORE")
        self.ask.assert_not_called()
        self.call(self.request)
        self.vault.assert_not_called()

    def test_recreated_attic_does_not_inherit_bindings(self):
        self.call(self.remember)
        (self.root / ".attic/attic.json").write_text('{"created_at":"different"}', encoding="utf-8")
        self.vault.reset_mock()
        self.call("run --profile demo", 1)
        self.vault.assert_not_called()

    def test_no_use_with_explicit_other_root_inside_attic(self):
        other = self.root.with_name("B")
        self.prepare(other)
        with mock.patch.object(cli, "find_attic_root", return_value=self.root):
            self.call(self.request, 1, root=other)
        self.ask.assert_not_called()

    def test_no_persistence_when_work_policy_is_broken(self):
        (self.root / "policies/work.md").write_text("Write Policy: invalid\n", encoding="utf-8")
        self.call(self.remember, 1)
        self.ask.assert_not_called()

    def test_child_failure_sealed_and_mapped_to_fixed_result(self):
        self.tool(self.root, PROGRAM + "\nraise SystemExit(12)\n")
        result = self.call(self.request, 1)
        self.assertEqual(result["status"], "TOOL_DENIED")

    def test_refused_vault_clear_keeps_binding_for_retry(self):
        self.call(self.remember)
        self.vault.side_effect = native.Refusal("VAULT_OPERATION_FAILED")
        self.call("forget --profile demo --confirm-write", 1)
        self.assertEqual(self.call("status --profile demo")["status"], "BOUND")

    def test_input_probe_only_accepts_public_test_phrase_without_saving(self):
        self.call("test-input", 1)
        self.ask.return_value = b"attic-test"
        self.assertEqual(self.call("test-input")["status"], "INPUT_VERIFIED")
        self.vault.assert_not_called()
        self.assertEqual(self.call("status --profile demo")["status"], "NOT_CONFIGURED")

    def test_cancellation_never_saves_or_retries(self):
        self.ask.side_effect = native.Refusal("CANCELLED_OR_DIALOG_FAILED")
        self.assertEqual(self.call(self.remember, 1)["status"], "CANCELLED_OR_DIALOG_FAILED")
        self.ask.assert_called_once()
        self.vault.assert_not_called()

    def test_diagnostics_do_not_touch_vault(self):
        self.call("doctor")
        self.call("status --profile demo")
        self.ask.assert_not_called()
        self.vault.assert_not_called()


class Delivery(unittest.TestCase):
    def test_init_delivers_cli_and_probes_without_secrets(self):
        from scripts.init_attic import init_workspace, probe_host_environment
        from scripts._delivery import EXPECTED_MANAGED_SCRIPTS
        self.assertTrue({"credentials.py", "_credential_io.py"} <= EXPECTED_MANAGED_SCRIPTS)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
            "META_PC_CORP_TRUST_REGISTRY": str(Path(tmp) / "registry.json")
        }), mock.patch.object(native, "ask") as ask, mock.patch.object(native, "vault") as vault:
            root = Path(tmp) / "book"
            self.assertFalse(probe_host_environment()["credential_io"]["storage_probed"])
            result = init_workspace(root, harness="opencode", probe_host=True,
                                    current_model="local/test", source_repo=Path(__file__).resolve().parents[1])
            self.assertTrue(root.is_dir(), result["status"])
            result = subprocess.run([sys.executable, "-I", "-B", ".attic/scripts/credentials.py",
                                     "doctor", "--json"], cwd=root, capture_output=True, check=True)
            self.assertFalse(json.loads(result.stdout)["storage_probed"])
            ask.assert_not_called()
            vault.assert_not_called()


class Native(unittest.TestCase):
    def test_pinentry_protocol_data_and_cancellation(self):
        prefix = b"OK ready\nOK\nOK\nOK\n"
        self.assertEqual(native.parse_pin(prefix + b"D %25+%20\nD part2\nOK\nOK bye\n"),
                         b"%+ part2")
        for tail in (b"ERR 42 cancel\n", b"D hidden\nERR error\n",
                     b"D hidden\n", b"D %00\nOK\n", b"D bad%0A\nOK\n", b"D \nOK\n"):
            with self.assertRaises(native.Refusal):
                native.parse_pin(prefix + tail)

    def test_terminal_requires_real_tty(self):
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
                mock.patch("getpass.getpass") as prompt:
            with self.assertRaises(native.Refusal):
                native.ask("Demo", terminal=True)
            prompt.assert_not_called()

    def test_terminal_rejects_getpass_echo_fallback(self):
        import getpass
        import warnings

        def unsafe(_):
            warnings.warn("Cannot disable echo", getpass.GetPassWarning)
            self.fail("read attempted")

        with mock.patch.object(native, "_tty", return_value=True), \
                mock.patch("getpass.getpass", side_effect=unsafe):
            with self.assertRaises(native.Refusal):
                native.ask("Demo", terminal=True)

    @mock.patch("subprocess.run")
    def test_linux_helper_gets_value_as_input_only(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout=b"")
        native.secret_service("store", "a" * 64, SAMPLE)
        args, kwargs = run.call_args
        self.assertNotIn(MARK, repr(args))
        self.assertEqual(kwargs["input"], SAMPLE)
        self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
        self.assertNotIn(MARK, repr(kwargs.get("env")))
        run.return_value = subprocess.CompletedProcess([], 1, stdout=SAMPLE)
        with self.assertRaises(native.Refusal) as error:
            native.secret_service("lookup", "a" * 64)
        self.assertNotIn(MARK, str(error.exception))


if __name__ == "__main__":
    unittest.main()
