"""A37-W3 unified installation-diagnostics RED suite (TDD: contracts first).

Auditor W3 (packet h-0a8df5ee2ba2): verify, inspect, init and update must
share ONE installation-view schema so all four tools "understand" the install
state identically — Package / Global adapter / Workspace runtime / Trust /
Model access / Endpoint access / Hooks / Duplicate adapters / Runtime
compatibility + Overall. RULES: Overall READY only with evidence that the
WHOLE chain works; any component not probed in the current invocation =
NOT_CHECKED (honest), never a silent OK; refusals stay fail-closed.

Pinned contracts:
  * scripts/_diag.py exposes COMPONENT_KEYS (the nine above), installation_view(),
    NOT_CHECKED_EVIDENCE and is_valid_status(); the status vocabulary is
    {OK, ACTION_REQUIRED, NOT_CHECKED} + the REFUSED_* family.
  * Helper-probed components (read-only, identical across tools): package,
    workspace_runtime, trust, global_adapter, duplicate_adapters. Tool-supplied
    components (hooks, model_access, endpoint_access, runtime_compatibility)
    default to NOT_CHECKED when the invocation did not probe them.
  * An OK-claimed component WITHOUT evidence is demoted to NOT_CHECKED
    (fail-closed honesty — never a silent OK).
  * overall: READY only when every component is OK; any REFUSED_* -> REFUSED
    (enumerated); everything NOT_CHECKED -> NOT_CHECKED; otherwise ->
    ACTION_REQUIRED with not_checked / action_required enumerations.
  * All four tools emit result["installation_view"] with the IDENTICAL
    component key set; every existing output key keeps working (additive).

Fixture isolation: tempdir base, private XDG_CONFIG_HOME, private trust
registry, zero network, zero real-department data.
"""
import json
import os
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



EXPECTED_COMPONENTS = (
    "package", "global_adapter", "workspace_runtime", "trust",
    "model_access", "endpoint_access", "hooks",
    "duplicate_adapters", "runtime_compatibility",
)
TOOL_SUPPLIED = ("hooks", "model_access", "endpoint_access", "runtime_compatibility")


class TestUnifiedDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mpc-unidiag-")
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

        from scripts.init_attic import init_workspace

        self._init = init_workspace
        self.client_config_dir = Path(env["XDG_CONFIG_HOME"]) / "opencode"
        self.addCleanup(self._tmp.cleanup)

    def make_attic(self, name="book", *, register=True, **kwargs) -> Path:
        from scripts._delivery import register_trusted_attic, unregister_trusted_attic

        root = self.base / name
        res = self._init(
            root,
            harness="opencode",
            allowed_models=["local/attic-verify"],
            install_hooks=True,
            source_repo=PRODUCT,
            client_config_dir=self.client_config_dir,
            **kwargs,
        )
        self.assertEqual(res["status"], "OK", res)
        if not register:
            self.assertTrue(unregister_trusted_attic(root))
        else:
            register_trusted_attic(root, harness="opencode")
        return root

    def full_probed(self, marker="fixture probe"):
        """Synthetic tool-supplied evidence: every tool component probed OK."""
        return {
            key: {"status": "OK", "evidence": f"{marker}: {key} probed"}
            for key in TOOL_SUPPLIED
        }

    # -- schema + vocabulary --------------------------------------------------
    def test_schema_constants_and_vocabulary(self) -> None:
        from scripts._diag import COMPONENT_KEYS, is_valid_status

        self.assertEqual(tuple(COMPONENT_KEYS), EXPECTED_COMPONENTS)
        for good in ("OK", "ACTION_REQUIRED", "NOT_CHECKED",
                     "REFUSED_INCOMPATIBLE_PACKAGE", "REFUSED_AMBIGUOUS"):
            self.assertTrue(is_valid_status(good), good)
        for bad in ("", "FINE", "ok", "PASS", "READY"):
            self.assertFalse(is_valid_status(bad), bad)

    # -- READY only with whole-chain evidence ----------------------------------
    def test_full_evidence_ready(self) -> None:
        from scripts._diag import installation_view

        book = self.make_attic()
        view = installation_view(book, probed=self.full_probed())
        self.assertEqual(view["overall"], "READY", view)
        for key, comp in view["components"].items():
            self.assertEqual(comp["status"], "OK", f"{key}: {comp}")
            self.assertTrue(comp.get("evidence"), f"{key} must carry probe evidence")
        self.assertEqual(view["not_checked_components"], [])

    def test_unprobed_tool_components_are_not_checked(self) -> None:
        from scripts._diag import NOT_CHECKED_EVIDENCE, installation_view

        book = self.make_attic()
        view = installation_view(book, probed={})
        self.assertNotEqual(view["overall"], "READY")
        for key in TOOL_SUPPLIED:
            comp = view["components"][key]
            self.assertEqual(comp["status"], "NOT_CHECKED", key)
            self.assertEqual(comp["evidence"], NOT_CHECKED_EVIDENCE)
        self.assertIn("hooks", view["not_checked_components"])
        # helper-probed components still reflect the fixture reality
        self.assertEqual(view["components"]["workspace_runtime"]["status"], "OK")
        self.assertEqual(view["components"]["trust"]["status"], "OK")

    def test_trust_missing_action_required(self) -> None:
        from scripts._diag import installation_view

        book = self.make_attic(register=False)  # init registered, then unregistered
        view = installation_view(book, probed=self.full_probed())
        trust = view["components"]["trust"]
        self.assertEqual(trust["status"], "ACTION_REQUIRED", trust)
        self.assertTrue(trust.get("evidence"))
        self.assertNotEqual(view["overall"], "READY")
        self.assertIn("trust", view["action_required_components"])

    # -- fail-closed honesty rules ----------------------------------------------
    def test_ok_without_evidence_is_downgraded(self) -> None:
        from scripts._diag import installation_view

        book = self.make_attic()
        probed = self.full_probed()
        probed["hooks"] = {"status": "OK"}  # no evidence field
        view = installation_view(book, probed=probed)
        hooks = view["components"]["hooks"]
        self.assertEqual(hooks["status"], "NOT_CHECKED",
                         "OK-claimed component without evidence must be demoted")
        self.assertNotEqual(view["overall"], "READY")

    def test_invalid_status_is_rejected(self) -> None:
        from scripts._diag import installation_view

        book = self.make_attic()
        probed = self.full_probed()
        probed["hooks"] = {"status": "FINE", "evidence": "x"}
        with self.assertRaises(ValueError):
            installation_view(book, probed=probed)

    def test_refused_component_fail_closed_overall(self) -> None:
        from scripts._diag import installation_view

        book = self.make_attic()
        probed = self.full_probed()
        probed["package"] = {
            "status": "REFUSED_INCOMPATIBLE_PACKAGE",
            "evidence": "adapter_api_version=3 outside the supported contract",
        }
        view = installation_view(book, probed=probed)
        self.assertEqual(view["overall"], "REFUSED")
        self.assertIn("package", view["refused_components"])
        self.assertEqual(view["components"]["package"]["status"],
                         "REFUSED_INCOMPATIBLE_PACKAGE")

    def test_everything_not_checked_is_not_checked_overall(self) -> None:
        from scripts._diag import installation_view

        # A non-attic target: the helper's probes find nothing to confirm.
        empty = self.base / "not-an-attic"
        empty.mkdir()
        view = installation_view(empty, probed={})
        statuses = {c["status"] for c in view["components"].values()}
        if statuses == {"NOT_CHECKED"}:
            self.assertEqual(view["overall"], "NOT_CHECKED")
        else:
            # trust on an unregistered/foreign path may honestly be
            # ACTION_REQUIRED — then overall must NOT be READY either.
            self.assertNotEqual(view["overall"], "READY")

    # -- four tools, one schema ---------------------------------------------------
    def test_four_tools_emit_identical_component_schema(self) -> None:
        from scripts._diag import COMPONENT_KEYS, is_valid_status
        from hooks.install import verify_harness
        from scripts.inspect_attic import inspect_workspace
        from scripts.update_attic import check_update

        book = self.make_attic()
        payloads = {
            "verify": verify_harness(book, "opencode"),
            "inspect": inspect_workspace(book, harness="opencode"),
            "update_check": check_update(book, PRODUCT),
        }
        book2 = self.make_attic(name="book-init2")
        init_res = self._init(
            book2, harness="opencode", allowed_models=["local/attic-verify"],
            install_hooks=True, source_repo=PRODUCT,
            client_config_dir=self.client_config_dir,
        )
        self.assertEqual(init_res["status"], "OK", init_res)
        payloads["init"] = init_res

        reference = None
        for tool, payload in payloads.items():
            view = payload.get("installation_view")
            self.assertIsInstance(view, dict, f"{tool} must emit installation_view")
            components = view.get("components")
            self.assertIsInstance(components, dict, f"{tool} view must carry components")
            keys = tuple(sorted(components))
            if reference is None:
                reference = keys
            self.assertEqual(keys, reference, f"{tool} component keys must match")
            self.assertEqual(set(keys), set(COMPONENT_KEYS),
                             f"{tool} must carry exactly the nine components")
            self.assertIn(view.get("overall"),
                          ("READY", "ACTION_REQUIRED", "NOT_CHECKED", "REFUSED"),
                          f"{tool} overall must be honest")
            for key, comp in components.items():
                self.assertTrue(is_valid_status(comp.get("status")),
                                f"{tool}/{key} invalid status {comp.get('status')!r}")

    def test_wiring_is_additive(self) -> None:
        from hooks.install import verify_harness
        from scripts.inspect_attic import inspect_workspace
        from scripts.update_attic import check_update

        book = self.make_attic()
        verify_res = verify_harness(book, "opencode")
        for key in ("ok", "checks", "errors", "config"):
            self.assertIn(key, verify_res, f"verify lost legacy key {key}")
        inspect_res = inspect_workspace(book, harness="opencode")
        for key in ("state", "diagnostics", "readiness", "metrics"):
            self.assertIn(key, inspect_res, f"inspect lost legacy key {key}")
        check_res = check_update(book, PRODUCT)
        for key in ("status", "status_split", "trust", "migration_notices"):
            self.assertIn(key, check_res, f"update check lost legacy key {key}")
        init_res = self._init(
            self.base / "book-add", harness="opencode",
            allowed_models=["local/attic-verify"], install_hooks=True,
            source_repo=PRODUCT, client_config_dir=self.client_config_dir,
        )
        for key in ("status", "detected_adapters", "adapter_topology", "report_path"):
            self.assertIn(key, init_res, f"init lost legacy key {key}")


if __name__ == "__main__":
    unittest.main()