"""A37-W1 adapter-topology RED suite (TDD: contracts written before implementation).

Auditor W1 (packet h-92e5680c4b51): the global JS plugin is the canonical
OpenCode adapter scheme (installed once per user); init-attic deploys the LOCAL
runtime (.attic/scripts, skills, hooks, adapters) and registers trust;
re-installing the JS client plugin at every attic init is NOT required.
Conflicting/duplicate adapter copies must be DETECTED (owner-marked list +
NONE/SINGLE/DUPLICATE verdict) and migrated in a managed, consent-gated way:
never auto-delete user files; ambiguous duplicates fail closed with an honest
reason.

Pinned contracts:
  * detect_installed_adapters gains ADDITIVE keys only: adapter_copies,
    duplicate_verdict, canonical_scope, duplicate_reason (legacy keys keep
    working for every existing consumer).
  * migrate_duplicate_adapters: consent=False -> REFUSED_NO_CONSENT (zero
    mutations, proposal listed); unambiguous DUPLICATE -> the per-attic client
    copy is QUARANTINED (moved, never deleted; provenance sidecar written) and
    the managed v2 global stays canonical; ambiguous cases (foreign copies
    involved, multiple managed globals) -> REFUSED_AMBIGUOUS, zero mutations.
  * update check surfaces the DUPLICATE_ADAPTERS notice + adapter_topology view;
    update apply migrates ONLY with the --migrate-adapters consent flag (even on
    the UP_TO_DATE early-return path).
  * init surfaces adapter_topology + adapter_notices and NEVER mutates adapter
    copies on its own; with the migrate_adapters consent the per-attic client
    copy is quarantined post-deploy.
  * preexisting_adapter_ok behavior is UNCHANGED (required-mode pins, both the
    adapter-present OK leg and the no-adapter INCOMPLETE_INIT leg).

Fixture isolation: tempdir base, private XDG_CONFIG_HOME (global plugins dir is
the fixture's, never the operator's), private trust registry, zero network,
zero real-department data.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PRODUCT = Path(__file__).resolve().parents[1]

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


UPDATE_CLI = PRODUCT / "scripts" / "update_attic.py"

LEGACY_DETECT_KEYS = (
    "status", "target", "supported_harnesses", "opencode_supported",
    "detected_adapters", "detected_harnesses", "local_configs_present",
    "active_opencode", "identity_mismatches", "recommendation", "rc",
)
NEW_DETECT_KEYS = (
    "adapter_copies", "duplicate_verdict", "canonical_scope", "duplicate_reason",
)


class TestAdapterTopology(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mpc-adaptertopo-")
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "ATTIC_", "META_PC_CORP_"))
        }
        env.update(
            HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.base / "xdg"),
            XDG_DATA_HOME=str(self.home / ".local" / "share"),
            XDG_CACHE_HOME=str(self.home / ".cache"),
            META_PC_CORP_TRUST_REGISTRY=str(
                self.home / ".config" / "meta-pc-corp" / "trusted-attics.json"
            ),
            PYTHONDONTWRITEBYTECODE="1",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
        )
        self.env = env
        self._env_patch = patch.dict(os.environ, {
            "XDG_CONFIG_HOME": env["XDG_CONFIG_HOME"],
            "META_PC_CORP_TRUST_REGISTRY": env["META_PC_CORP_TRUST_REGISTRY"],
        })
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        from scripts._delivery import detect_installed_adapters
        from scripts.init_attic import init_workspace
        from hooks.install import install_global_adapter

        self._detect = detect_installed_adapters
        self._init = init_workspace
        self._install_global = install_global_adapter
        # install_global_adapter / detect_installed_adapters take the CLIENT
        # CONFIG dir (they append "plugins" themselves) — the fixture must
        # mirror that convention exactly.
        self.client_config_dir = Path(env["XDG_CONFIG_HOME"]) / "opencode"
        self.global_dir = self.client_config_dir / "plugins"
        self.addCleanup(self._tmp.cleanup)

    # -- fixture helpers ----------------------------------------------------
    def make_attic(self, name="book", *, install_hooks=True, **kwargs) -> Path:
        root = self.base / name
        res = self._init(
            root,
            harness="opencode",
            allowed_models=["local/attic-verify"],
            install_hooks=install_hooks,
            source_repo=PRODUCT,
            client_config_dir=self.client_config_dir,
            **kwargs,
        )
        self.assertEqual(res["status"], "OK", res)
        return root

    def managed_global(self, name="meta-pc-corp.js") -> Path:
        """Render the canonical managed global copy (real installer); alias if asked."""
        res = self._install_global("opencode", config_dir=self.client_config_dir)
        self.assertEqual(res["status"], "OK", res)
        src = Path(res["plugin_path"])
        if name == src.name:
            return src
        dest = self.global_dir / name
        dest.write_bytes(src.read_bytes())
        return dest

    def foreign_global(self, name="meta-pc-corp.js") -> Path:
        """A user-authored file at the canonical global name WITHOUT the owner marker."""
        self.global_dir.mkdir(parents=True, exist_ok=True)
        dest = self.global_dir / name
        dest.write_text(
            "// user-authored file, no owner marker\nexport default { id: 'user-thing' };\n",
            encoding="utf-8",
        )
        return dest

    def local_client(self, book: Path) -> Path:
        return book / ".opencode" / "plugins" / "meta-pc-corp.js"

    def quarantine_dir(self, book: Path) -> Path:
        return book / ".attic" / "runtime" / "deprecated-adapters"

    def duplicate_state(self) -> tuple[Path, Path, Path]:
        """book (local client copy) + managed global -> DUPLICATE topology."""
        book = self.make_attic()
        self.managed_global()
        return book, self.local_client(book), self.global_dir / "meta-pc-corp.js"

    def _run_update(self, *args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, str(UPDATE_CLI), *args, "--json"],
            capture_output=True, text=True, cwd=str(self.base), env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    # -- verdict: NONE / SINGLE / DUPLICATE ---------------------------------
    def test_verdict_none_without_client_copies(self) -> None:
        book = self.make_attic(install_hooks=False)
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "NONE")
        clients = [c for c in det["adapter_copies"] if c["role"] == "client"]
        self.assertEqual(clients, [], "no client copy may be invented when none exists")
        for key in NEW_DETECT_KEYS:
            self.assertIn(key, det)

    def test_verdict_single_local_client(self) -> None:
        book = self.make_attic()
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "SINGLE")
        self.assertEqual(det["canonical_scope"], "local-client")
        clients = [c for c in det["adapter_copies"] if c["role"] == "client"]
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0]["scope"], "local-client")
        self.assertTrue(clients[0]["managed_by_meta_pc_corp"])
        self.assertEqual(clients[0]["owner"], "meta-pc-corp")

    def test_verdict_duplicate_global_plus_local(self) -> None:
        book, local, globl = self.duplicate_state()
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "DUPLICATE")
        self.assertEqual(det["canonical_scope"], "global",
                         "exactly one managed v2 global -> global is canonical")
        self.assertTrue(det["duplicate_reason"], "DUPLICATE must carry an honest reason")
        clients = [c for c in det["adapter_copies"] if c["role"] == "client"]
        scopes = sorted(c["scope"] for c in clients)
        self.assertEqual(scopes, ["global", "local-client"])
        for entry in clients:
            self.assertEqual(entry["owner"], "meta-pc-corp")
            self.assertTrue(entry["managed_by_meta_pc_corp"])
            self.assertTrue(entry["loaded_by_client"])
        runtime = [c for c in det["adapter_copies"] if c["role"] == "runtime"]
        self.assertEqual(len(runtime), 1, "the deployed .attic runtime copy is enumerated")
        self.assertFalse(runtime[0]["loaded_by_client"])
        self.assertEqual(Path(runtime[0]["path"]), book / ".attic" / "adapters" / "opencode" / "plugin.js")

    def test_detect_keys_are_additive_only(self) -> None:
        book = self.make_attic()
        det = self._detect(book, client_config_dir=self.client_config_dir)
        for key in LEGACY_DETECT_KEYS:
            self.assertIn(key, det, f"legacy detect key {key} must keep working")
        for key in NEW_DETECT_KEYS:
            self.assertIn(key, det, f"new detect key {key} must be present")

    # -- migration: consent gate --------------------------------------------
    def test_migration_refused_without_consent(self) -> None:
        from scripts._delivery import migrate_duplicate_adapters

        book, local, globl = self.duplicate_state()
        local_before = local.read_bytes()
        global_before = globl.read_bytes()
        res = migrate_duplicate_adapters(book, client_config_dir=self.client_config_dir, consent=False)
        self.assertEqual(res["status"], "REFUSED_NO_CONSENT")
        self.assertFalse(res["moved"], "no consent -> ZERO mutations")
        self.assertEqual(local.read_bytes(), local_before, "local copy untouched")
        self.assertEqual(globl.read_bytes(), global_before, "global copy untouched")
        self.assertFalse(self.quarantine_dir(book).exists(), "no quarantine dir without consent")
        self.assertTrue(res.get("proposed"), "refusal must list the proposal")

    def test_migration_consent_quarantines_local_keeps_global(self) -> None:
        from scripts._delivery import migrate_duplicate_adapters

        book, local, globl = self.duplicate_state()
        local_before = local.read_bytes()
        global_before = globl.read_bytes()
        res = migrate_duplicate_adapters(book, client_config_dir=self.client_config_dir, consent=True)
        self.assertEqual(res["status"], "OK", res)
        self.assertEqual(len(res["moved"]), 1)
        moved = res["moved"][0]
        self.assertEqual(Path(moved["from"]), local)
        self.assertFalse(local.exists(), "per-attic client copy moved out of the load path")
        self.assertTrue(Path(moved["to"]).is_file(), "quarantined copy must exist (moved, never deleted)")
        self.assertEqual(Path(moved["to"]).read_bytes(), local_before,
                         "quarantine preserves the bytes exactly")
        sidecar = Path(moved["provenance"])
        self.assertTrue(sidecar.is_file(), "provenance sidecar required")
        provenance = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(provenance["old_path"], local.as_posix())
        self.assertEqual(globl.read_bytes(), global_before, "canonical global untouched")
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "SINGLE")
        self.assertEqual(det["canonical_scope"], "global")

    def test_migration_ambiguous_foreign_global_fail_closed(self) -> None:
        from scripts._delivery import migrate_duplicate_adapters

        book = self.make_attic()
        foreign = self.foreign_global()
        local = self.local_client(book)
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "DUPLICATE")
        self.assertIsNone(det["canonical_scope"],
                          "foreign global -> no canonical may be selected")
        foreign_before = foreign.read_bytes()
        local_before = local.read_bytes()
        res = migrate_duplicate_adapters(book, client_config_dir=self.client_config_dir, consent=True)
        self.assertEqual(res["status"], "REFUSED_AMBIGUOUS")
        self.assertTrue(res.get("reason"), "ambiguity must carry an honest reason")
        self.assertEqual(foreign.read_bytes(), foreign_before, "user file never moved")
        self.assertEqual(local.read_bytes(), local_before, "local copy untouched")
        self.assertFalse(res["moved"])

    def test_migration_ambiguous_multi_global_fail_closed(self) -> None:
        from scripts._delivery import migrate_duplicate_adapters

        book = self.make_attic()
        g1 = self.managed_global()
        g2 = self.managed_global("meta-pc-corp-alt.js")
        local = self.local_client(book)
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "DUPLICATE")
        self.assertIsNone(det["canonical_scope"],
                          "two managed globals -> canonical selection is ambiguous")
        before = {p: p.read_bytes() for p in (g1, g2, local)}
        res = migrate_duplicate_adapters(book, client_config_dir=self.client_config_dir, consent=True)
        self.assertEqual(res["status"], "REFUSED_AMBIGUOUS")
        for path, raw in before.items():
            self.assertTrue(path.is_file(), f"{path} must survive an ambiguous refusal")
            self.assertEqual(path.read_bytes(), raw)
        self.assertFalse(res["moved"])

    def test_migration_not_duplicate_is_honest_noop(self) -> None:
        from scripts._delivery import migrate_duplicate_adapters

        book = self.make_attic()  # SINGLE (local only)
        res = migrate_duplicate_adapters(book, client_config_dir=self.client_config_dir, consent=True)
        self.assertEqual(res["status"], "NOT_DUPLICATE")
        self.assertFalse(res["moved"])
        self.assertTrue(self.local_client(book).is_file(), "SINGLE state must not be touched")

    # -- update check / apply wiring -----------------------------------------
    def test_update_check_surfaces_duplicate_notice(self) -> None:
        book, _local, _globl = self.duplicate_state()
        res = self._run_update("check", "--source", str(PRODUCT), "--target", str(book))
        topo = res.get("adapter_topology")
        self.assertIsInstance(topo, dict, "update check must carry the adapter topology view")
        self.assertEqual(topo["duplicate_verdict"], "DUPLICATE")
        codes = [n["code"] for n in res.get("migration_notices", [])]
        self.assertIn("DUPLICATE_ADAPTERS", codes)

    def test_update_apply_consent_gate(self) -> None:
        book, local, _globl = self.duplicate_state()
        res1 = self._run_update("apply", "--source", str(PRODUCT), "--target", str(book),
                                "--confirm-write")
        self.assertFalse(self.quarantine_dir(book).exists(),
                         "apply WITHOUT the consent flag must not migrate")
        self.assertTrue(local.is_file())

        res2 = self._run_update("apply", "--source", str(PRODUCT), "--target", str(book),
                                "--confirm-write", "--migrate-adapters")
        migration = res2.get("adapter_migration")
        self.assertIsInstance(migration, dict, "consented apply must report the migration")
        self.assertEqual(migration["status"], "OK", migration)
        self.assertFalse(local.exists(), "consented apply quarantines the per-attic client copy")
        self.assertTrue(self.quarantine_dir(book).is_dir())

    # -- init wiring ----------------------------------------------------------
    def test_init_surfaces_topology_and_never_mutates_without_flag(self) -> None:
        self.managed_global()
        book = self.base / "book-init"
        res = self._init(
            book, harness="opencode", allowed_models=["local/attic-verify"],
            install_hooks=True, source_repo=PRODUCT, client_config_dir=self.client_config_dir,
        )
        self.assertEqual(res["status"], "OK", res)
        local = self.local_client(book)
        self.assertTrue(local.is_file(), "install_hooks renders the local client copy")
        topo = res.get("adapter_topology")
        self.assertIsInstance(topo, dict, "init report must carry the adapter topology")
        self.assertEqual(topo["duplicate_verdict"], "DUPLICATE")
        notices = res.get("adapter_notices") or []
        self.assertIn("DUPLICATE_ADAPTERS", [n.get("code") for n in notices])
        self.assertTrue(local.is_file(), "init NEVER mutates adapter copies without consent")
        self.assertFalse(self.quarantine_dir(book).exists())

    def test_init_migrate_flag_quarantines_post_deploy(self) -> None:
        self.managed_global()
        book = self.base / "book-migrated"
        res = self._init(
            book, harness="opencode", allowed_models=["local/attic-verify"],
            install_hooks=True, source_repo=PRODUCT,
            client_config_dir=self.client_config_dir, migrate_adapters=True,
        )
        self.assertEqual(res["status"], "OK", res)
        migration = res.get("adapter_migration")
        self.assertIsInstance(migration, dict, "consented init must report the migration")
        self.assertEqual(migration["status"], "OK", migration)
        self.assertFalse(self.local_client(book).exists(),
                         "consent quarantines the per-attic client copy post-deploy")
        self.assertTrue(self.quarantine_dir(book).is_dir())
        det = self._detect(book, client_config_dir=self.client_config_dir)
        self.assertEqual(det["duplicate_verdict"], "SINGLE")
        self.assertEqual(det["canonical_scope"], "global")

    # -- preexisting_adapter_ok unchanged (regression pins) --------------------
    def test_required_mode_with_global_adapter_ok(self) -> None:
        self.managed_global()
        res = self._init(
            self.base / "book-req", harness="opencode",
            allowed_models=["local/attic-verify"],
            install_hooks=False, hooks_mode="required",
            source_repo=PRODUCT, client_config_dir=self.client_config_dir,
        )
        self.assertEqual(res["status"], "OK", res.get("failure_reasons"))

    def test_required_mode_without_any_adapter_incomplete(self) -> None:
        res = self._init(
            self.base / "book-noadapter", harness="opencode",
            allowed_models=["local/attic-verify"],
            install_hooks=False, hooks_mode="required",
            source_repo=PRODUCT, client_config_dir=self.client_config_dir,
        )
        self.assertEqual(res["status"], "INCOMPLETE_INIT")
        self.assertNotEqual(res.get("rc"), 0)
        # failure reasons ride the on-disk init report (the result dict carries
        # status/rc only) — pin the no-adapter refusal through its honest channel.
        report_path = Path(res["target"]) / res["report_path"]
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(
            "hooks_mode=required" in str(report.get("reason", "")),
            "the no-adapter refusal must survive W1 unchanged",
        )


if __name__ == "__main__":
    unittest.main()