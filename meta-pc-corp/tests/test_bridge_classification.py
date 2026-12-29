"""A33 bridge skill-load classification RED suite (TDD: contracts before fix).

Field report (1.4.2 active guard): bridge.py's write-gate enters on bare
`"resources" in tool_input`; OpenCode also presents resources on SKILL LOAD
events, so init-attic/scan-attic skill loads were classified as WRITE and
denied by the write policy — while plain reads survived. The fix classifies
skill loads as READ (model-access + endpoint checks preserved by the access
gate); these pins hold the fix from widening or weakening anything else.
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


BRIDGE = PRODUCT / "adapters" / "opencode" / "bridge.py"


class TestBridgeSkillLoadClassification(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mpc-bridgecls-")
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
            current_model="local/attic-verify",
            source_repo=PRODUCT,
        )
        self.assertEqual(res["status"], "OK", res)
        self.skill_path = self.book / ".attic" / "skills" / "init-attic" / "SKILL.md"
        self.assertTrue(self.skill_path.is_file(), "deployed skill fixture missing")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _verdict(self, payload: dict, red: str = "deny") -> str:
        proc = subprocess.run(
            [
                sys.executable, str(BRIDGE), "--event", "permission-evaluate",
                "--cwd", str(self.book), "--red-policy", red,
            ],
            input=json.dumps(payload),
            capture_output=True, text=True, cwd=str(self.base), env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        obj = json.loads(proc.stdout)
        return str(obj.get("effect") or obj.get("decision"))

    # -- the fix: skill loads classify as READ (RED before the fix) --------
    def test_skill_load_classified_read_allows(self) -> None:
        verdict = self._verdict({
            "tool_name": "skill",
            "model": "local/attic-verify",
            "resources": [str(self.skill_path)],
        })
        self.assertEqual(verdict, "allow", "skill load must classify as READ, not WRITE")

    def test_skill_load_name_variants_allows(self) -> None:
        for name in ("load_skill", "skill_load", "use_skill", "invoke_skill", "read_skill"):
            verdict = self._verdict({
                "tool_name": name,
                "model": "local/attic-verify",
                "resources": [str(self.skill_path)],
            })
            self.assertEqual(verdict, "allow", f"skill-load variant {name!r} must classify as READ")

    # -- regression pins: the fix widens and weakens NOTHING ---------------
    def test_read_with_resources_still_read(self) -> None:
        verdict = self._verdict({
            "tool_name": "read",
            "model": "local/attic-verify",
            "resources": [str(self.book / "AGENTS.md")],
        })
        self.assertEqual(verdict, "allow")

    def test_write_with_resources_still_gated(self) -> None:
        verdict = self._verdict({
            "tool_name": "edit",
            "model": "local/attic-verify",
            "resources": [str(self.book / "policies" / "access.md")],
        })
        self.assertEqual(verdict, "deny", "Red-Zone edit under write gate must stay denied")

    def test_unknown_tool_with_resources_fail_closed(self) -> None:
        verdict = self._verdict({
            "tool_name": "mystery_tool",
            "model": "local/attic-verify",
            "resources": [str(self.book / "AGENTS.md")],
        })
        self.assertNotEqual(
            verdict, "allow",
            "unclassified tool carrying resources stays fail-closed through the write gate",
        )

    def test_skill_load_unlisted_model_denied(self) -> None:
        verdict = self._verdict({
            "tool_name": "skill",
            "model": "cloud/unlisted",
            "resources": [str(self.skill_path)],
        })
        self.assertEqual(verdict, "deny", "read classification must NOT weaken the model-access gate")

    def test_skill_load_external_endpoint_denied(self) -> None:
        verdict = self._verdict({
            "tool_name": "skill",
            "model": "local/attic-verify",
            "baseURL": "https://inference.example.com:8443",
            "resources": [str(self.skill_path)],
        })
        self.assertEqual(verdict, "deny", "read classification must NOT weaken the endpoint gate")

    def test_question_with_resources_dialog_passthrough(self) -> None:
        verdict = self._verdict({
            "tool_name": "question",
            "model": "local/attic-verify",
            "resources": [str(self.book / "AGENTS.md")],
        })
        self.assertEqual(verdict, "allow", "operator dialog tools stay available (anti-self-lockout)")

    def test_unknown_tool_without_resources_posture_unchanged(self) -> None:
        verdict = self._verdict({
            "tool_name": "mystery_plain",
            "model": "local/attic-verify",
        })
        self.assertEqual(
            verdict, "allow",
            "pre-existing fall-through posture for resource-less unknown tools is untouched",
        )


if __name__ == "__main__":
    unittest.main()