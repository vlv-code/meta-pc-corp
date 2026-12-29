"""A32 trust-migration wave RED suite (TDD: contracts written before implementation).

Field report (1.3.1 -> 1.4.2 attic update) established the coverage gap: trust
registration lives ONLY in the init path; update/verify/inspect surface nothing
about trust; plugin.js silently noops for untrusted attics (guard INACTIVE, not
deny); an unconditional UP_TO_DATE stop in the update skill hides all of it;
and a presented provider endpoint is correctly denied under loopback-only
corp-strict with no migration-time agreement anchor. These pins make the
migration state VISIBLE and GOVERNED on every diagnostic surface.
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


class TestTrustMigrationDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        from scripts._delivery import register_trusted_attic, unregister_trusted_attic

        self._register = register_trusted_attic
        self._unregister = unregister_trusted_attic
        self._tmp = tempfile.TemporaryDirectory(prefix="mpc-trustmig-")
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "ATTIC_", "META_PC_CORP_"))}
        env.update(
            HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.home / ".config"),
            XDG_DATA_HOME=str(self.home / ".local" / "share"),
            XDG_CACHE_HOME=str(self.home / ".cache"),
            META_PC_CORP_TRUST_REGISTRY=str(self.home / ".config" / "meta-pc-corp" / "trusted-attics.json"),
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

        self.book = self.base / "book"
        res = init_workspace(
            self.book,
            harness="opencode",
            allowed_models=["local/attic-verify"],
            install_hooks=True,
            hooks_mode="required",
            source_repo=PRODUCT,
        )
        self.assertEqual(res["status"], "OK", res)
        # Simulate the pre-1.4.2 / unconsented state: no trust key present.
        self.assertTrue(self._unregister(self.book))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_update(self, *args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, str(UPDATE_CLI), *args, "--target", str(self.book), "--json"],
            capture_output=True, text=True, cwd=str(self.base), env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    # -- P0-1: inspect surfaces trust state ---------------------------------
    def test_inspect_surfaces_trust_registered_and_missing(self) -> None:
        from scripts.inspect_attic import inspect_workspace

        res = inspect_workspace(self.book, harness="opencode")
        trust = res.get("diagnostics", {}).get("trust")
        self.assertIsInstance(trust, dict, "inspect payload must carry a trust block")
        self.assertFalse(trust["registered"])
        self.assertEqual(
            trust["registry"],
            Path(self.env["META_PC_CORP_TRUST_REGISTRY"]).as_posix(),
        )
        self.assertFalse(trust["guard_active"])
        self._register(self.book, harness="opencode")
        res2 = inspect_workspace(self.book, harness="opencode")
        trust2 = res2["diagnostics"]["trust"]
        self.assertTrue(trust2["registered"])
        self.assertTrue(trust2["guard_active"])
        self.assertIsNotNone(trust2["trusted_at"])

    # -- P0-1: verify surfaces trust without failing config sanity ----------
    def test_verify_surfaces_trust_and_action_required_overall(self) -> None:
        from hooks.install import verify_harness

        res = verify_harness(self.book, "opencode")
        trust = res.get("trust")
        self.assertIsInstance(trust, dict, "verify payload must carry a trust block")
        self.assertFalse(trust["registered"])
        self.assertEqual(res.get("overall"), "ACTION_REQUIRED")
        self.assertTrue(res["ok"], "trust MISSING must NOT fail the config-sanity gate")
        self._register(self.book, harness="opencode")
        res2 = verify_harness(self.book, "opencode")
        self.assertTrue(res2["trust"]["registered"])
        self.assertEqual(res2.get("overall"), "PASS")

    # -- P0-1/P0-2: update check carries trust + migration notices + split --
    def test_update_check_reports_trust_missing_and_split(self) -> None:
        res = self._run_update("check", "--source", str(PRODUCT))
        trust = res.get("trust")
        self.assertIsInstance(trust, dict, "update check must carry a trust block")
        self.assertFalse(trust["registered"])
        codes = [n["code"] for n in res.get("migration_notices", [])]
        self.assertIn("TRUST_NOT_REGISTERED", codes)
        split = res.get("status_split")
        self.assertIsInstance(split, dict, "update check must carry a status split")
        for field in ("framework", "workspace", "client_adapter", "client_loader",
                      "trust", "model_access", "guard", "overall"):
            self.assertIn(field, split, f"status_split missing field {field}")
        self.assertEqual(split["trust"], "MISSING")
        self.assertEqual(split["overall"], "ACTION_REQUIRED")
        self.assertEqual(split["framework"], res["status"])

    # -- P0-3: migration compat preflight over declared model/endpoint -----
    def test_update_check_model_access_probe_flags(self) -> None:
        ok = self._run_update(
            "check", "--source", str(PRODUCT),
            "--probe-model", "local/attic-verify",
            "--probe-endpoint", "http://127.0.0.1:8080",
        )
        self.assertEqual(ok["status_split"]["model_access"], "OK")
        self.assertNotIn("ENDPOINT_NOT_ALLOWED", [n["code"] for n in ok.get("migration_notices", [])])

        part = self._run_update(
            "check", "--source", str(PRODUCT),
            "--probe-model", "local/attic-verify",
            "--probe-endpoint", "https://inference.example.com:8443",
        )
        self.assertEqual(part["status_split"]["model_access"], "PARTIAL")
        self.assertIn("ENDPOINT_NOT_ALLOWED", [n["code"] for n in part.get("migration_notices", [])])

        none = self._run_update("check", "--source", str(PRODUCT))
        self.assertEqual(none["status_split"]["model_access"], "not_checked")

    # -- P0-2: governed consent registration on apply ----------------------
    def test_update_apply_register_trust_requires_explicit_flag(self) -> None:
        res = self._run_update(
            "apply", "--source", str(PRODUCT), "--confirm-write",
        )
        self.assertFalse(res["trust"]["registered_after"], "no flag must NOT register trust")
        self.assertIn("TRUST_NOT_REGISTERED", [n["code"] for n in res.get("migration_notices", [])])
        self.assertFalse(self._is_registered())

        res2 = self._run_update(
            "apply", "--source", str(PRODUCT), "--confirm-write", "--register-trust",
        )
        self.assertTrue(res2["trust"]["registered_after"])
        self.assertTrue(self._is_registered())

    def _is_registered(self) -> bool:
        reg_path = Path(self.env["META_PC_CORP_TRUST_REGISTRY"])
        if not reg_path.is_file():
            return False
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        key = self.book.resolve().as_posix()
        key = key.lower() if os.name == "nt" else key
        return key in data.get("attics", {})

    # -- P0-4: hooks-mode preserved across migration ------------------------
    def test_update_apply_preserves_hooks_mode(self) -> None:
        attic_json = self.book / ".attic" / "attic.json"
        before = attic_json.read_bytes()
        mode_before = json.loads(before)["hooks_mode"]
        self.assertEqual(mode_before, "required")
        res = self._run_update(
            "apply", "--source", str(PRODUCT), "--confirm-write", "--register-trust",
        )
        after = json.loads(attic_json.read_bytes())
        self.assertEqual(after["hooks_mode"], mode_before, "migration must not flip hooks mode")
        self.assertEqual(res.get("hooks_mode_preserved"), mode_before)

    # -- P0-5: e2e event through the real JS adapter ------------------------
    @unittest.skipUnless(shutil.which("node"), "node runtime unavailable on host")
    def test_e2e_plugin_trust_gate_required_mode(self) -> None:
        counter_file = self.base / "py_calls.log"
        sc_dir = self.base / "countersite"
        sc_dir.mkdir()
        (sc_dir / "sitecustomize.py").write_text(
            "import os\n"
            "try:\n"
            "    with open(os.environ[\"MPC_CALL_LOG\"], \"a\", encoding=\"utf-8\") as _f:\n"
            "        _f.write(\"call\\n\")\n"
            "except Exception:\n"
            "    pass\n",
            encoding="utf-8",
        )
        plugin_uri = (self.book / ".opencode" / "plugins" / "meta-pc-corp.js").as_uri()
        node_script = f"""
import MetaPcCorpPlugin from {json.dumps(plugin_uri)};
const bucket = {{}};
const mk = (prefix) => ({{
  async hook(name, fn) {{ bucket[prefix + "." + name] = fn; return {{ dispose() {{}} }}; }},
}});
await MetaPcCorpPlugin.setup({{
  location: {{ directory: {json.dumps(str(self.book))} }},
  permission: mk("permission"), session: mk("session"), tool: mk("tool"),
}});
const redEdit = {{
  cwd: {json.dumps(str(self.book))}, sessionID: "s-1", callID: "call-red-1",
  model: {{ providerID: "local", id: "attic-verify" }},
  action: "edit", resources: ["policies/access.md"], effect: "allow",
}};
await bucket["permission.evaluate"](redEdit);
console.log(JSON.stringify({{ effect: redEdit.effect }}));
"""
        env_count = dict(
            self.env,
            META_PC_CORP_PYTHON=str(sys.executable),
            PYTHONPATH=str(sc_dir),
            MPC_CALL_LOG=str(counter_file),
        )
        # Untrusted attic: plugin noops -> zero bridge spawns, no verdict.
        proc = subprocess.run(
            [shutil.which("node"), "--input-type=module", "-e", node_script],
            capture_output=True, text=True, cwd=str(self.base), env=env_count,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(counter_file.exists(), "untrusted attic must noop without spawning the bridge")
        self.assertEqual(
            json.loads(proc.stdout.strip())["effect"], "allow",
            "untrusted attic noop must leave the client effect untouched",
        )

        # Trusted attic + required mode: the event travels plugin -> bridge ->
        # dispatch and the Red-Zone edit is denied end-to-end.
        self._register(self.book, harness="opencode")
        proc2 = subprocess.run(
            [shutil.which("node"), "--input-type=module", "-e", node_script],
            capture_output=True, text=True, cwd=str(self.base), env=env_count,
        )
        self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
        self.assertEqual(
            counter_file.read_text(encoding="utf-8").strip().split("\n").count("call"), 1,
            "trusted attic must spawn the bridge exactly once",
        )
        self.assertEqual(
            json.loads(proc2.stdout.strip())["effect"], "deny",
            "Red-Zone edit under required mode must deny end-to-end",
        )


if __name__ == "__main__":
    unittest.main()