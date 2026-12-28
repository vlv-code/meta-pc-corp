"""OS helpers tested without touching a real user desktop or keyring."""
import ctypes as c
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from scripts import _credential_io as native
from scripts import credentials as cli

VALUE = "  пример % + !  ".encode()


class Desktop(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(sys, "platform", "linux"),
                  patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}, clear=True),
                  patch.object(native, "_executable", return_value=True),
                  patch("subprocess.run")):
            obj = p.start()
            self.addCleanup(p.stop)
        self.run_helper = obj

    def test_detect_only_never_prompts(self):
        info = native.capabilities()
        self.assertEqual(info["dialog_candidate"], "pinentry-qt")
        self.assertIn("zenity", info["dialog_candidates"])
        self.assertNotIn("pinentry-gtk", info["dialog_candidates"])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(native.capabilities()["dialog_candidates"], [])
        self.run_helper.assert_not_called()

    def test_explicit_zenity_and_kdialog_preserve_spaces(self):
        for name in ("zenity", "kdialog"):
            self.run_helper.return_value = subprocess.CompletedProcess([], 0, stdout=VALUE + b"\n")
            self.assertEqual(native.ask("demo", terminal=False, dialog=name), VALUE)
            args, kw = self.run_helper.call_args
            self.assertEqual(args[0][0], "/usr/bin/" + name)
            self.assertIn("--password", args[0])
            self.assertNotIn(VALUE.decode(), repr(args))
            self.assertIs(kw["stderr"], subprocess.DEVNULL)

    def test_unavailable_helper_or_cancel_never_triggers_a_second_dialog(self):
        with patch.object(native, "_executable", return_value=False):
            with self.assertRaises(native.Refusal):
                native.ask("demo", terminal=False, dialog="zenity")
        self.run_helper.assert_not_called()
        self.run_helper.return_value = subprocess.CompletedProcess([], 1, stdout=VALUE)
        with self.assertRaisesRegex(native.Refusal, "CANCELLED"):
            native.ask("demo", terminal=False, dialog="kdialog")
        self.run_helper.assert_called_once()

    def test_no_injected_helper_or_conflicting_flags(self):
        for opts in (["--dialog", "./untrusted"], ["--dialog", "zenity", "--terminal"]):
            with self.assertRaises(ValueError):
                cli._parse(["test-input", *opts])
        self.run_helper.assert_not_called()

    def test_pinentry_reports_cancel_separately(self):
        with self.assertRaisesRegex(native.Refusal, "^CANCELLED$"):
            native.parse_pin(b"OK\nOK\nOK\nOK\nERR 83886179 Operation cancelled\n")

    def test_gui_timeout_and_multiline_data_fail_closed(self):
        self.run_helper.side_effect = subprocess.TimeoutExpired("dialog", 120)
        with self.assertRaisesRegex(native.Refusal, "DIALOG_TIMEOUT"):
            native.ask("demo", terminal=False)
        self.run_helper.side_effect = None
        self.run_helper.return_value = subprocess.CompletedProcess([], 0, stdout=b"one\ntwo\n")
        with self.assertRaises(native.Refusal):
            native.ask("demo", terminal=False, dialog="zenity")


class Windows(unittest.TestCase):
    def setUp(self):
        from scripts import _credential_windows as win
        self.win = win
        self.target = "4" * 64
        self.api = Mock()
        loader = patch.object(win, "_library", return_value=self.api)
        self.addCleanup(loader.stop)
        loader.start()

    def test_detection_is_passive_and_windows_only(self):
        with patch.object(sys, "platform", "win32"), patch.object(self.win, "available", return_value=True):
            info = native.capabilities()
            self.assertEqual(info["dialog_candidates"], ["wincred"])
            self.assertEqual(info["storage_candidate"], "windows-credential-manager")
            self.api.CredUIPromptForCredentialsW.return_value = 1223
            with self.assertRaisesRegex(native.Refusal, "^CANCELLED$"):
                native.ask("demo", terminal=False)
            self.api.CredUIPromptForCredentialsW.assert_called_once()

    def test_prompt_has_no_auto_save_and_scrubs_buffer(self):
        seen = []
        def submit(info, target, ctx, error, user, usersize, field, size, save, flags):
            self.assertTrue(flags & 0x2)
            self.assertTrue(flags & 0x80)
            self.assertTrue(flags & 0x40000)
            self.assertTrue(flags & 0x100000)
            self.assertTrue(target.startswith("meta-pc-corp:"))
            field.value = VALUE.decode()
            seen.append(field)
            return 0
        self.api.CredUIPromptForCredentialsW.side_effect = submit
        self.assertEqual(self.win.prompt("test"), VALUE)
        self.assertEqual(seen[0].value, "")

    def test_store_scoped_to_app_local_user_and_wiped(self):
        seen = []
        def store(ptr, flags):
            item = ptr._obj
            self.assertEqual(item.TargetName, "meta-pc-corp:v1:" + self.target)
            self.assertEqual((item.Type, item.Persist, flags), (1, 2, 0))
            self.assertEqual(c.string_at(item.CredentialBlob, item.CredentialBlobSize), VALUE)
            seen.append(item)
            return 1
        self.api.CredWriteW.side_effect = store
        # Keep the allocation alive while inspecting it after the call.
        allocation = c.create_string_buffer(VALUE)
        with patch.object(c, "create_string_buffer", return_value=allocation):
            self.win.vault("store", self.target, VALUE)
        self.assertEqual(seen[0].CredentialBlob, c.addressof(allocation))
        self.assertEqual(allocation.raw, bytes(len(allocation)))
        self.win.vault("clear", self.target)
        self.api.CredDeleteW.assert_called_once_with("meta-pc-corp:v1:" + self.target, 1, 0)

    def test_no_external_target_and_no_unknown_operations(self):
        for mode, target in (("list", self.target), ("lookup", "external"), ("clear", "")):
            with self.assertRaises(native.Refusal):
                self.win.vault(mode, target)
        self.api.CredReadW.assert_not_called()
        self.api.CredDeleteW.assert_not_called()

    def test_blob_size_checked_before_pending_registry_state(self):
        with patch.object(sys, "platform", "win32"):
            with self.assertRaisesRegex(native.Refusal, "^INVALID_INPUT$"):
                native.validate_for_store(b"x" * 2561)

    def test_native_error_no_echo(self):
        self.api.CredWriteW.return_value = 0
        with self.assertRaisesRegex(native.Refusal, "^VAULT_OPERATION_FAILED$"):
            self.win.vault("store", self.target, VALUE)
        self.api.CredWriteW.reset_mock()
        with self.assertRaises(native.Refusal):
            self.win.vault("store", self.target, b"x" * 2561)
        self.api.CredWriteW.assert_not_called()

    def test_lookup_validates_lengths_and_always_frees(self):
        item = self.win.Credential()
        item.Type = 1
        item.TargetName = "meta-pc-corp:v1:" + self.target
        blob = c.create_string_buffer(VALUE)
        item.CredentialBlob = c.addressof(blob)
        def read(name, kind, flags, result):
            c.cast(result, c.POINTER(c.POINTER(self.win.Credential)))[0] = c.pointer(item)
            return 1
        self.api.CredReadW.side_effect = read
        item.CredentialBlobSize = 2561
        with self.assertRaises(native.Refusal):
            self.win.vault("lookup", self.target)
        item.CredentialBlobSize = len(VALUE)
        self.assertEqual(self.win.vault("lookup", self.target), VALUE)
        self.assertEqual(self.api.CredFree.call_count, 2)
        self.assertEqual(blob.value, b"")


if __name__ == "__main__":
    unittest.main()
