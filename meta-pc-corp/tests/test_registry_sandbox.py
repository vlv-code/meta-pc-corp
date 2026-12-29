"""A42 registry self-sandboxing pin module (TDD: RED before implementation).

Provenance: H18 INFO-1 (guardian deep security review) — a DIRECT unittest
invocation (``python -m unittest tests.test_acceptance_e2e``) with no env
names the SHARED user-profile trust registry
(``~/.config/meta-pc-corp/trusted-attics.json``) and polluted it with 21
orphan attic keys (cleaned backup-first by the dispatcher, 21->0).
run_parallel.py sandboxes per module subprocess, but nothing protects the
direct-invocation path. This pin locks the defense-in-depth contract:

  1. every registering test module (source matching the audit regex
     ``init_workspace|register_trusted_attic|register_trust``) wires the
     shared helper ``tests/_registry_sandbox.py`` — install() in
     setUpModule, restore() in tearDownModule;
  2. the helper round-trips exactly (sentinel env value back, temp dir gone;
     a None env value is POPPED on restore, never left empty-string);
  3. ``test_credentials.py`` stays whitelisted HONESTLY — its per-test
     ``mock.patch.dict`` sandbox must not silently disappear later.

Exclusions: this module itself (a pin, not a registrant) and
test_credentials.py (already self-sandboxed per-test — A41 wave).
Discovery is RUNTIME (same regex as the static audit), so a future
registering module is caught automatically.

Tally note: +3 tests (866 -> 869); battery 23 -> 24 modules.
"""
import os
import re
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REGISTERING_RE = re.compile(r"init_workspace|register_trusted_attic|register_trust")
SELF_NAME = "test_registry_sandbox.py"
WHITELIST = {"test_credentials.py"}  # per-test mock.patch.dict sandbox (A41)

SANDBOX_NEEDLES = (
    "from tests._registry_sandbox import",
    "def setUpModule",
    "_reg_install()",
    "def tearDownModule",
    "_reg_restore()",
)


class TestRegistrySandboxContract(unittest.TestCase):
    # -- structural pin: every registering module is wired -------------------
    def test_all_registering_modules_sandboxed(self) -> None:
        registering = []
        for path in sorted(TESTS_DIR.glob("test_*.py")):
            if path.name == SELF_NAME:
                continue
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if REGISTERING_RE.search(source):
                registering.append(path)
        targets = [p for p in registering if p.name not in WHITELIST]
        # Discovery sanity: the audit regex must still find registrants
        # (a silent zero would mask every subTest below).
        self.assertGreaterEqual(
            len(targets), 17,
            f"runtime discovery found only {len(targets)} registrants — "
            "audit regex or tests/ layout changed; re-audit the wire list",
        )
        for path in targets:
            source = path.read_text(encoding="utf-8", errors="replace")
            with self.subTest(module=path.name):
                for needle in SANDBOX_NEEDLES:
                    self.assertIn(
                        needle, source,
                        f"{path.name} must wire the registry sandbox "
                        f"(missing {needle!r})",
                    )

    # -- functional pin: helper round-trip ------------------------------------
    def test_helper_install_restore_roundtrip(self) -> None:
        from tests._registry_sandbox import install, restore

        env_key = "META_PC_CORP_TRUST_REGISTRY"
        sentinel = str(TESTS_DIR / "sentinel-registry-do-not-touch.json")
        original = os.environ.get(env_key)
        try:
            os.environ[env_key] = sentinel
            install()
            sandboxed = os.environ.get(env_key)
            self.assertNotEqual(sandboxed, sentinel, "install() must override the env")
            self.assertTrue(
                sandboxed and sandboxed.endswith(os.path.join("trusted-attics.json")),
                f"install() must point inside a fresh temp dir, got {sandboxed!r}",
            )
            sandbox_dir = Path(sandboxed).parent
            self.assertTrue(sandbox_dir.is_dir(), "install() must create the temp dir")
            self.assertIn("mpc-mod-reg-", sandbox_dir.name)
            restore()
            self.assertEqual(
                os.environ.get(env_key), sentinel,
                "restore() must put the exact sentinel back",
            )
            self.assertFalse(sandbox_dir.exists(), "restore() must remove the temp dir")

            # None-env case: restore must POP, never leave an empty string.
            os.environ.pop(env_key, None)
            install()
            self.assertIn(env_key, os.environ, "install() must set the env value")
            restore()
            self.assertNotIn(
                env_key, os.environ,
                "restore() must POP a None-origin env value (not set it to '')",
            )
        finally:
            # Leave the process env exactly as found, sandbox dir gone.
            try:
                restore()
            except Exception:
                pass
            if original is None:
                os.environ.pop(env_key, None)
            else:
                os.environ[env_key] = original

    # -- honesty pin: the whitelist entry stays honest ------------------------
    def test_credentials_whitelist_honesty(self) -> None:
        """test_credentials.py is excluded from wiring because it ALREADY
        sandboxes per-test — this pin fails if that sandbox is ever removed
        while the whitelist (in this module) still excludes it."""
        source = (TESTS_DIR / "test_credentials.py").read_text(
            encoding="utf-8", errors="replace"
        )
        self.assertIn(
            "META_PC_CORP_TRUST_REGISTRY", source,
            "test_credentials.py lost its registry sandbox — update the "
            "whitelist story (wire it or restore the per-test patch)",
        )
        self.assertIn(
            "patch.dict", source,
            "test_credentials.py must keep the per-test mock.patch.dict "
            "registry sandbox (A41 wave contract)",
        )


if __name__ == "__main__":
    unittest.main()