"""A37-W2 session-isolation regression pins for adapters/opencode/plugin.js.

Characterization suite (packet h-69a57e40a79a): the per-session / per-root
isolation guarantees ALREADY EXIST in the plugin -- these pins lock them so a
future edit cannot silently widen injection across sessions, attics, or roots.

Pinned contracts (context hook unless noted):
  (a) cwd outside any attic      -> no additionalContext, silent (no notice).
  (b) untrusted attic            -> silent no-injection, zero bridge spawns.
  (c) trusted attic              -> additionalContext injected; compaction hook
                                    consults pre-compact the same way.
  (d) leave-attic transition     -> injection-stop notice + per-session maps
                                    cleared (re-entry resolves identity fresh:
                                    model null, no stale warning, single entry).
  (e) root switch between events -> stale-context warning + fresh injection.
  (f) two sessionIDs, two roots  -> identity isolated (per-session meta only,
                                    no cross-session model leak).
  (g) model change between events-> identity re-check (bridge payload carries
                                    the NEW model; absent model reuses cache).

Harness: modeled on tests/test_trust_migration.py e2e (node --input-type=module
imports the RENDERED .opencode/plugins/meta-pc-corp.js; real init_workspace
attics; trust registry via META_PC_CORP_TRUST_REGISTRY). The deployed bridge is
replaced with a logging stub INSIDE the temp fixture only -- product bridge.py
source and its write-gate are untouched. W2 pins plugin session behavior, not
bridge policy (the stub returns a fixed additionalContext marker).

Adversarial legs (mutation checks): each mutates the DEPLOYED fixture copy of
plugin.js (never the product source) to prove the pins are not vacuous --
dropping the leave-attic map clear must surface a cached-model leak; bypassing
the trust gate must surface injection on an untrusted attic.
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



# Stub bridge: logs every invocation (event/cwd/session/model/endpoint) to
# MPC_STUB_LOG and returns a fixed additionalContext marker for the two
# context-producing events. Written over the deployed .attic copy in the
# fixture tempdir only.
STUB_BRIDGE = r'''import json, os, sys

_args = sys.argv[1:]


def _arg(name):
    try:
        return _args[_args.index(name) + 1]
    except (ValueError, IndexError):
        return ""


_event = _arg("--event")
_cwd = _arg("--cwd")
try:
    _payload = json.loads(sys.stdin.read() or "{}")
except Exception:
    _payload = {}

_log = os.environ.get("MPC_STUB_LOG", "")
if _log:
    with open(_log, "a", encoding="utf-8") as _fh:
        _fh.write(json.dumps({
            "event": _event,
            "cwd": _cwd,
            "session_id": _payload.get("session_id"),
            "model": _payload.get("model"),
            "endpoint": _payload.get("endpoint"),
        }) + "\n")

_out = {}
if _event in ("session-context", "pre-compact"):
    _out["additionalContext"] = "STUB-CTX|" + _event + "|" + str(_payload.get("model"))
print(json.dumps(_out))
'''

# Mutation anchors against the deployed (rendered) plugin.js. The rendered copy
# differs from the product source only in the two __META_PC_CORP_*__ constants,
# so these code-line anchors match verbatim.
MUTATION_DROP_MAP_CLEAR = (
    "          sessionLastRoot.delete(sKey);\n"
    "          sessionIdentity.delete(sKey);\n",
    "          /* mutation: leave-attic clear removed */\n",
)
MUTATION_TRUST_BYPASS = (
    "function isTrustedAttic(atticRoot) {\n  try {",
    "function isTrustedAttic(atticRoot) {\n  return true; /* mutation */\n  try {",
)

STOP_NOTICE = "Left attic directory; attic context injection stopped"
SWITCH_WARNING = "Switched to a different attic workspace"


def ctx_event(cwd, session_id, call_id, model=None, hook="context"):
    ev = {"cwd": str(cwd), "sessionID": session_id, "callID": call_id, "hook": hook}
    if model is not None:
        ev["model"] = model
    return ev


def model_of(provider, model_id):
    return {"providerID": provider, "id": model_id}


@unittest.skipUnless(shutil.which("node"), "node runtime unavailable on host")
class TestSessionIsolationPins(unittest.TestCase):
    def setUp(self) -> None:
        from scripts._delivery import register_trusted_attic

        self._register = register_trusted_attic
        self._tmp = tempfile.TemporaryDirectory(prefix="mpc-sessiso-")
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "ATTIC_", "META_PC_CORP_"))
        }
        env.update(
            HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.home / ".config"),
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
        self._books: dict[str, Path] = {}
        self.stub_log = self.base / "stub_calls.log"
        outside = self.base / "outside" / "deep"
        outside.mkdir(parents=True)
        self.outside = outside

        self.addCleanup(self._tmp.cleanup)

    # -- fixture helpers ----------------------------------------------------
    def book(self, name: str, *, trusted: bool = True) -> Path:
        """Lazily init one attic (cached); overwrite its deployed bridge with the stub.

        init_workspace REGISTERS trust itself (A32 field fact); the untrusted
        fixture leg must unregister afterwards (test_trust_migration pattern).
        """
        if name in self._books:
            return self._books[name]
        from scripts._delivery import unregister_trusted_attic

        root = self.base / name
        res = self._init(
            root,
            harness="opencode",
            allowed_models=["local/attic-verify"],
            install_hooks=True,
            source_repo=PRODUCT,
        )
        self.assertEqual(res["status"], "OK", res)
        if trusted:
            self._register(root, harness="opencode")
        else:
            self.assertTrue(unregister_trusted_attic(root), "init must have registered trust")
        bridge = root / ".attic" / "adapters" / "opencode" / "bridge.py"
        self.assertTrue(bridge.is_file(), "init must deploy the local bridge copy")
        bridge.write_text(STUB_BRIDGE, encoding="utf-8")
        self._books[name] = root
        return root

    def _run_events(self, events, *, book: str = "book1", sessions=None):
        plugin_path = (
            self._books[book] / ".opencode" / "plugins" / "meta-pc-corp.js"
        )
        self.assertTrue(plugin_path.is_file(), "init must render the plugin copy")
        script = f"""
import MetaPcCorpPlugin from {json.dumps(plugin_path.as_uri())};
const bucket = {{}};
const sessions = {json.dumps(sessions or {})};
const mk = (prefix, extra) => Object.assign({{
  async hook(name, fn) {{ bucket[prefix + "." + name] = fn; return {{ dispose() {{}} }}; }},
}}, extra || {{}});
await MetaPcCorpPlugin.setup({{
  location: {{ directory: {json.dumps(str(self.base))} }},
  permission: mk("permission"),
  session: mk("session", {{
    get: async (req) => sessions[(req && req.sessionID) || ""] || null,
  }}),
  tool: mk("tool"),
}});
const events = {json.dumps(events)};
const results = [];
for (const e of events) {{
  const ev = {{ cwd: e.cwd, sessionID: e.sessionID, callID: e.callID, system: [], context: [] }};
  if (e.model !== undefined) ev.model = e.model;
  const hookName = e.hook === "compaction" ? "session.compaction" : "session.context";
  await bucket[hookName](ev);
  results.push({{ callID: e.callID, system: ev.system, context: ev.context }});
}}
console.log(JSON.stringify(results));
"""
        env = dict(
            self.env,
            META_PC_CORP_PYTHON=str(sys.executable),
            MPC_STUB_LOG=str(self.stub_log),
        )
        proc = subprocess.run(
            [shutil.which("node"), "--input-type=module", "-e", script],
            capture_output=True, text=True, cwd=str(self.base), env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return json.loads(proc.stdout.strip())

    def stub_calls(self):
        if not self.stub_log.exists():
            return []
        return [
            json.loads(line)
            for line in self.stub_log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def _mutate_deployed_plugin(self, book: str, anchor, replacement) -> None:
        plugin_path = book / ".opencode" / "plugins" / "meta-pc-corp.js"
        text = plugin_path.read_text(encoding="utf-8")
        self.assertEqual(text.count(anchor), 1, f"mutation anchor must match exactly once: {anchor!r}")
        plugin_path.write_text(text.replace(anchor, replacement), encoding="utf-8")

    # -- (a) cwd outside any attic: silent, zero injection -------------------
    def test_a_outside_attic_no_injection_silent(self) -> None:
        self.book("book1")  # the rendered plugin must exist to be imported
        results = self._run_events(
            [ctx_event(self.outside, "s-out", "a-1")], book="book1",
        )
        # book1 exists but the event cwd is outside any attic -> nothing injected.
        self.assertEqual(results[0]["system"], [], "outside-attic event must inject nothing")
        self.assertEqual(self.stub_calls(), [], "outside-attic event must not spawn the bridge")

    # -- (b) untrusted attic: silent no-injection, zero spawns ---------------
    def test_b_untrusted_attic_silent_no_injection(self) -> None:
        untrusted = self.book("book3", trusted=False)
        results = self._run_events(
            [ctx_event(untrusted, "s-untrusted", "b-1")], book="book3",
        )
        self.assertEqual(results[0]["system"], [], "untrusted attic must inject nothing")
        self.assertEqual(self.stub_calls(), [], "untrusted attic must not spawn the bridge")

    # -- (c) trusted attic: context injection + compaction consult -----------
    def test_c_trusted_attic_injects_context_and_compaction(self) -> None:
        book1 = self.book("book1")
        results = self._run_events([
            ctx_event(book1, "s-1", "c-1", model=model_of("local", "attic-verify")),
            ctx_event(book1, "s-1", "c-2", model=model_of("local", "attic-verify"),
                      hook="compaction"),
        ])
        self.assertIn(
            "STUB-CTX|session-context|local/attic-verify", results[0]["system"],
            "trusted attic must inject the bridge additionalContext",
        )
        self.assertIn(
            "STUB-CTX|pre-compact|local/attic-verify", results[1]["context"],
            "compaction hook must consult the bridge the same way",
        )
        calls = self.stub_calls()
        self.assertEqual([c["event"] for c in calls], ["session-context", "pre-compact"])
        self.assertTrue(all(c["model"] == "local/attic-verify" for c in calls))

    # -- (d) leave-attic: stop notice + maps cleared -------------------------
    def test_d_leave_attic_stop_notice_and_maps_cleared(self) -> None:
        book1 = self.book("book1")
        results = self._run_events([
            ctx_event(book1, "s-1", "d-1", model=model_of("local", "model-1")),
            ctx_event(self.outside, "s-1", "d-2"),
            ctx_event(book1, "s-1", "d-3"),  # no model: identity must be GONE
        ])
        self.assertIn("STUB-CTX|session-context|local/model-1", results[0]["system"])
        # exit event: stop notice, no injection
        self.assertTrue(
            any(STOP_NOTICE in str(entry) for entry in results[1]["system"]),
            "leave-attic event must carry the injection-stop notice",
        )
        self.assertFalse(
            any("STUB-CTX" in str(entry) for entry in results[1]["system"]),
            "leave-attic event must not inject attic context",
        )
        # re-entry: maps were cleared -> identity resolves fresh (model null),
        # no stale warning, exactly one entry.
        self.assertEqual(
            results[2]["system"], ["STUB-CTX|session-context|None"],
            "re-entry after exit must resolve identity fresh (no cached model leak)",
        )
        self.assertEqual(len(self.stub_calls()), 2, "exit event must not spawn the bridge")

    # -- (e) root switch: stale-context warning ------------------------------
    def test_e_root_switch_stale_context_warning(self) -> None:
        book1 = self.book("book1")
        book2 = self.book("book2")
        results = self._run_events([
            ctx_event(book1, "s-1", "e-1", model=model_of("local", "model-1")),
            ctx_event(book2, "s-1", "e-2", model=model_of("local", "model-2")),
        ])
        self.assertIn("STUB-CTX|session-context|local/model-1", results[0]["system"])
        self.assertFalse(
            any(SWITCH_WARNING in str(entry) for entry in results[0]["system"]),
            "first event in an attic must not warn",
        )
        switch_entries = [str(entry) for entry in results[1]["system"]]
        self.assertTrue(
            any(SWITCH_WARNING in entry for entry in switch_entries),
            "root switch must warn about stale context",
        )
        self.assertIn("STUB-CTX|session-context|local/model-2", switch_entries)
        self.assertLess(
            next(i for i, entry in enumerate(switch_entries) if SWITCH_WARNING in entry),
            next(i for i, entry in enumerate(switch_entries) if "STUB-CTX" in entry),
            "warning must precede the new injection",
        )

    # -- (f) two sessions, two roots: identity isolation ---------------------
    def test_f_two_sessions_do_not_share_state(self) -> None:
        book1 = self.book("book1")
        book2 = self.book("book2")
        sessions = {
            "s-A": {
                "model": model_of("local", "model-a"),
                "location": {"directory": str(book1)},
            },
            "s-B": {
                "model": model_of("local", "model-b"),
                "location": {"directory": str(book2)},
            },
        }
        results = self._run_events([
            ctx_event(book1, "s-A", "f-1"),  # no explicit model -> per-session meta
            ctx_event(book2, "s-B", "f-2"),
            ctx_event(book1, "s-A", "f-3", model=model_of("local", "model-a2")),
            ctx_event(book2, "s-B", "f-4"),  # cached identity of s-B only
        ], sessions=sessions)
        expected = [
            "STUB-CTX|session-context|local/model-a",
            "STUB-CTX|session-context|local/model-b",
            "STUB-CTX|session-context|local/model-a2",
            "STUB-CTX|session-context|local/model-b",
        ]
        for res, want in zip(results, expected):
            self.assertIn(want, res["system"], f"session injection mismatch: want {want}")
        calls = self.stub_calls()
        self.assertEqual([c["session_id"] for c in calls], ["s-A", "s-B", "s-A", "s-B"])
        self.assertEqual([c["model"] for c in calls], [
            "local/model-a", "local/model-b", "local/model-a2", "local/model-b",
        ], "no cross-session model leak")

    # -- (g) model change: identity re-check ---------------------------------
    def test_g_model_change_identity_recheck(self) -> None:
        book1 = self.book("book1")
        results = self._run_events([
            ctx_event(book1, "s-1", "g-1", model=model_of("local", "model-1")),
            ctx_event(book1, "s-1", "g-2", model=model_of("local", "model-2")),
            ctx_event(book1, "s-1", "g-3"),  # no model -> cached identity reused
        ])
        self.assertIn("STUB-CTX|session-context|local/model-1", results[0]["system"])
        self.assertIn("STUB-CTX|session-context|local/model-2", results[1]["system"])
        self.assertIn("STUB-CTX|session-context|local/model-2", results[2]["system"])
        calls = self.stub_calls()
        self.assertEqual([c["model"] for c in calls], [
            "local/model-1", "local/model-2", "local/model-2",
        ], "model switch must reach the bridge; absent model reuses the cache")

    # -- adversarial legs: the pins must not be vacuous ----------------------
    def test_mutation_map_clear_pin_bites(self) -> None:
        book1 = self.book("book1")
        self._mutate_deployed_plugin(book1, *MUTATION_DROP_MAP_CLEAR)
        results = self._run_events([
            ctx_event(book1, "s-1", "m-1", model=model_of("local", "model-1")),
            ctx_event(self.outside, "s-1", "m-2"),
            ctx_event(book1, "s-1", "m-3"),
        ])
        # Without the map clear the cached model LEAKS into re-entry -- exactly
        # what test_d asserts against; the mutant must violate that assertion.
        self.assertNotEqual(
            results[2]["system"], ["STUB-CTX|session-context|None"],
            "mutant must leak the cached model (pin (d) is not vacuous)",
        )
        self.assertIn("STUB-CTX|session-context|local/model-1", results[2]["system"])

    def test_mutation_trust_gate_pin_bites(self) -> None:
        untrusted = self.book("book3", trusted=False)
        self._mutate_deployed_plugin(untrusted, *MUTATION_TRUST_BYPASS)
        results = self._run_events(
            [ctx_event(untrusted, "s-untrusted", "m-4")], book="book3",
        )
        # With the trust gate bypassed the untrusted attic INJECTS -- exactly
        # what test_b asserts against; the mutant must violate that silence.
        self.assertTrue(
            any("STUB-CTX" in str(entry) for entry in results[0]["system"]),
            "mutant must inject on an untrusted attic (pin (b) is not vacuous)",
        )


if __name__ == "__main__":
    unittest.main()