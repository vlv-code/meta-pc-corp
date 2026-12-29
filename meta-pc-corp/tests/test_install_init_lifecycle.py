"""End-to-end acceptance suite T01-T18 for v1.4.2 install/init separation,
autonomous runtime, manifest integrity, OpenCode v2.5.1 adapter, transactional
init/update/restore, and release packaging (W0-W8).

All tests use isolated temp directories, isolated HOME/XDG/trust registries, and
strictly synthetic RFC2606-safe fixtures (zero network, zero real user profiles).
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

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


WRAPPER_ROOT = REPO_ROOT.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _tree_snapshot(root: Path) -> dict[str, bytes | str]:
    snap: dict[str, bytes | str] = {}
    if not root.exists():
        return snap
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        snap[rel] = p.read_bytes() if p.is_file() else "DIR"
    return snap


def _copy_package(src: Path, dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for rel in (
        "plugin.json",
        "INSTALL.md",
        "README.md",
        "README.ru.md",
        "AGENTS.md",
        "gemini-extension.json",
        "hooks.json",
        "LICENSE",
    ):
        if (src / rel).is_file():
            shutil.copyfile(src / rel, dst / rel)
    for folder in (
        ".claude-plugin",
        ".cursor-plugin",
        "scripts",
        "skills",
        "hooks",
        "adapters",
        "templates",
    ):
        if (src / folder).is_dir():
            shutil.copytree(
                src / folder,
                dst / folder,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "sync_dist_branch.py"),
            )
    return dst


def _isolated_env(home_dir: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "ATTIC_", "META_PC_CORP_"))}
    env.update(
        HOME=str(home_dir),
        XDG_CONFIG_HOME=str(home_dir / ".config"),
        XDG_DATA_HOME=str(home_dir / ".local" / "share"),
        XDG_CACHE_HOME=str(home_dir / ".cache"),
        META_PC_CORP_TRUST_REGISTRY=str(home_dir / ".config" / "meta-pc-corp" / "trusted-attics.json"),
        PYTHONDONTWRITEBYTECODE="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
    )
    return env


class TestInstallInitLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = _isolated_env(self.home)
        self.trust_reg = Path(self.env["META_PC_CORP_TRUST_REGISTRY"])
        self._env_patch = patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": self.env["XDG_CONFIG_HOME"],
                "META_PC_CORP_TRUST_REGISTRY": str(self.trust_reg),
            },
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    # -- T01: Install in empty A and ordinary C -> zero files in A, B, C ------
    def test_t01_plugin_install_leaves_workdirs_untouched(self) -> None:
        pkg = _copy_package(REPO_ROOT, self.base / "plugin store with spaces")
        dir_a = self.base / "A"
        dir_b = self.base / "B"
        dir_c = self.base / "C"
        for d in (dir_a, dir_b, dir_c):
            d.mkdir()
        (dir_c / "app.py").write_text("print('ordinary project')\n", encoding="utf-8")

        snap_a, snap_b, snap_c = _tree_snapshot(dir_a), _tree_snapshot(dir_b), _tree_snapshot(dir_c)

        for cwd in (dir_a, dir_c):
            p_chk = subprocess.run(
                [sys.executable, "-B", str(pkg / "scripts" / "check_package.py"), "--package", str(pkg), "--json"],
                cwd=str(cwd),
                env=self.env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_chk.returncode, 0, p_chk.stdout + p_chk.stderr)
            d_chk = json.loads(p_chk.stdout)
            self.assertEqual(d_chk["status"], "OK")
            self.assertEqual(d_chk["skills_count"], 12)
            self.assertTrue(d_chk["init_attic_available"])
            self.assertTrue(d_chk["checks"]["cli_invocation"]["path_has_spaces"])

            p_gl = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(pkg / "hooks" / "install.py"),
                    "install-global",
                    "--harness",
                    "opencode",
                    "--json",
                ],
                cwd=str(cwd),
                env=self.env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_gl.returncode, 0, p_gl.stdout + p_gl.stderr)
            self.assertEqual(json.loads(p_gl.stdout)["status"], "OK")

        # Byte-exact zero-mutation proof on A, B, C
        self.assertEqual(_tree_snapshot(dir_a), snap_a)
        self.assertEqual(_tree_snapshot(dir_b), snap_b)
        self.assertEqual(_tree_snapshot(dir_c), snap_c)
        self.assertTrue((self.home / ".config" / "opencode" / "plugins" / "meta-pc-corp.js").is_file())

    # -- T02: New process in B after install in A chooses B only --------------
    def test_t02_separate_session_in_b_initializes_only_b(self) -> None:
        pkg = _copy_package(REPO_ROOT, self.base / "pkg")
        dir_a = self.base / "A"
        dir_b = self.base / "B"
        dir_a.mkdir()
        dir_b.mkdir()

        # Stage 1 from A
        p1 = subprocess.run(
            [sys.executable, "-B", str(pkg / "scripts" / "check_package.py"), "--package", str(pkg), "--json"],
            cwd=str(dir_a),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p1.returncode, 0)

        # Stage 2 in fresh process in B
        p2 = subprocess.run(
            [
                sys.executable,
                "-B",
                str(pkg / "scripts" / "init_attic.py"),
                "--target",
                str(dir_b),
                "--harness",
                "opencode",
                "--install-hooks",
                "--json",
            ],
            cwd=str(dir_b),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        d2 = json.loads(p2.stdout)
        self.assertEqual(d2["status"], "OK")
        self.assertTrue(d2["hooks"]["verified"])
        self.assertEqual(_tree_snapshot(dir_a), {})
        self.assertTrue((dir_b / ".attic" / "manifest.json").is_file())
        self.assertTrue((dir_b / ".opencode" / "plugins" / "meta-pc-corp.js").is_file())

    # -- T03: Install + init in same session -> no stale "no-attic" cache -----
    def test_t03_install_and_init_same_session_dynamic_activation(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from scripts.init_attic import init_workspace

        dir_a = self.base / "same_chat_A"
        dir_a.mkdir()

        # Before init: silent no-op
        before_out, before_rc = evaluate_event("session-context", {"sessionId": "s1"}, cwd=dir_a)
        self.assertEqual(before_rc, 0)
        self.assertEqual(before_out, {})

        # Init in same session
        res = init_workspace(dir_a, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)
        self.assertEqual(res["status"], "OK", res)

        # Immediately active on the very next event (never cached absence)
        after_out, after_rc = evaluate_event(
            "session-context", {"sessionId": "s1", "model": "local/demo"}, cwd=dir_a
        )
        self.assertEqual(after_rc, 0)
        self.assertTrue(after_out.get("active"))
        self.assertIn(".attic/index.md", after_out.get("additionalContext", ""))

    # -- T04: CWD change, spaces, Cyrillic, nested subdirectory guard ---------
    def test_t04_cwd_spaces_cyrillic_and_nested_attic_refusal(self) -> None:
        from scripts.init_attic import init_workspace

        cyr = self.base / "Тестовый Чердак 1"
        cyr.mkdir()
        # Run CLI from pkg cwd while targeting Cyrillic path with spaces
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                str(REPO_ROOT / "scripts" / "init_attic.py"),
                "--target",
                str(cyr),
                "--harness",
                "codex",
                "--json",
            ],
            cwd=str(REPO_ROOT),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"], "OK")

        nested = cyr / "knowledge" / "nested_sub"
        nested.mkdir(parents=True)
        nested_res = init_workspace(nested, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(nested_res["status"], "REFUSED_NESTED_ATTIC")
        self.assertEqual(nested_res["rc"], 1)
        self.assertFalse((nested / ".attic").exists())

    # -- T05: Nonempty, foreign, incompatible schema -> zero writes -----------
    def test_t05_refusals_perform_zero_writes(self) -> None:
        from scripts.init_attic import init_workspace

        nonempty = self.base / "nonempty"
        nonempty.mkdir()
        (nonempty / "readme.txt").write_text("keep\n", encoding="utf-8")
        snap_ne = _tree_snapshot(nonempty)
        r_ne = init_workspace(nonempty, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(r_ne["status"], "REFUSED_NONEMPTY_TARGET")
        self.assertEqual(_tree_snapshot(nonempty), snap_ne)

        foreign = self.base / "foreign_mp"
        (foreign / ".agents").mkdir(parents=True)
        (foreign / "AGENTS.md").write_text("# Meta-Project\n", encoding="utf-8")
        snap_f = _tree_snapshot(foreign)
        r_f = init_workspace(foreign, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(r_f["status"], "REFUSED_FOREIGN_WORKSPACE")
        self.assertEqual(_tree_snapshot(foreign), snap_f)

        incompat = self.base / "incompat"
        (incompat / ".attic").mkdir(parents=True)
        (incompat / ".attic" / "attic.json").write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
        snap_i = _tree_snapshot(incompat)
        r_i = init_workspace(incompat, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(r_i["status"], "REFUSED_INCOMPATIBLE_SCHEMA")
        self.assertEqual(_tree_snapshot(incompat), snap_i)

    # -- T06: Incompatible/unknown model, absent endpoint, no wildcard --------
    def test_t06_model_and_endpoint_policy_honesty(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        w = self.base / "model_attic"
        # Wildcard model refused fail-closed
        bad = init_workspace(w, harness="opencode", allowed_models=["*"], source_repo=REPO_ROOT)
        self.assertEqual(bad["status"], "ERROR")
        self.assertFalse(w.exists())

        ok = init_workspace(
            w,
            harness="opencode",
            allowed_models=["corp-llm/qwen-32b"],
            allowed_endpoints=["https://llm.example.invalid:8443"],
            source_repo=REPO_ROOT,
        )
        self.assertEqual(ok["status"], "OK", ok)

        # Inspect without --model: honestly not_checked (never substitutes probe model)
        insp_none = inspect_workspace(w, harness="opencode")
        self.assertEqual(insp_none["diagnostics"]["model_access"]["status"], "not_checked")
        self.assertIsNone(insp_none["diagnostics"]["model_access"]["model_evaluated"])
        self.assertFalse(insp_none["diagnostics"]["model_access"]["endpoint_checked"])

        # Inspect with allowed vs disallowed model
        insp_ok = inspect_workspace(w, harness="opencode", model="corp-llm/qwen-32b")
        self.assertEqual(insp_ok["diagnostics"]["model_access"]["status"], "verified")
        self.assertFalse(insp_ok["diagnostics"]["model_access"]["endpoint_checked"])

        insp_bad = inspect_workspace(w, harness="opencode", model="cloud/unapproved")
        self.assertEqual(insp_bad["diagnostics"]["model_access"]["status"], "failed")

        # Unknown model denied by bridge; absent endpoint reported honestly
        out_unk, _ = evaluate_event(
            "pre-tool-use",
            {"tool_name": "Write", "tool_input": {"file_path": "inbox/a.md"}},
            cwd=w,
        )
        self.assertEqual(out_unk["decision"], "deny")
        self.assertFalse(out_unk["endpoint_checked"])

        out_allow, _ = evaluate_event(
            "pre-tool-use",
            {
                "model": "corp-llm/qwen-32b",
                "tool_name": "Write",
                "tool_input": {"file_path": "inbox/a.md"},
            },
            cwd=w,
        )
        self.assertEqual(out_allow["decision"], "allow")
        self.assertFalse(out_allow["endpoint_checked"])

    # -- T07: Hooks before init refused; hooks after init pass ----------------
    def test_t07_hooks_before_init_refused_and_after_init_pass(self) -> None:
        from hooks.install import install_harness
        from scripts.init_attic import init_workspace

        w_bad = self.base / "hooks_first"
        w_bad.mkdir()
        install_harness(w_bad, "codex", red_policy="ask")
        res_bad = init_workspace(w_bad, harness="codex", source_repo=REPO_ROOT)
        self.assertEqual(res_bad["status"], "REFUSED_NONEMPTY_TARGET")

        w_ok = self.base / "init_first"
        res_ok = init_workspace(w_ok, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)
        self.assertEqual(res_ok["status"], "OK", res_ok)
        self.assertTrue(res_ok["hooks"]["verified"])

    # -- T08: Unavailable Python / malformed / timeout in JS adapter ----------
    def test_t08_python_unavailable_and_required_mode_fail_closed(self) -> None:
        from scripts.init_attic import init_workspace

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node runtime unavailable on host")

        w_req = self.base / "req_attic"
        w_ord = self.base / "ordinary_c"
        w_ord.mkdir()
        res = init_workspace(
            w_req,
            harness="opencode",
            hooks_mode="required",
            install_hooks=True,
            source_repo=REPO_ROOT,
        )
        self.assertEqual(res["status"], "OK", res)

        plugin_js = (w_req / ".opencode" / "plugins" / "meta-pc-corp.js").as_uri()
        harness_script = f"""
import MetaPcCorpPlugin from {json.dumps(plugin_js)};
if (MetaPcCorpPlugin.id !== "meta-pc-corp" || MetaPcCorpPlugin.apiVersion !== 2 || typeof MetaPcCorpPlugin.setup !== "function") {{
  throw new Error("Expected OpenCode V2 plugin definition");
}}
const hooks = {{}};
const makeDomain = (prefix) => ({{
  async hook(name, fn) {{ hooks[prefix + "." + name] = fn; return {{ dispose() {{}} }}; }}
}});
await MetaPcCorpPlugin.setup({{
  location: {{ directory: {json.dumps(str(w_req))} }},
  permission: makeDomain("permission"),
  session: makeDomain("session"),
  tool: makeDomain("tool"),
}});
// 1. Ordinary folder C: must succeed even with broken python binary (zero Python spawns)
await hooks["tool.execute.before"]({{ cwd: {json.dumps(str(w_ord))}, tool: "write", sessionID: "s1", input: {{ filePath: "x.txt" }} }});
const ordPerm = {{ cwd: {json.dumps(str(w_ord))}, action: "write", resources: ["x.txt"], sessionID: "s1", effect: "allow" }};
await hooks["permission.evaluate"](ordPerm);
// 2. Trusted attic with hooks_mode=required and missing python -> MUST fail closed
let blocked = false;
let msg = "";
try {{
  await hooks["tool.execute.before"]({{ cwd: {json.dumps(str(w_req))}, tool: "write", sessionID: "s1", model: "local/m", input: {{ filePath: "policies/access.md" }} }});
}} catch (e) {{
  blocked = true;
  msg = String(e.message || e);
}}
const reqPerm = {{ cwd: {json.dumps(str(w_req))}, action: "write", resources: ["policies/access.md"], sessionID: "s1", model: "local/m", effect: "allow" }};
await hooks["permission.evaluate"](reqPerm);
console.log(JSON.stringify({{ blocked, msg, ordPermEffect: ordPerm.effect, reqPermEffect: reqPerm.effect }}));
"""
        env_bad_py = dict(self.env)
        env_bad_py["META_PC_CORP_PYTHON"] = str(self.base / "nonexistent-python-binary")
        proc = subprocess.run(
            [node_bin, "--input-type=module", "-e", harness_script],
            env=env_bad_py,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout.strip())
        self.assertTrue(data["blocked"], data)
        self.assertIn("python_unavailable", data["msg"])
        self.assertEqual(data["ordPermEffect"], "allow")
        self.assertEqual(data["reqPermEffect"], "deny")

    # -- T09: A, B, C, Meta-Project isolation + trust gate + policy reload ----
    def test_t09_multi_session_isolation_trust_gate_and_subdir_cwd(self) -> None:
        from adapters.opencode.bridge import evaluate_event, merge_decisions
        from scripts.init_attic import init_workspace
        from scripts.record_exp import record_entry

        a = self.base / "attic_A"
        b = self.base / "attic_B"
        c = self.base / "ordinary_C"
        mp = self.base / "meta_proj"
        untrusted = self.base / "untrusted_fake"
        c.mkdir()
        (mp / ".agents").mkdir(parents=True)
        (mp / "AGENTS.md").write_text("# Meta-Project\n", encoding="utf-8")

        self.assertEqual(init_workspace(a, harness="opencode", allowed_models=["corp/model-a"], source_repo=REPO_ROOT)["status"], "OK")
        self.assertEqual(init_workspace(b, harness="opencode", allowed_models=["corp/model-b"], source_repo=REPO_ROOT)["status"], "OK")
        # Untrusted attic (register_trust=False)
        self.assertEqual(init_workspace(untrusted, harness="opencode", register_trust=False, source_repo=REPO_ROOT)["status"], "OK")

        record_entry(a, kind="solution", category="net", target="gw", summary="sharedtoken alpha", outcome="fix A", confirm=True)
        record_entry(b, kind="solution", category="net", target="gw", summary="sharedtoken beta", outcome="fix B", confirm=True)

        # Model-A allowed in A, denied in B (no inherited access)
        out_a, _ = evaluate_event(
            "pre-tool-use",
            {"sessionId": "s-mix", "model": "corp/model-a", "tool_name": "Write", "tool_input": {"file_path": "inbox/x.md"}},
            cwd=a,
        )
        self.assertEqual(out_a["decision"], "allow")
        out_b, _ = evaluate_event(
            "pre-tool-use",
            {"sessionId": "s-mix", "model": "corp/model-a", "tool_name": "Write", "tool_input": {"file_path": "inbox/x.md"}},
            cwd=b,
        )
        self.assertEqual(out_b["decision"], "deny")

        # Ordinary C & Meta-Project -> silent no-op
        self.assertEqual(evaluate_event("session-context", {"sessionId": "s-mix"}, cwd=c)[0], {})
        self.assertEqual(evaluate_event("session-context", {"sessionId": "s-mix"}, cwd=mp)[0], {})

        # Untrusted folder -> never active
        out_un, _ = evaluate_event("pre-tool-use", {"sessionId": "s-mix", "tool_name": "Write", "tool_input": {"file_path": "policies/access.md"}}, cwd=untrusted)
        self.assertEqual(out_un.get("status"), "UNTRUSTED_ATTIC")
        self.assertFalse(out_un.get("active"))

        # Relative path from subdirectory resolves against actual cwd (W4 #6)
        sub_inbox = a / "inbox" / "sub"
        sub_inbox.mkdir(parents=True)
        out_rel_ok, _ = evaluate_event(
            "pre-tool-use",
            {"model": "corp/model-a", "tool_name": "Write", "tool_input": {"filePath": "note.md"}},
            cwd=sub_inbox,
        )
        self.assertEqual(out_rel_ok["decision"], "allow")
        out_rel_red, _ = evaluate_event(
            "pre-tool-use",
            {"model": "corp/model-a", "tool_name": "Edit", "tool_input": {"filePath": "../../policies/access.md"}},
            cwd=sub_inbox,
        )
        self.assertEqual(out_rel_red["decision"], "deny")

        # Stricter-decision merge never weakens deny to ask/allow
        self.assertEqual(merge_decisions("deny", "allow"), "deny")
        self.assertEqual(merge_decisions("deny", "ask"), "deny")
        self.assertEqual(merge_decisions("allow", "deny"), "deny")

    # -- T10: Record synthetic solution -> fresh process recall by text & ID --
    def test_t10_record_and_recall_in_new_process(self) -> None:
        w = self.base / "recall_book"
        subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "init_attic.py"), "--target", str(w), "--harness", "codex", "--json"],
            env=self.env,
            check=True,
            capture_output=True,
        )
        p_rec = subprocess.run(
            [
                sys.executable,
                "-B",
                str(w / ".attic" / "scripts" / "record_exp.py"),
                "--root",
                str(w),
                "--kind",
                "solution",
                "--category",
                "ops",
                "--target",
                "proxy-node",
                "--summary",
                "synthetic xylophone timeout fix",
                "--outcome",
                "raise keepalive interval",
                "--confirm-write",
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_rec.returncode, 0, p_rec.stdout + p_rec.stderr)
        rec = json.loads(p_rec.stdout)
        issued_id = rec["id"]

        for q in ("xylophone", issued_id):
            p_q = subprocess.run(
                [sys.executable, "-B", str(w / ".attic" / "scripts" / "recall.py"), "--root", str(w), "--query", q, "--json"],
                env=self.env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_q.returncode, 0, p_q.stdout + p_q.stderr)
            sols = json.loads(p_q.stdout)["sections"]["PREVIOUS SOLUTIONS"]
            self.assertTrue(sols and sols[0]["id"] == issued_id, (q, sols))

    # -- T11: Re-init no silent update, parallel init, interrupted rollback ---
    def test_t11_reinit_no_silent_update_parallel_and_interrupted_rollback(self) -> None:
        from scripts.init_attic import init_workspace

        pkg1 = _copy_package(REPO_ROOT, self.base / "pkg1")
        pkg2 = _copy_package(REPO_ROOT, self.base / "pkg2")
        with (pkg2 / "scripts" / "recall.py").open("a", encoding="utf-8") as f:
            f.write("\n# v1.4.2-build2 marker\n")

        w = self.base / "reinit_book"
        r1 = init_workspace(w, harness="codex", source_repo=pkg1)
        self.assertEqual(r1["status"], "OK", r1)
        recall_v1 = (w / ".attic" / "scripts" / "recall.py").read_bytes()
        man_v1 = (w / ".attic" / "manifest.json").read_bytes()

        # Re-init with second harness from DIFFERENT build -> NO silent update!
        r2 = init_workspace(w, harness="opencode", source_repo=pkg2)
        self.assertEqual(r2["status"], "OK", r2)
        self.assertTrue(r2["update_available"])
        self.assertEqual((w / ".attic" / "scripts" / "recall.py").read_bytes(), recall_v1)
        self.assertEqual((w / ".attic" / "manifest.json").read_bytes(), man_v1)
        aj = json.loads((w / ".attic" / "attic.json").read_text(encoding="utf-8"))
        self.assertEqual(aj["harnesses"], ["codex", "opencode"])

        # Interrupted fresh init at 3 stages -> rolled back, never false OK
        for stage in ("after_policies", "during_hooks", "before_verify"):
            w_fail = self.base / f"fail_{stage}"
            w_fail.mkdir()
            rf = init_workspace(
                w_fail,
                harness="codex",
                install_hooks=(stage == "during_hooks"),
                source_repo=pkg1,
                _fail_stage=stage,
            )
            self.assertEqual(rf["status"], "INIT_ROLLED_BACK", (stage, rf))
            self.assertEqual(rf["rc"], 1)
            self.assertFalse((w_fail / ".attic" / "attic.json").exists())

        # Concurrent parallel init on same target -> serialized cleanly
        w_par = self.base / "parallel_init"
        w_par.mkdir()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(init_workspace, w_par, harness="codex", source_repo=pkg1)
            f2 = pool.submit(init_workspace, w_par, harness="opencode", source_repo=pkg1)
            res_a, res_b = f1.result(timeout=20), f2.result(timeout=20)
        self.assertEqual(res_a["status"], "OK", res_a)
        self.assertEqual(res_b["status"], "OK", res_b)
        aj_par = json.loads((w_par / ".attic" / "attic.json").read_text(encoding="utf-8"))
        self.assertEqual(aj_par["harnesses"], ["codex", "opencode"])

    # -- T12: Delete temporary source checkout -> attic stays operational -----
    def test_t12_autonomy_after_deleting_temporary_checkout(self) -> None:
        temp_checkout = _copy_package(REPO_ROOT, self.base / "temp_checkout")
        w = self.base / "autonomous_attic"
        p_init = subprocess.run(
            [
                sys.executable,
                "-B",
                str(temp_checkout / "scripts" / "init_attic.py"),
                "--target",
                str(w),
                "--harness",
                "codex",
                "--install-hooks",
                "--json",
            ],
            cwd=str(self.base),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_init.returncode, 0, p_init.stdout + p_init.stderr)

        # Delete the temporary checkout completely!
        shutil.rmtree(temp_checkout)
        self.assertFalse(temp_checkout.exists())

        # Every daily operation runs cleanly from inside the autonomous attic from another cwd
        p_insp = subprocess.run(
            [sys.executable, "-B", str(w / ".attic" / "scripts" / "inspect_attic.py"), "--target", str(w), "--harness", "codex", "--json"],
            cwd=str(self.base),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_insp.returncode, 0, p_insp.stdout + p_insp.stderr)
        self.assertEqual(json.loads(p_insp.stdout)["state"], "HEALTHY_ACTIVE")

        p_ver = subprocess.run(
            [sys.executable, "-B", str(w / ".attic" / "hooks" / "install.py"), "verify", "--harness", "codex", "--target", str(w), "--json"],
            cwd=str(self.base),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_ver.returncode, 0, p_ver.stdout + p_ver.stderr)
        self.assertEqual(json.loads(p_ver.stdout)["status"], "PASS")

    # -- T13: Damage module, skill, hook, adapter, client binding -> exact diag
    def test_t13_damage_detection_without_source_and_honest_repair(self) -> None:
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace
        from scripts.repair_attic import repair_workspace

        w = self.base / "diag_attic"
        self.assertEqual(init_workspace(w, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)["status"], "OK")

        # Clean inspect against DEV repo (which contains sync_dist_branch.py) must stay HEALTHY_ACTIVE
        clean_dev = inspect_workspace(w, harness="opencode", source_repo=REPO_ROOT)
        self.assertEqual(clean_dev["state"], "HEALTHY_ACTIVE", clean_dev["issues"])

        # Add a local modification to an existing script — repair must preserve it
        local_mod = w / ".attic" / "scripts" / "recall.py"
        local_mod.write_text(local_mod.read_text(encoding="utf-8") + "\n# operator custom edit\n", encoding="utf-8")
        custom_bytes = local_mod.read_bytes()

        # 1. Remove a module, 2. a skill, 3. a hook, 4. an adapter
        removed_paths = [
            ".attic/scripts/triage_incident.py",
            ".attic/skills/scan-attic/SKILL.md",
            ".attic/hooks/dispatch.py",
            ".attic/adapters/opencode/bridge.py",
        ]
        for rel in removed_paths:
            (w / rel).unlink()

        # Inspect WITHOUT --source-repo detects all 4 via .attic/manifest.json!
        diag = inspect_workspace(w, harness="opencode")
        self.assertEqual(diag["state"], "PARTIAL_CORRUPTED")
        mi = diag["manifest_integrity"]
        self.assertTrue(mi["present"])
        self.assertFalse(mi["valid"])
        for rel in removed_paths:
            self.assertIn(rel, mi["missing"])
        self.assertIn(".attic/scripts/recall.py", mi["modified"])

        # Repair restores missing files, preserves local modification, never injects sync_dist_branch.py
        rep = repair_workspace(w, source_repo=REPO_ROOT, confirm=True)
        self.assertEqual(rep["status"], "OK", rep)
        for rel in removed_paths:
            self.assertTrue((w / rel).is_file(), rel)
        self.assertEqual(local_mod.read_bytes(), custom_bytes)
        self.assertIn(".attic/scripts/recall.py", rep["locally_modified"])
        self.assertFalse((w / ".attic" / "scripts" / "sync_dist_branch.py").exists())

    # -- T14: Stale check, failure at build_index -> rollback, migrate-restore
    def test_t14_update_rollback_at_build_index_and_migrate_restore_cwd(self) -> None:
        from scripts import update_attic
        from scripts.init_attic import init_workspace

        pkg1 = _copy_package(REPO_ROOT, self.base / "u_pkg1")
        pkg2 = _copy_package(REPO_ROOT, self.base / "u_pkg2")
        with (pkg2 / "scripts" / "check_access.py").open("a", encoding="utf-8") as f:
            f.write("\n# build2 update\n")

        w = self.base / "u_attic"
        self.assertEqual(init_workspace(w, harness="codex", source_repo=pkg1)["status"], "OK")
        before_access = (w / ".attic" / "scripts" / "check_access.py").read_bytes()
        before_manifest = (w / ".attic" / "manifest.json").read_bytes()
        before_index = (w / ".attic" / "index.md").read_bytes()

        # Fail right at build_index -> must roll back BOTH check_access.py AND manifest.json AND index.md!
        with patch.object(update_attic, "build_index", side_effect=OSError("disk full during build_index")):
            rb = update_attic.apply_update(w, pkg2, confirm=True)
        self.assertEqual(rb["status"], "ROLLED_BACK", rb)
        self.assertEqual((w / ".attic" / "scripts" / "check_access.py").read_bytes(), before_access)
        self.assertEqual((w / ".attic" / "manifest.json").read_bytes(), before_manifest)
        self.assertEqual((w / ".attic" / "index.md").read_bytes(), before_index)

        # migrate-restore with relative manifest_path from another CWD
        plan_f = self.base / "mig_plan.json"
        p_mp = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "update_attic.py"), "migrate-plan", "--target", str(w), "--source", str(REPO_ROOT), "--out", str(plan_f), "--json"],
            cwd=str(self.base),
            env=self.env,
            capture_output=True,
            text=True,
        )
        d_mp = json.loads(p_mp.stdout)
        if d_mp["status"] == "PLANNED":
            p_ma = subprocess.run(
                [sys.executable, "-B", str(REPO_ROOT / "scripts" / "update_attic.py"), "migrate-apply", "--target", str(w), "--source", str(REPO_ROOT), "--plan", str(plan_f), "--confirm-write", "--json"],
                cwd=str(self.base),
                env=self.env,
                capture_output=True,
                text=True,
            )
            d_ma = json.loads(p_ma.stdout)
            self.assertEqual(d_ma["status"], "MIGRATED", d_ma)
            p_mr = subprocess.run(
                [sys.executable, "-B", str(REPO_ROOT / "scripts" / "update_attic.py"), "migrate-restore", "--target", str(w), "--manifest", d_ma["manifest_path"], "--confirm-write", "--json"],
                cwd=str(self.base),
                env=self.env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_mr.returncode, 0, p_mr.stdout + p_mr.stderr)
            self.assertEqual(json.loads(p_mr.stdout)["status"], "RESTORED")

    # -- T15: Update plugin then one attic A -> sibling B untouched -----------
    def test_t15_two_tier_update_isolates_sibling_attic_and_restores(self) -> None:
        from scripts import update_attic
        from scripts.init_attic import init_workspace

        pkg = _copy_package(REPO_ROOT, self.base / "shared_pkg")
        a = self.base / "attic_one"
        b = self.base / "attic_two"
        self.assertEqual(init_workspace(a, harness="codex", source_repo=pkg)["status"], "OK")
        self.assertEqual(init_workspace(b, harness="codex", source_repo=pkg)["status"], "OK")
        (a / "knowledge" / "note.md").write_text("# Keep user note\n", encoding="utf-8")
        snap_b_before = _tree_snapshot(b)
        snap_a_script_before = (a / ".attic" / "scripts" / "check_access.py").read_bytes()

        # Update plugin package (same version string, different build_id!)
        with (pkg / "scripts" / "check_access.py").open("a", encoding="utf-8") as f:
            f.write("\n# plugin upgrade same-version new-build\n")
        self.assertEqual(_tree_snapshot(b), snap_b_before)

        chk = update_attic.check_update(a, pkg)
        self.assertEqual(chk["status"], "UPDATE_AVAILABLE")
        self.assertNotEqual(chk["installed_build_id"], chk["source_build_id"])

        app = update_attic.apply_update(a, pkg, confirm=True, check_report=chk)
        self.assertEqual(app["status"], "UPDATED", app)
        self.assertEqual(update_attic.check_update(a, pkg)["status"], "UP_TO_DATE")
        self.assertEqual(_tree_snapshot(b), snap_b_before)
        self.assertEqual((a / "knowledge" / "note.md").read_text(encoding="utf-8"), "# Keep user note\n")

        # Restore from another CWD using relative journal_path
        p_res = subprocess.run(
            [
                sys.executable,
                "-B",
                str(REPO_ROOT / "scripts" / "update_attic.py"),
                "restore",
                "--target",
                str(a),
                "--journal",
                str(app["journal_path"]),
                "--confirm-write",
                "--json",
            ],
            cwd=str(self.base),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_res.returncode, 0, p_res.stdout + p_res.stderr)
        self.assertEqual((a / ".attic" / "scripts" / "check_access.py").read_bytes(), snap_a_script_before)

    # -- T16: Synthetic sensitive markers never leak into diagnostics ---------
    def test_t16_sensitive_markers_redacted_in_diagnostics(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from scripts.init_attic import init_workspace

        w = self.base / "redact_attic"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        secret_marker = "SYNTH_SECRET_MARKER_998877"
        proto_url = "://".join(["https", f"u:{secret_marker}@example.invalid/repo.git"])
        out, _ = evaluate_event(
            "pre-tool-use",
            {
                "sessionId": f"sess-{secret_marker}",
                "model": "local/demo",
                "tool_name": "Bash",
                "tool_input": {"command": f"git push {proto_url} main"},
            },
            cwd=w,
        )
        self.assertEqual(out["decision"], "deny")
        serialized = json.dumps(out, ensure_ascii=False)
        self.assertNotIn(secret_marker, serialized)

    # -- T17: Clean release zip, flat dist, wrapper check, git-metadata audit -
    def test_t17_release_zip_package_verification_and_git_metadata_audit(self) -> None:
        from scripts.check_git_metadata import audit_git_metadata
        from scripts.check_package import verify_package
        from scripts.sync_dist_branch import build_archive, build_release_zip, validate_dist_set

        # Package verifier must pass on product root and FAIL on wrapper root (cannot run Meta-Project hooks)
        self.assertEqual(verify_package(REPO_ROOT)["status"], "OK")
        if (WRAPPER_ROOT / ".agents").is_dir():
            self.assertEqual(verify_package(WRAPPER_ROOT)["status"], "FAIL")

        # Build release zip from current working files via temp git repo simulation
        sim_repo = self.base / "sim_dev_repo"
        sim_prod = sim_repo / "meta-pc-corp"
        _copy_package(REPO_ROOT, sim_prod)
        hooks = self.base / "eh"
        hooks.mkdir()
        git_env = dict(self.env)

        noreply_email = "@".join(["dev", "users.noreply.github.com"])

        def git(*args: str, email: str = noreply_email) -> None:
            # core.autocrlf=input: the isolated env (GIT_CONFIG_NOSYSTEM +
            # GIT_CONFIG_GLOBAL=devnull) leaves autocrlf unset, so CRLF
            # worktree bytes would commit as CRLF blobs and trip
            # build_archive's X1 CR guard; the repo stores LF, so the
            # fixture must normalize on commit too.
            subprocess.run(
                ["git", "-c", f"core.hooksPath={hooks}", "-c", "user.name=Dev", "-c", f"user.email={email}", "-c", "core.autocrlf=input", *args],
                cwd=str(sim_repo),
                env=git_env,
                check=True,
                capture_output=True,
            )

        git("init", "--initial-branch=dev")
        git("add", ".")
        git("commit", "-qm", "release fixture")

        _full, dist = build_archive("HEAD", repo_root=sim_repo)
        self.assertEqual(validate_dist_set(dist), [])
        out_zip = self.base / "meta-pc-corp-1.4.2.zip"
        zinfo = build_release_zip(dist, out_zip)
        self.assertTrue(out_zip.is_file())
        self.assertTrue(Path(zinfo["sha256_path"]).is_file())

        extracted = self.base / "extracted_release"
        with zipfile.ZipFile(out_zip) as zf:
            zf.extractall(extracted)
        top = extracted / zinfo["top_dir"]
        self.assertEqual(verify_package(top)["status"], "OK")

        # Git metadata auditor: clean on noreply, flags internal domain WITHOUT echoing raw address
        clean_meta = audit_git_metadata(sim_repo, check_config=False)
        self.assertEqual(clean_meta["status"], "CLEAN")
        internal_domain = "corp-demo." + "lo" + "cal"
        internal_email = "@".join(["user", internal_domain])
        (sim_prod / "README.md").write_text((sim_prod / "README.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
        git("add", "meta-pc-corp/README.md")
        git("commit", "-qm", "internal email commit", email=internal_email)
        dirty_meta = audit_git_metadata(sim_repo, check_config=False)
        self.assertEqual(dirty_meta["status"], "FINDINGS")
        self.assertNotIn(internal_email, json.dumps(dirty_meta))

    # -- T18: Disable/uninstall integration preserves foreign plugins & data --
    def test_t18_uninstall_preserves_foreign_settings_and_attic_data(self) -> None:
        from hooks.install import (
            install_global_adapter,
            install_harness,
            uninstall_global_adapter,
            uninstall_harness,
        )
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_legacy_setup

        oc_cfg_dir = self.home / ".config" / "opencode"
        (oc_cfg_dir / "plugins").mkdir(parents=True)
        foreign_js = oc_cfg_dir / "plugins" / "custom-user-plugin.js"
        foreign_js.write_text("// user custom plugin\nexport default async () => ({});\n", encoding="utf-8")
        proto_js = oc_cfg_dir / "plugins" / "legacy-proto.js"
        proto_js.write_text("// old prototype\nconst cmd = 'dispatch.py --harness claude-code';\n", encoding="utf-8")
        oc_json = oc_cfg_dir / "opencode.json"
        oc_json.write_text(json.dumps({"instructions": ["/tmp/old-corp-attic/AGENTS.md"]}), encoding="utf-8")

        w = self.base / "uninstall_attic"
        self.assertEqual(init_workspace(w, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)["status"], "OK")
        user_note = w / "knowledge" / "keep.md"
        user_note.write_text("# Important knowledge\n", encoding="utf-8")

        # Legacy setup detector flags global instructions + prototype without deleting them
        leg = inspect_legacy_setup(w, client_config_dir=oc_cfg_dir)
        self.assertTrue(leg["legacy_detected"])
        kinds = {f["kind"] for f in leg["findings"]}
        self.assertIn("global_instruction_attic_ref", kinds)
        self.assertIn("external_js_impersonating_claude_code", kinds)
        self.assertTrue(proto_js.is_file())

        # Global install + uninstall preserves foreign plugin & opencode.json
        install_global_adapter("opencode", config_dir=oc_cfg_dir)
        self.assertTrue((oc_cfg_dir / "plugins" / "meta-pc-corp.js").is_file())
        ug = uninstall_global_adapter("opencode", config_dir=oc_cfg_dir)
        self.assertEqual(ug["action"], "deleted")
        self.assertFalse((oc_cfg_dir / "plugins" / "meta-pc-corp.js").exists())
        self.assertTrue(foreign_js.is_file())
        self.assertTrue(oc_json.is_file())

        # Per-attic uninstall removes only our plugin, keeping accumulated knowledge intact
        ul = uninstall_harness(w, "opencode")
        self.assertEqual(ul["action"], "deleted")
        self.assertFalse((w / ".opencode" / "plugins" / "meta-pc-corp.js").exists())
        self.assertEqual(user_note.read_text(encoding="utf-8"), "# Important knowledge\n")
        # Also verify foreign .opencode/plugins/meta-pc-corp.js without marker is preserved
        foreign_same_name = w / ".opencode" / "plugins" / "meta-pc-corp.js"
        foreign_same_name.parent.mkdir(parents=True, exist_ok=True)
        foreign_same_name.write_text("// user-authored file\n", encoding="utf-8")
        self.assertEqual(uninstall_harness(w, "opencode")["action"], "preserved_foreign")
        self.assertTrue(foreign_same_name.is_file())
        # Re-install works cleanly afterwards
        install_harness(w, "opencode")
        self.assertIn("_owner: meta-pc-corp", foreign_same_name.read_text(encoding="utf-8"))


class TestFieldExperimentRegressions(unittest.TestCase):
    """W0 regression suite for the live OpenCode field-experiment findings (P0 & P1)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.trust_reg = self.home / ".config" / "meta-pc-corp" / "trusted-attics.json"
        self._env_backup = {
            k: os.environ.get(k)
            for k in ("HOME", "XDG_CONFIG_HOME", "META_PC_CORP_TRUST_REGISTRY", "ATTIC_ALLOW_WRITE")
        }
        os.environ["HOME"] = str(self.home)
        os.environ["XDG_CONFIG_HOME"] = str(self.home / ".config")
        os.environ["META_PC_CORP_TRUST_REGISTRY"] = str(self.trust_reg)
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self) -> None:
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_p0_preflight_model_incompatibility_prevents_self_lockout(self) -> None:
        from scripts.check_access import evaluate_session_access, parse_access_policy
        from scripts.init_attic import init_workspace

        target = self.base / "workie_preflight"
        target.mkdir()
        snap_before = _tree_snapshot(target)

        # Incompatible active model MUST refuse BEFORE creating any files or activating guard
        refused = init_workspace(
            target,
            harness="opencode",
            access_profile="corp-strict",
            current_model="gw/qwen-demo",
            install_hooks=True,
            source_repo=REPO_ROOT,
        )
        self.assertEqual(refused["status"], "REFUSED_MODEL_INCOMPATIBLE")
        self.assertEqual(refused["rc"], 1)
        self.assertEqual(_tree_snapshot(target), snap_before)
        self.assertIn("--allow-model", refused["session_compatibility"]["suggested_flags"])

        # Dry-run also surfaces incompatibility honestly without touching target
        dry = init_workspace(
            target,
            harness="opencode",
            access_profile="corp-strict",
            current_model="gw/qwen-demo",
            dry_run=True,
            source_repo=REPO_ROOT,
        )
        self.assertEqual(dry["status"], "DRY_RUN")
        self.assertFalse(dry["session_compatibility"]["compatible"])
        self.assertEqual(_tree_snapshot(target), snap_before)

        # Operator agrees to allow active model -> single transactional init succeeds and activates guard
        ok = init_workspace(
            target,
            harness="opencode",
            access_profile="corp-strict",
            current_model="gw/qwen-demo",
            allowed_models=["gw/qwen-demo"],
            install_hooks=True,
            source_repo=REPO_ROOT,
        )
        self.assertEqual(ok["status"], "OK", ok)
        self.assertTrue(ok["guard_activated"])
        pol = parse_access_policy(target / "policies" / "access.md")
        self.assertIsNone(pol.parse_error)
        self.assertEqual(
            evaluate_session_access(pol, harness="opencode", model="gw/qwen-demo")["decision"],
            "allow",
        )

    def test_p0_deferred_guard_activation_during_first_init(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from scripts.init_attic import init_workspace

        w = self.base / "deferred_attic"
        self.assertEqual(
            init_workspace(w, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)["status"],
            "OK",
        )
        state_file = w / ".attic" / "runtime" / "init-state.json"
        state_file.write_text(
            json.dumps({"state_before": "NONE", "stage": "hooks", "operation_id": "test123"}),
            encoding="utf-8",
        )

        # While first-time init is in progress, bridge stays deferred (no self-lockout)
        out, rc = evaluate_event(
            "pre-tool-use",
            {"model": "gw/unlisted-model", "tool_name": "Write", "tool_input": {"file_path": "inbox/a.md"}},
            cwd=w,
            trusted_local=True,
        )
        self.assertEqual(rc, 0)
        self.assertFalse(out["active"])
        self.assertEqual(out["status"], "INIT_IN_PROGRESS")
        self.assertEqual(out["decision"], "allow")

        # Live Node check on V2 plugin.js: deferred during init-state, active once init-state removed
        if shutil.which("node"):
            plugin_js = w / ".opencode" / "plugins" / "meta-pc-corp.js"
            script = (
                "import { pathToFileURL } from 'node:url';"
                f"const mod = await import(pathToFileURL({json.dumps(plugin_js.as_posix())}).href);"
                "const hooks = {};"
                "const mk = (p) => ({ async hook(n, fn) { hooks[p+'.'+n] = fn; return { dispose(){} }; } });"
                f"await mod.default.setup({{ location: {{ directory: {json.dumps(w.as_posix())} }}, permission: mk('permission'), session: mk('session'), tool: mk('tool') }});"
                "let blockedDuringInit = false;"
                "try { await hooks['tool.execute.before']({ cwd: "
                + json.dumps(w.as_posix())
                + ", model: 'gw/unlisted-model', tool: 'Bash', input: { command: 'ls' } }); }"
                "catch { blockedDuringInit = true; }"
                "console.log(JSON.stringify({ blockedDuringInit }));"
            )
            proc = subprocess.run(["node", "--input-type=module", "-e", script], env=self.env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(json.loads(proc.stdout)["blockedDuringInit"])

        # After init completes (init-state removed), guard activates immediately
        state_file.unlink()
        out2, _ = evaluate_event(
            "pre-tool-use",
            {"model": "gw/unlisted-model", "tool_name": "Bash", "tool_input": {"command": "ls"}},
            cwd=w,
            trusted_local=True,
        )
        self.assertTrue(out2["active"])
        self.assertEqual(out2["decision"], "deny")

    def test_p0_operator_dialog_tools_stay_available_on_refusal_and_required_failure(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from scripts.init_attic import init_workspace

        w = self.base / "dialog_attic"
        self.assertEqual(
            init_workspace(
                w, harness="opencode", install_hooks=True, hooks_mode="required", source_repo=REPO_ROOT
            )["status"],
            "OK",
        )

        # 1. Python bridge: unlisted model denies Bash/Write/MCP/Task, but ALLOWS operator dialog tools
        for dialog_tool in ("question", "ask_user", "ask_question"):
            res, rc = evaluate_event(
                "pre-tool-use",
                {"model": "gw/unlisted-model", "tool_name": dialog_tool, "tool_input": {"question": "Allow model?"}},
                cwd=w,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(res["decision"], "allow", dialog_tool)
            self.assertEqual(res["category"], "operator_dialog")

        for blocked_tool in ("Bash", "Write", "mcp_files_edit", "Task"):
            res, _ = evaluate_event(
                "pre-tool-use",
                {"model": "gw/unlisted-model", "tool_name": blocked_tool, "tool_input": {}},
                cwd=w,
            )
            self.assertEqual(res["decision"], "deny", blocked_tool)
            self.assertIn("do NOT search for alternative tools", res["reason"])

        # 2. Core dispatch.py: operator dialog tool allowed even when model is denied
        proc_q = subprocess.run(
            [
                sys.executable,
                "-B",
                str(w / ".attic" / "hooks" / "dispatch.py"),
                "--harness",
                "claude-code",
                "--event",
                "pre-tool-use",
                "--cwd",
                str(w),
            ],
            input=json.dumps({"model": "gw/unlisted-model", "tool_name": "question", "tool_input": {}}),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_q.returncode, 0, proc_q.stderr)
        self.assertEqual(
            json.loads(proc_q.stdout)["hookSpecificOutput"]["permissionDecision"],
            "allow",
        )

        # 3. Live Node V2 plugin.js: question stays allowed on model refusal AND when Python is missing in required mode
        if shutil.which("node"):
            plugin_js = w / ".opencode" / "plugins" / "meta-pc-corp.js"
            node_script = (
                "import { pathToFileURL } from 'node:url';"
                f"const mod = await import(pathToFileURL({json.dumps(plugin_js.as_posix())}).href);"
                "const hooks = {};"
                "const mk = (p) => ({ async hook(n, fn) { hooks[p+'.'+n] = fn; return { dispose(){} }; } });"
                f"await mod.default.setup({{ location: {{ directory: {json.dumps(w.as_posix())} }}, permission: mk('permission'), session: mk('session'), tool: mk('tool') }});"
                "let qOk = true, bashBlocked = false, reqQOk = true, reqBashBlocked = false;"
                "try { await hooks['tool.execute.before']({ cwd: "
                + json.dumps(w.as_posix())
                + ", model: 'gw/unlisted-model', tool: 'question', input: { prompt: 'hi' } }); } catch { qOk = false; }"
                "try { await hooks['tool.execute.before']({ cwd: "
                + json.dumps(w.as_posix())
                + ", model: 'gw/unlisted-model', tool: 'Bash', input: { command: 'ls' } }); } catch { bashBlocked = true; }"
                "process.env.META_PC_CORP_PYTHON = '/nonexistent/python-missing';"
                "try { await hooks['tool.execute.before']({ cwd: "
                + json.dumps(w.as_posix())
                + ", model: 'local/demo', tool: 'question', input: { prompt: 'hi' } }); } catch { reqQOk = false; }"
                "try { await hooks['tool.execute.before']({ cwd: "
                + json.dumps(w.as_posix())
                + ", model: 'local/demo', tool: 'Bash', input: { command: 'ls' } }); } catch { reqBashBlocked = true; }"
                "console.log(JSON.stringify({ qOk, bashBlocked, reqQOk, reqBashBlocked }));"
            )
            pnode = subprocess.run(
                ["node", "--input-type=module", "-e", node_script],
                env=self.env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(pnode.returncode, 0, pnode.stderr)
            verdict = json.loads(pnode.stdout)
            self.assertTrue(verdict["qOk"])
            self.assertTrue(verdict["bashBlocked"])
            self.assertTrue(verdict["reqQOk"])
            self.assertTrue(verdict["reqBashBlocked"])

    def test_p0_no_bypass_north_stars_and_global_write_env_warning(self) -> None:
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        for rel in ("AGENTS.md", "templates/AGENTS.md", "INSTALL.md", "skills/init-attic/SKILL.md"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("ATTIC_ALLOW_WRITE=1", txt, rel)
            self.assertIn("manage_policy.py", txt, rel)
            self.assertTrue(
                ("Запрещается искать альтернативные каналы" in txt) or ("alternative tools" in txt),
                f"no-bypass rule missing in {rel}",
            )

        w = self.base / "env_warn_attic"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        os.environ["ATTIC_ALLOW_WRITE"] = "1"
        rep = inspect_workspace(w, harness="opencode")
        env_diag = rep["diagnostics"]["write_policy_env"]
        self.assertTrue(env_diag["global_env_override_active"])
        self.assertIn("global", str(env_diag["warning"]).lower())

    def test_p1_adapter_detection_recognizes_opencode_and_mismatches(self) -> None:
        from hooks.install import install_global_adapter
        from scripts.check_access import evaluate_session_access, parse_access_policy
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace

        oc_cfg = self.home / ".config" / "opencode"
        install_global_adapter("opencode", config_dir=oc_cfg)
        legacy = oc_cfg / "plugins" / "legacy-wrapper.js"
        legacy.write_text("// legacy\nconst x = 'dispatch.py --harness claude-code';\n", encoding="utf-8")

        w = self.base / "detect_attic"
        self.assertEqual(
            init_workspace(
                w,
                harness="opencode",
                allowed_models=["gw/qwen-demo"],
                install_hooks=True,
                client_config_dir=oc_cfg,
                source_repo=REPO_ROOT,
            )["status"],
            "OK",
        )

        # CLI detect command reports opencode as supported & active, plus surfaces legacy mismatch
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(REPO_ROOT / "hooks" / "install.py"),
                "detect",
                "--target",
                str(w),
                "--config-dir",
                str(oc_cfg),
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        det = json.loads(proc.stdout)
        self.assertTrue(det["opencode_supported"])
        self.assertTrue(det["active_opencode"])
        self.assertIn("opencode", det["supported_harnesses"])
        self.assertIn("opencode", det["detected_harnesses"])
        self.assertTrue(any("claude-code" in m for m in det["identity_mismatches"]))

        # inspect_workspace surfaces installed_adapters too
        ins = inspect_workspace(w, harness="opencode", model="gw/qwen-demo", client_config_dir=oc_cfg)
        self.assertTrue(ins["diagnostics"]["installed_adapters"]["active_opencode"])
        self.assertEqual(ins["diagnostics"]["model_access"]["status"], "verified")

        # Identity parity: opencode and claude-code both allow the agreed model
        pol = parse_access_policy(w / "policies" / "access.md")
        self.assertEqual(evaluate_session_access(pol, harness="opencode", model="gw/qwen-demo")["decision"], "allow")
        self.assertEqual(evaluate_session_access(pol, harness="claude-code", model="gw/qwen-demo")["decision"], "allow")

    def test_p1_single_harness_init_avoids_extra_harness_configs(self) -> None:
        from scripts.init_attic import init_workspace

        w = self.base / "clean_opencode_only"
        res = init_workspace(w, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)
        self.assertEqual(res["status"], "OK", res)
        self.assertTrue((w / ".opencode" / "plugins" / "meta-pc-corp.js").is_file())
        for unwanted in (".claude", ".codex", ".cursor", ".gemini", ".github", ".attic/hooks.json"):
            self.assertFalse((w / unwanted).exists(), f"unexpected extra harness artifact: {unwanted}")

    def test_p1_manage_policy_plan_apply_rollback_and_broken_sed_detection(self) -> None:
        from scripts.check_access import evaluate_session_access, parse_access_policy
        from scripts.init_attic import init_workspace

        w = self.base / "policy_mgr_attic"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        mgr = w / ".attic" / "scripts" / "manage_policy.py"
        self.assertTrue(mgr.is_file())
        original_bytes = (w / "policies" / "access.md").read_bytes()

        def run_mgr(*args: str) -> tuple[int, dict]:
            p = subprocess.run(
                [sys.executable, "-B", str(mgr), *args, "--json"],
                cwd=str(w),
                env=self.env,
                capture_output=True,
                text=True,
            )
            return p.returncode, json.loads(p.stdout)

        # 1. Wildcard '*' refused fail-closed
        rc_w, res_w = run_mgr("plan", "--root", ".", "--add-model", "*")
        self.assertEqual(rc_w, 1)
        self.assertEqual(res_w["status"], "REFUSED_WILDCARD")

        # 2. Plan adding model + verify session preview
        plan_file = self.base / "policy-plan.json"
        rc_p, res_p = run_mgr(
            "plan",
            "--root",
            ".",
            "--add-model",
            "gw/qwen-demo",
            "--verify-harness",
            "opencode",
            "--verify-model",
            "gw/qwen-demo",
            "--out",
            str(plan_file),
        )
        self.assertEqual(rc_p, 0, res_p)
        self.assertEqual(res_p["status"], "PLANNED")
        self.assertEqual(res_p["verification"]["decision"], "allow")
        self.assertIn("+allowed_models:", res_p["diff"])
        plan_hash = res_p["plan_hash"]

        # 3. Apply refused without --confirm-write (Write Policy) and refused on wrong hash
        rc_nw, res_nw = run_mgr("apply", "--root", ".", "--plan", str(plan_file), "--confirm-hash", plan_hash)
        self.assertEqual(rc_nw, 1)
        self.assertEqual(res_nw["status"], "REFUSED_WRITE_POLICY")

        rc_bh, res_bh = run_mgr(
            "apply", "--root", ".", "--plan", str(plan_file), "--confirm-hash", "badhash", "--confirm-write"
        )
        self.assertEqual(rc_bh, 1)
        self.assertEqual(res_bh["status"], "REFUSED_HASH_MISMATCH")

        # 4. Authorized apply succeeds, updates policies/access.md, creates backup
        rc_a, res_a = run_mgr(
            "apply", "--root", ".", "--plan", str(plan_file), "--confirm-hash", plan_hash, "--confirm-write"
        )
        self.assertEqual(rc_a, 0, res_a)
        self.assertEqual(res_a["status"], "APPLIED")
        backup_rel = res_a["backup_path"]
        pol = parse_access_policy(w / "policies" / "access.md")
        self.assertEqual(evaluate_session_access(pol, harness="opencode", model="gw/qwen-demo")["decision"], "allow")

        # 5. Rollback restores original policies/access.md byte-for-byte
        rc_r, res_r = run_mgr("rollback", "--root", ".", "--backup", backup_rel, "--confirm-write")
        self.assertEqual(rc_r, 0, res_r)
        self.assertEqual(res_r["status"], "RESTORED")
        self.assertEqual((w / "policies" / "access.md").read_bytes(), original_bytes)

        # 6. Broken sed edit leaving a stray ']' is caught immediately by show and plan
        broken = (w / "policies" / "access.md").read_text(encoding="utf-8").replace(
            "llama.cpp/*]", "llama.cpp/*, gw/qwen-demo]]"
        )
        (w / "policies" / "access.md").write_text(broken, encoding="utf-8")
        rc_s, res_s = run_mgr("show", "--root", ".")
        self.assertEqual(rc_s, 1)
        self.assertEqual(res_s["status"], "INVALID_POLICY")
        self.assertFalse(res_s["valid"])
        rc_bp, res_bp = run_mgr("plan", "--root", ".", "--add-model", "gw/other")
        self.assertEqual(rc_bp, 1)
        self.assertEqual(res_bp["status"], "REFUSED_INVALID_POLICY")


class TestPersonalizationAvatarAndGuards(unittest.TestCase):
    """A29 personalization: protected compact stems, compact --dry-run,
    avatar/privacy boundaries, access-gated session-context/pre-compact,
    and dev-only calibration docs (NOTES.ru.md §2–§6)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.trust_reg = self.home / ".config" / "meta-pc-corp" / "trusted-attics.json"
        self._env_backup = {
            k: os.environ.get(k)
            for k in ("HOME", "XDG_CONFIG_HOME", "META_PC_CORP_TRUST_REGISTRY", "ATTIC_ALLOW_WRITE")
        }
        os.environ["HOME"] = str(self.home)
        os.environ["XDG_CONFIG_HOME"] = str(self.home / ".config")
        os.environ["META_PC_CORP_TRUST_REGISTRY"] = str(self.trust_reg)
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self) -> None:
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _run_pref(self, ws: Path, *args: str, extra_env: dict[str, str] | None = None) -> tuple[int, dict]:
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        p = subprocess.run(
            [sys.executable, "-B", str(ws / ".attic" / "scripts" / "pref_ledger.py"), *args, "--json"],
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
        )
        return p.returncode, json.loads(p.stdout)

    def _write_pref(self, ws: Path, stem: str, verified: str, body_lines: int) -> None:
        lines = ["---", "kind: personalization", f"last_verified: {verified}", "---"]
        lines.extend(f"- Synthetic preference line {i} for {stem}" for i in range(body_lines))
        (ws / "personalization" / f"{stem}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_avatar_page_lifecycle_and_flag_only_write_gate(self) -> None:
        from scripts.init_attic import init_workspace

        w = self.base / "avatar_ws"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        sample = REPO_ROOT / "docs" / "personalization" / "avatar.example.md"
        self.assertTrue(sample.is_file())

        # Env ATTIC_ALLOW_WRITE=1 alone MUST NOT unlock personalization writes (flag-only)
        rc_ref, res_ref = self._run_pref(
            w, "set", "--root", ".", "--page", "avatar", "--content-file", str(sample),
            extra_env={"ATTIC_ALLOW_WRITE": "1"},
        )
        self.assertEqual(rc_ref, 1)
        self.assertEqual(res_ref["status"], "REFUSED_WRITE_POLICY")

        # Dedicated --personalization flag writes avatar.md cleanly
        rc_ok, res_ok = self._run_pref(
            w, "set", "--root", ".", "--page", "avatar", "--content-file", str(sample), "--personalization",
        )
        self.assertEqual(rc_ok, 0, res_ok)
        self.assertEqual(res_ok["status"], "OK")
        self.assertLessEqual(res_ok["lines"], 30)

        rc_ls, res_ls = self._run_pref(w, "list", "--root", ".")
        self.assertEqual(rc_ls, 0)
        self.assertTrue(res_ls["has_avatar"])
        self.assertIn("avatar", res_ls["protected_pages"])
        self.assertTrue(res_ls["within_budget"])

    def test_compact_dry_run_and_protects_avatar_identity_synonyms(self) -> None:
        from scripts.init_attic import init_workspace

        w = self.base / "compact_prot_ws"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        # Protected pages carry the OLDEST dates yet must survive automatic compaction
        self._write_pref(w, "avatar", "2025-01-01", 24)
        self._write_pref(w, "identity", "2025-01-02", 20)
        self._write_pref(w, "synonyms", "2025-01-03", 20)
        # Non-protected pages overflow the 360-line section cap
        self._write_pref(w, "notes_a", "2026-10-01", 112)
        self._write_pref(w, "notes_b", "2026-11-01", 112)
        self._write_pref(w, "notes_c", "2026-12-01", 112)

        snap_before = _tree_snapshot(w / "personalization")
        # compact --dry-run is read-only and requires NO --personalization flag
        rc_dry, res_dry = self._run_pref(w, "compact", "--root", ".", "--dry-run")
        self.assertEqual(rc_dry, 0, res_dry)
        self.assertEqual(res_dry["status"], "DRY_RUN")
        self.assertEqual(_tree_snapshot(w / "personalization"), snap_before)
        self.assertEqual(res_dry["protected_pages"], ["avatar", "identity", "synonyms"])
        for prot in ("avatar", "identity", "synonyms"):
            self.assertNotIn(prot, res_dry["planned_archive_pages"])

        # Real compact archives only non-protected pages and keeps avatar/identity/synonyms live
        rc_c, res_c = self._run_pref(w, "compact", "--root", ".", "--personalization")
        self.assertEqual(rc_c, 0, res_c)
        self.assertEqual(res_c["status"], "OK")
        self.assertLessEqual(res_c["section_total_after"], 360)
        for prot in ("avatar", "identity", "synonyms"):
            self.assertTrue((w / "personalization" / f"{prot}.md").is_file())
            self.assertNotIn(prot, res_c["archived_pages"])

    def test_compact_refuses_budget_unresolved_rather_than_archiving_protected(self) -> None:
        from scripts.init_attic import init_workspace

        w = self.base / "compact_manual_trim_ws"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        # Protected pages alone exceed 360 lines (3 x 120 + preferences)
        self._write_pref(w, "avatar", "2025-01-01", 116)
        self._write_pref(w, "identity", "2025-01-02", 116)
        self._write_pref(w, "synonyms", "2025-01-03", 116)
        self._write_pref(w, "preferences", "2026-10-01", 30)
        # Push avatar over to ensure even after archiving preferences, protected pages > 360
        (w / "personalization" / "avatar.md").write_text(
            (w / "personalization" / "avatar.md").read_text(encoding="utf-8") + "- extra\n" * 15,
            encoding="utf-8",
        )

        snap_before = _tree_snapshot(w / "personalization")
        rc_ref, res_ref = self._run_pref(w, "compact", "--root", ".", "--personalization")
        self.assertEqual(rc_ref, 1, res_ref)
        self.assertEqual(res_ref["status"], "BUDGET_UNRESOLVED")
        self.assertEqual(res_ref["protected_pages"], ["avatar", "identity", "synonyms"])
        self.assertEqual(_tree_snapshot(w / "personalization"), snap_before)

        # Explicit --include-protected allows operator-approved archival
        rc_inc, res_inc = self._run_pref(
            w, "compact", "--root", ".", "--personalization", "--include-protected"
        )
        self.assertEqual(rc_inc, 0, res_inc)
        self.assertEqual(res_inc["status"], "OK")
        self.assertLessEqual(res_inc["section_total_after"], 360)

    def test_personalization_privacy_boundaries_recall_export_and_gitignore(self) -> None:
        from scripts.export_sanitized import export_artifact, export_context_pack
        from scripts.init_attic import init_workspace
        from scripts.recall import recall_workspace

        w = self.base / "pers_privacy_ws"
        self.assertEqual(init_workspace(w, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        marker = "AVATAR_STYLE_MARKER_8842"
        avatar_text = f"---\nkind: personalization\nlast_verified: 2026-12-25\n---\n# Avatar\nStyle marker {marker}\n"
        rc_s, _ = self._run_pref(
            w, "set", "--root", ".", "--page", "avatar", "--text", avatar_text, "--personalization"
        )
        self.assertEqual(rc_s, 0)

        # 1. personalization/ is gitignored (never pushed to git/Hive)
        self.assertIn("personalization/", (w / ".gitignore").read_text(encoding="utf-8"))

        # 2. recall_workspace never surfaces avatar.md content in any result section
        rec = recall_workspace(w, marker)
        self.assertNotIn(marker, json.dumps(rec["sections"], ensure_ascii=False))
        self.assertTrue(all(not rows for rows in rec["sections"].values()))

        # 3. export_context_pack excludes personalization/avatar.md (empty on avatar-only query,
        #    and exports only knowledge/ when another shared keyword exists)
        pack_out = self.base / "pack.md"
        res_pack = export_context_pack(w, query=marker, out_path=pack_out)
        self.assertEqual(res_pack["status"], "EMPTY", res_pack)
        self.assertEqual(res_pack["sources"], [])
        (w / "knowledge" / "infrastructure" / "demo-note.md").write_text(
            "---\nkind: fact\nlast_verified: 2026-12-25\n---\n# Demo\nShared keyword avatar-scope.\n",
            encoding="utf-8",
        )
        pack_out2 = self.base / "pack2.md"
        res_pack2 = export_context_pack(w, query="avatar-scope", out_path=pack_out2)
        self.assertEqual(res_pack2["status"], "EXPORTED", res_pack2)
        self.assertFalse(any("personalization/" in s for s in res_pack2.get("sources", [])))
        self.assertNotIn(marker, pack_out2.read_text(encoding="utf-8"))

        # 4. Explicit single-artifact export still passes through portable-export verification
        art_out = self.base / "avatar_export.md"
        res_art = export_artifact(w, "personalization/avatar.md", out_path=art_out)
        self.assertEqual(res_art["status"], "EXPORTED", res_art)

    def test_avatar_access_gated_isolation_and_precompact_reminder(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from scripts.init_attic import init_workspace

        a = self.base / "attic_a"
        b = self.base / "attic_b"
        c = self.base / "plain_c"
        c.mkdir()
        self.assertEqual(init_workspace(a, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        self.assertEqual(init_workspace(b, harness="opencode", source_repo=REPO_ROOT)["status"], "OK")
        sample = REPO_ROOT / "docs" / "personalization" / "avatar.example.md"
        rc_s, _ = self._run_pref(
            a, "set", "--root", ".", "--page", "avatar", "--content-file", str(sample), "--personalization"
        )
        self.assertEqual(rc_s, 0)

        # Allowed model in A: session-context & pre-compact surface avatar reminder without leaking body
        sc_ok, _ = evaluate_event("session-context", {"model": "local/demo"}, cwd=a)
        self.assertTrue(sc_ok["avatar_present"])
        self.assertIn("personalization/avatar.md", sc_ok["additionalContext"])
        self.assertNotIn("техническая напарница", sc_ok["additionalContext"])

        pc_ok, _ = evaluate_event("pre-compact", {"model": "local/demo"}, cwd=a)
        self.assertTrue(pc_ok["avatar_present"])
        self.assertIn("personalization/avatar.md", pc_ok["additionalContext"])

        # Denied model in A: access checked BEFORE surfacing personalization context
        sc_deny, _ = evaluate_event("session-context", {"model": "external/denied-model"}, cwd=a)
        self.assertFalse(sc_deny["avatar_present"])
        self.assertNotIn("personalization/avatar.md", sc_deny["additionalContext"])

        # Sibling attic B (no avatar) and plain dir C stay completely isolated
        sc_b, _ = evaluate_event("session-context", {"model": "local/demo"}, cwd=b)
        self.assertFalse(sc_b["avatar_present"])
        self.assertNotIn("personalization/avatar.md", sc_b["additionalContext"])
        sc_c, _ = evaluate_event("session-context", {"model": "local/demo"}, cwd=c)
        self.assertEqual(sc_c, {})

        # Pre-tool-use access verdict is invariant to avatar presence
        pre_a, _ = evaluate_event(
            "pre-tool-use",
            {"model": "external/denied-model", "tool_name": "Bash", "tool_input": {"command": "ls"}},
            cwd=a,
        )
        pre_b, _ = evaluate_event(
            "pre-tool-use",
            {"model": "external/denied-model", "tool_name": "Bash", "tool_input": {"command": "ls"}},
            cwd=b,
        )
        self.assertEqual(pre_a["decision"], "deny")
        self.assertEqual(pre_b["decision"], "deny")

    def test_five_signal_policy_matrix_and_dev_personalization_docs(self) -> None:
        from scripts.sync_dist_branch import build_archive

        for rel in ("templates/AGENTS.md", "INSTALL.md"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("Switching tools, models, roles, sessions", txt, rel)
        for doc in ("NOTES.ru.md", "avatar.example.md", "calibration.ru.md"):
            self.assertTrue((REPO_ROOT / "docs" / "personalization" / doc).is_file(), doc)
        # Ensure docs/personalization/ stays excluded from published dist archive
        _full, dist = build_archive("HEAD", repo_root=WRAPPER_ROOT)
        self.assertFalse(any(k.startswith("docs/") for k in dist))


class TestV142ReviewFixes(unittest.TestCase):
    """Comprehensive regression suite for all 6 independent v1.4.2 review findings (P0, 4xP1, P2)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.trust_reg = self.home / ".config" / "meta-pc-corp" / "trusted-attics.json"
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "HOME",
                "XDG_CONFIG_HOME",
                "XDG_DATA_HOME",
                "XDG_CACHE_HOME",
                "XDG_STATE_HOME",
                "META_PC_CORP_TRUST_REGISTRY",
                "ATTIC_ALLOW_WRITE",
            )
        }
        os.environ["HOME"] = str(self.home)
        os.environ["XDG_CONFIG_HOME"] = str(self.home / ".config")
        os.environ["XDG_DATA_HOME"] = str(self.home / ".local" / "share")
        os.environ["XDG_CACHE_HOME"] = str(self.home / ".cache")
        os.environ["XDG_STATE_HOME"] = str(self.home / ".local" / "state")
        os.environ["META_PC_CORP_TRUST_REGISTRY"] = str(self.trust_reg)
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self) -> None:
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    # -- P0: OpenCode V2 contract, permissions, co-install dedup, outside-attic zero spawns --
    def test_p0_v2_plugin_contract_permissions_dedup_and_outside_attic_noop(self) -> None:
        from scripts.init_attic import init_workspace

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node runtime unavailable on host")

        book = self.base / "v2_book"
        ordinary = self.base / "ordinary_folder"
        ordinary.mkdir()
        res = init_workspace(
            book,
            harness="opencode",
            allowed_models=["vllm-local/probe"],
            current_model="vllm-local/probe",
            install_hooks=True,
            hooks_mode="required",
            source_repo=REPO_ROOT,
        )
        self.assertEqual(res["status"], "OK", res)
        access_before = (book / "policies" / "access.md").read_bytes()

        # Counting mechanism to prove co-install dedup == 1 call AND outside-attic
        # == 0 calls. Portable form: a sitecustomize.py on the CHILD env's
        # PYTHONPATH appends one line per python startup (the bridge = one
        # process per call). Shell wrappers are NOT viable on win32 under
        # spawnSync without shell: #!/bin/sh -> EFTYPE, .cmd -> EINVAL
        # (Node 24 probe, 2026-12-25); the product spawn shape stays shell-free.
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

        plugin_uri = (book / ".opencode" / "plugins" / "meta-pc-corp.js").as_uri()
        node_script = f"""
import MetaPcCorpPlugin from {json.dumps(plugin_uri)};

if (MetaPcCorpPlugin.id !== "meta-pc-corp" || MetaPcCorpPlugin.apiVersion !== 2) {{
  throw new Error("invalid V2 definition");
}}

// Register TWO instances (simulating co-installed global + local plugins in one process)
const hooksA = {{}}, hooksB = {{}};
const mk = (bucket) => (prefix) => ({{
  async hook(name, fn) {{
    bucket[prefix + "." + name] = fn;
    return {{ dispose() {{}} }};
  }}
}});
const disposeA = await MetaPcCorpPlugin.setup({{
  location: {{ directory: {json.dumps(str(book))} }},
  permission: mk(hooksA)("permission"),
  session: mk(hooksA)("session"),
  tool: mk(hooksA)("tool"),
}});
const disposeB = await MetaPcCorpPlugin.setup({{
  location: {{ directory: {json.dumps(str(book))} }},
  permission: mk(hooksB)("permission"),
  session: mk(hooksB)("session"),
  tool: mk(hooksB)("tool"),
}});

const registered = Object.keys(hooksA).sort();

// 1. Outside-attic call must trigger ZERO python spawns
const ordEv = {{ cwd: {json.dumps(str(ordinary))}, sessionID: "s-ord", action: "write", resources: ["x.txt"], effect: "allow" }};
await hooksA["permission.evaluate"](ordEv);
await hooksA["tool.execute.before"]({{ cwd: {json.dumps(str(ordinary))}, sessionID: "s-ord", tool: "write", input: {{ filePath: "x.txt" }} }});
const fs = await import("node:fs");
const callsAfterOrd = fs.existsSync({json.dumps(str(counter_file))})
  ? fs.readFileSync({json.dumps(str(counter_file))}, "utf8").trim().split("\\n").filter(Boolean).length
  : 0;

// 2. Co-install dedup: invoking BOTH instances on same callID triggers bridge strictly ONCE
const readEv = {{
  cwd: {json.dumps(str(book))},
  sessionID: "s-1",
  callID: "call-read-1",
  model: {{ providerID: "vllm-local", id: "probe" }},
  action: "read",
  resources: ["policies/access.md"],
  effect: "allow",
}};
await hooksA["permission.evaluate"](readEv);
await hooksB["permission.evaluate"]({{ ...readEv }});
const callsAfterRead = fs.readFileSync({json.dumps(str(counter_file))}, "utf8").trim().split("\\n").filter(Boolean).length;

// 3. Disallowed edit/patch on Red Zone denies via permission.evaluate AND tool.execute.before
const editPerm = {{
  cwd: {json.dumps(str(book))},
  sessionID: "s-1",
  callID: "call-edit-1",
  model: {{ providerID: "vllm-local", id: "probe" }},
  action: "edit",
  resources: ["policies/access.md"],
  effect: "allow",
}};
await hooksA["permission.evaluate"](editPerm);

let patchBlocked = false;
try {{
  await hooksA["tool.execute.before"]({{
    cwd: {json.dumps(str(book))},
    sessionID: "s-1",
    callID: "call-patch-1",
    model: {{ providerID: "vllm-local", id: "probe" }},
    tool: "patch",
    input: {{ patchText: "*** Begin Patch\\n*** Update File: policies/access.md\\n*** End Patch\\n" }},
  }});
}} catch {{
  patchBlocked = true;
}}

// 4. Operator dialog question stays allowed even under an unlisted model
const qPerm = {{
  cwd: {json.dumps(str(book))},
  sessionID: "s-2",
  callID: "call-q-1",
  model: {{ providerID: "cloud", id: "unlisted" }},
  action: "question",
  resources: [],
  effect: "allow",
}};
await hooksA["permission.evaluate"](qPerm);

// 5. Client deny is never weakened to allow
const clientDenyPerm = {{
  cwd: {json.dumps(str(book))},
  sessionID: "s-1",
  callID: "call-cdeny-1",
  model: {{ providerID: "vllm-local", id: "probe" }},
  action: "read",
  resources: ["README.md"],
  effect: "deny",
}};
await hooksA["permission.evaluate"](clientDenyPerm);

await disposeA();
await disposeB();

console.log(JSON.stringify({{
  registered,
  callsAfterOrd,
  callsAfterRead,
  readEffect: readEv.effect,
  editEffect: editPerm.effect,
  patchBlocked,
  qEffect: qPerm.effect,
  clientDenyEffect: clientDenyPerm.effect,
}}));
"""
        env_count = dict(
            self.env,
            META_PC_CORP_PYTHON=str(sys.executable),
            PYTHONPATH=str(sc_dir)
            + (os.pathsep + self.env["PYTHONPATH"] if self.env.get("PYTHONPATH") else ""),
            MPC_CALL_LOG=str(counter_file),
        )
        proc = subprocess.run([node_bin, "--input-type=module", "-e", node_script], env=env_count, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout.strip())
        self.assertEqual(
            data["registered"],
            ["permission.evaluate", "session.compaction", "session.context", "tool.execute.after", "tool.execute.before"],
        )
        self.assertEqual(data["callsAfterOrd"], 0, "ordinary folder must spawn zero Python processes")
        self.assertEqual(data["callsAfterRead"], 1, "co-installed plugins must evaluate one call once")
        self.assertEqual(data["readEffect"], "allow")
        self.assertEqual(data["editEffect"], "deny")
        self.assertTrue(data["patchBlocked"])
        self.assertEqual(data["qEffect"], "allow")
        self.assertEqual(data["clientDenyEffect"], "deny")
        self.assertEqual((book / "policies" / "access.md").read_bytes(), access_before)

    # -- P0: Live OpenCode 2.5.1 loader & permission enforcement (exact review repro) --
    def test_p0_live_opencode_loader_local_global_coinstalled_and_verify_probe(self) -> None:
        from hooks.install import install_global_adapter, verify_harness

        opencode_bin = shutil.which("opencode")
        if not opencode_bin:
            self.skipTest("opencode CLI unavailable on host")

        def run_opencode_debug(cwd_dir: Path) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [opencode_bin, "debug", "agents", "--standalone", "--log-level", "debug", "--print-logs"],
                cwd=str(cwd_dir),
                env=self.env,
                capture_output=True,
                text=True,
                timeout=20,
            )

        # Condition 1: local installation (exact review repro command)
        book = self.base / "live_book"
        p_init = subprocess.run(
            [
                sys.executable,
                "-B",
                str(REPO_ROOT / "scripts" / "init_attic.py"),
                "--target",
                str(book),
                "--harness",
                "opencode",
                "--install-hooks",
                "--hooks-mode",
                "required",
                "--current-model",
                "local/probe",
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_init.returncode, 0, p_init.stdout + p_init.stderr)
        init_out = json.loads(p_init.stdout)
        self.assertEqual(init_out["status"], "OK")
        self.assertTrue(init_out["guard_activated"])
        self.assertEqual(init_out["guard_status"]["client_loader_verified"], "not_checked")

        p1 = run_opencode_debug(book)
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertIn("meta-pc-corp.js", p1.stderr)
        self.assertNotIn("LoadError", p1.stderr)

        # verify --probe-opencode-loader verifies real client loading cleanly
        ver = verify_harness(book, "opencode", probe_client_loader=True)
        self.assertTrue(ver["ok"], ver)
        self.assertEqual(ver["client_loader_verified"], "verified")
        self.assertTrue(ver["checks"]["v2_api"])
        self.assertTrue(ver["checks"]["client_copy_current"])
        self.assertTrue(ver["checks"]["client_loader"])

        # Condition 2: live permission enforcement alongside a control V2 plugin in OpenCode
        # 2a) Default corp-strict book (client default model opencode/big-pickle is NOT allowed):
        #     write & read denied, operator dialog `question` stays allowed.
        # 2b) Second disposable book explicitly allowing client's default model (opencode/big-pickle):
        #     allowed read PASSES, forbidden write to policies/access.md is DENIED & file stays unchanged,
        #     and operator dialog `question` PASSES.
        probe_src = """
export default {
  id: "zz-live-assert",
  apiVersion: 2,
  async setup(ctx) {
    const res = { readAllowed: false, writeDenied: false, questionAllowed: false };
    const sess = await ctx.session.create({ title: "live-assert" });
    try {
      await ctx.permission.assert({ sessionID: sess.id, action: "read", resources: ["AGENTS.md"] });
      res.readAllowed = true;
    } catch {}
    try {
      await ctx.permission.assert({ sessionID: sess.id, action: "write", resources: ["policies/access.md"] });
    } catch (e) {
      res.writeDenied = String(e).includes("Permission denied");
    }
    try {
      await ctx.permission.assert({ sessionID: sess.id, action: "question", resources: [] });
      res.questionAllowed = true;
    } catch {}
    console.error("LIVE_ASSERT:" + JSON.stringify(res));
  }
};
"""
        probe_plugin = book / ".opencode" / "plugins" / "zz-live-assert.js"
        probe_plugin.write_text(probe_src, encoding="utf-8")
        p2a = run_opencode_debug(book)
        probe_plugin.unlink()
        self.assertEqual(p2a.returncode, 0, p2a.stderr)
        self.assertNotIn("LoadError", p2a.stderr)
        m2a = [ln for ln in p2a.stderr.splitlines() if "LIVE_ASSERT:" in ln]
        self.assertTrue(m2a, p2a.stderr)
        live_2a = json.loads(m2a[-1].split("LIVE_ASSERT:", 1)[1])
        self.assertFalse(live_2a["readAllowed"], live_2a)
        self.assertTrue(live_2a["writeDenied"], live_2a)
        self.assertTrue(live_2a["questionAllowed"], live_2a)

        book_allowed = self.base / "live_book_allowed"
        p_init2 = subprocess.run(
            [
                sys.executable,
                "-B",
                str(REPO_ROOT / "scripts" / "init_attic.py"),
                "--target",
                str(book_allowed),
                "--harness",
                "opencode",
                "--install-hooks",
                "--hooks-mode",
                "required",
                "--allow-model",
                "opencode/big-pickle",
                "--allow-endpoint",
                "https://opencode.ai",
                "--current-model",
                "opencode/big-pickle",
                "--current-endpoint",
                "https://opencode.ai/inference/openai/v1",
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_init2.returncode, 0, p_init2.stdout + p_init2.stderr)
        access_before_live = (book_allowed / "policies" / "access.md").read_bytes()
        probe_plugin2 = book_allowed / ".opencode" / "plugins" / "zz-live-assert.js"
        probe_plugin2.write_text(probe_src, encoding="utf-8")
        p2b = run_opencode_debug(book_allowed)
        probe_plugin2.unlink()
        self.assertEqual(p2b.returncode, 0, p2b.stderr)
        self.assertNotIn("LoadError", p2b.stderr)
        m2b = [ln for ln in p2b.stderr.splitlines() if "LIVE_ASSERT:" in ln]
        self.assertTrue(m2b, p2b.stderr)
        live_2b = json.loads(m2b[-1].split("LIVE_ASSERT:", 1)[1])
        self.assertTrue(live_2b["readAllowed"], live_2b)
        self.assertTrue(live_2b["writeDenied"], live_2b)
        self.assertTrue(live_2b["questionAllowed"], live_2b)
        self.assertEqual((book_allowed / "policies" / "access.md").read_bytes(), access_before_live)

        # Condition 3: global installation in clean profile + co-installed with local
        oc_cfg = self.home / ".config" / "opencode"
        install_global_adapter("opencode", config_dir=oc_cfg)
        ordinary = self.base / "plain_dir"
        ordinary.mkdir()
        p_glob = run_opencode_debug(ordinary)
        self.assertEqual(p_glob.returncode, 0, p_glob.stderr)
        self.assertIn("meta-pc-corp.js", p_glob.stderr)
        self.assertNotIn("LoadError", p_glob.stderr)

        p_co = run_opencode_debug(book)
        self.assertEqual(p_co.returncode, 0, p_co.stderr)
        self.assertNotIn("LoadError", p_co.stderr)

    # -- P1 #2: Honest guard_activated & Quickstart parity --
    def test_p1_init_guard_activated_honesty_across_modes_and_models(self) -> None:
        from scripts.init_attic import init_workspace

        # 1. --hooks-mode disabled -> guard_activated MUST be False
        w_dis = self.base / "guard_disabled"
        r_dis = init_workspace(w_dis, harness="opencode", hooks_mode="disabled", source_repo=REPO_ROOT)
        self.assertEqual(r_dis["status"], "OK", r_dis)
        self.assertTrue(r_dis["trust_registered"])
        self.assertFalse(r_dis["guard_activated"])
        self.assertEqual(r_dis["guard_status"]["effective"], "disabled_by_user")
        self.assertFalse((w_dis / ".opencode" / "plugins" / "meta-pc-corp.js").exists())

        # 2. --hooks-mode required WITHOUT --install-hooks (clean profile) -> INCOMPLETE_INIT & guard_activated=False
        w_req_no = self.base / "guard_req_no_install"
        r_req_no = init_workspace(w_req_no, harness="opencode", hooks_mode="required", install_hooks=False, source_repo=REPO_ROOT)
        self.assertEqual(r_req_no["status"], "INCOMPLETE_INIT", r_req_no)
        self.assertEqual(r_req_no["rc"], 1)
        self.assertFalse(r_req_no["trust_registered"])
        self.assertFalse(r_req_no["guard_activated"])
        self.assertEqual(r_req_no["guard_status"]["effective"], "incomplete")

        # 3. --install-hooks WITHOUT --current-model -> OK for compat, but guard_activated=False (model_not_checked)
        w_nomodel = self.base / "guard_no_model"
        r_nm = init_workspace(w_nomodel, harness="opencode", install_hooks=True, source_repo=REPO_ROOT)
        self.assertEqual(r_nm["status"], "OK", r_nm)
        self.assertTrue(r_nm["trust_registered"])
        self.assertTrue(r_nm["hooks"]["verified"])
        self.assertFalse(r_nm["guard_activated"])
        self.assertFalse(r_nm["guard_status"]["model_verified"])
        self.assertEqual(r_nm["guard_status"]["effective"], "model_not_checked")
        self.assertEqual(r_nm["guard_status"]["client_loader_verified"], "not_checked")

        # 4. --install-hooks + --hooks-mode required + verified --current-model -> guard_activated=True, honest client_loader
        w_full = self.base / "guard_full"
        r_full = init_workspace(
            w_full,
            harness="opencode",
            install_hooks=True,
            hooks_mode="required",
            current_model="local/probe",
            source_repo=REPO_ROOT,
        )
        self.assertEqual(r_full["status"], "OK", r_full)
        self.assertTrue(r_full["trust_registered"])
        self.assertTrue(r_full["guard_activated"])
        self.assertEqual(r_full["guard_status"]["effective"], "ready_pending_client_load")
        self.assertEqual(r_full["guard_status"]["client_loader_verified"], "not_checked")

        # 5. Unapproved --current-model refuses before writing files with guard_activated=False
        w_bad = self.base / "guard_bad_model"
        r_bad = init_workspace(
            w_bad,
            harness="opencode",
            install_hooks=True,
            hooks_mode="required",
            current_model="vllm-local/probe",
            source_repo=REPO_ROOT,
        )
        self.assertEqual(r_bad["status"], "REFUSED_MODEL_INCOMPATIBLE")
        self.assertFalse(r_bad["guard_activated"])
        self.assertFalse(w_bad.exists())

        # 6. Quickstart docs synced with init-attic (--current-model + --hooks-mode required)
        for rel in ("README.md", "README.ru.md", "INSTALL.md", "docs/site/index.html"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("--current-model", txt, rel)
            self.assertIn("--hooks-mode required", txt, rel)

    # -- P1 #3: update_attic syncs & restores managed .opencode/plugins/meta-pc-corp.js --
    def test_p1_update_attic_syncs_and_restores_owned_opencode_client_copy_and_preserves_foreign(self) -> None:
        from hooks.install import verify_harness
        from scripts import update_attic
        from scripts.init_attic import init_workspace

        pkg1 = _copy_package(REPO_ROOT, self.base / "oc_pkg1")
        pkg2 = _copy_package(REPO_ROOT, self.base / "oc_pkg2")
        marker_comment = "\n// v1.4.2-review-marker-check\n"
        p2_js = pkg2 / "adapters" / "opencode" / "plugin.js"
        p2_js.write_text(p2_js.read_text(encoding="utf-8") + marker_comment, encoding="utf-8")

        w = self.base / "oc_update_book"
        self.assertEqual(
            init_workspace(
                w,
                harness="opencode",
                install_hooks=True,
                red_policy="deny",
                current_model="local/probe",
                source_repo=pkg1,
            )["status"],
            "OK",
        )
        client_js = w / ".opencode" / "plugins" / "meta-pc-corp.js"
        before_client = client_js.read_bytes()
        before_tpl = (w / ".attic" / "adapters" / "opencode" / "plugin.js").read_bytes()

        # Check detects BOTH .attic/adapters/opencode/plugin.js AND .opencode/plugins/meta-pc-corp.js
        chk = update_attic.check_update(w, pkg2)
        self.assertEqual(chk["status"], "UPDATE_AVAILABLE")
        self.assertIn(".attic/adapters/opencode/plugin.js", chk["changed_files"])
        self.assertIn(".opencode/plugins/meta-pc-corp.js", chk["changed_files"])
        self.assertEqual(chk["client_adapter_updates"], [".opencode/plugins/meta-pc-corp.js"])

        # Apply updates BOTH, preserves red_policy="deny", and emits client_reload_note
        app = update_attic.apply_update(w, pkg2, confirm=True, check_report=chk)
        self.assertEqual(app["status"], "UPDATED", app)
        self.assertIn(".opencode/plugins/meta-pc-corp.js", app["client_adapter_updates"])
        self.assertIn("restart OpenCode", str(app.get("client_reload_note", "")))
        updated_text = client_js.read_text(encoding="utf-8")
        self.assertIn("v1.4.2-review-marker-check", updated_text)
        self.assertIn('DEFAULT_RED_POLICY = "deny"', updated_text)

        # Post-update check is UP_TO_DATE and verify passes
        self.assertEqual(update_attic.check_update(w, pkg2)["status"], "UP_TO_DATE")
        ver_ok = verify_harness(w, "opencode")
        self.assertTrue(ver_ok["ok"], ver_ok)
        self.assertTrue(ver_ok["checks"]["client_copy_current"])

        # Simulate stale client copy (only template updated) -> verify MUST FAIL client_copy_current!
        client_js.write_bytes(before_client)
        ver_stale = verify_harness(w, "opencode")
        self.assertFalse(ver_stale["ok"])
        self.assertFalse(ver_stale["checks"]["client_copy_current"])
        # Restore updated bytes before testing journal restore
        client_js.write_text(updated_text, encoding="utf-8")

        # Journal restore reverts BOTH template and client copy byte-for-byte
        res = update_attic.restore_update(w, Path(str(app["journal_path"])), confirm=True)
        self.assertEqual(res["status"], "RESTORED", res)
        self.assertEqual(client_js.read_bytes(), before_client)
        self.assertEqual((w / ".attic" / "adapters" / "opencode" / "plugin.js").read_bytes(), before_tpl)

        # Legacy V1 owned client copy fails verify v2_api and is upgraded cleanly by update_attic
        client_js.write_text(
            '// _owner: meta-pc-corp | harness: opencode | format: 1\n'
            'const DEFAULT_RED_POLICY = "deny";\n'
            'export default async (ctx) => ({});\n',
            encoding="utf-8",
        )
        ver_v1 = verify_harness(w, "opencode")
        self.assertFalse(ver_v1["ok"])
        self.assertFalse(ver_v1["checks"]["v2_api"])
        app_v2 = update_attic.apply_update(w, pkg2, confirm=True)
        self.assertEqual(app_v2["status"], "UPDATED", app_v2)
        self.assertTrue(verify_harness(w, "opencode")["ok"])

        # Foreign user plugin at .opencode/plugins/meta-pc-corp.js (no marker) is NEVER overwritten
        foreign_bytes = b"// custom user opencode plugin\nexport default { id: 'custom', apiVersion: 2, async setup() {} };\n"
        client_js.write_bytes(foreign_bytes)
        chk_f = update_attic.check_update(w, pkg1)
        self.assertNotIn(".opencode/plugins/meta-pc-corp.js", chk_f["changed_files"])
        self.assertTrue(any(n["code"] == "FOREIGN_CLIENT_PLUGIN_PRESERVED" for n in chk_f["client_adapter_notices"]))
        update_attic.apply_update(w, pkg1, confirm=True)
        self.assertEqual(client_js.read_bytes(), foreign_bytes)

        # Non-opencode attic without client plugin -> update NEVER creates .opencode/plugins/meta-pc-corp.js
        w_codex = self.base / "codex_no_oc"
        self.assertEqual(init_workspace(w_codex, harness="codex", source_repo=pkg1)["status"], "OK")
        update_attic.apply_update(w_codex, pkg2, confirm=True)
        self.assertFalse((w_codex / ".opencode" / "plugins" / "meta-pc-corp.js").exists())

    # -- P1 #4: v1.3.1 -> v1.4.2 upgrade via new package + opencode policy_notices --
    def test_p1_v131_upgrade_policy_notices_and_skill_guidance(self) -> None:
        from scripts import update_attic
        from scripts.init_attic import init_workspace

        w = self.base / "v131_book"
        self.assertEqual(init_workspace(w, harness="claude-code", source_repo=REPO_ROOT)["status"], "OK")
        # Simulate a v1.3.1 workspace: no manifest.json, no hooks/, no adapters/, and no opencode in access.md
        (w / ".attic" / "manifest.json").unlink()
        shutil.rmtree(w / ".attic" / "hooks")
        shutil.rmtree(w / ".attic" / "adapters")
        access_path = w / "policies" / "access.md"
        access_v131 = access_path.read_text(encoding="utf-8").replace(", opencode]", "]")
        access_path.write_text(access_v131, encoding="utf-8")
        access_bytes_before = access_path.read_bytes()
        note_path = w / "knowledge" / "custom-note.md"
        note_path.write_text("# Preserved user note\n", encoding="utf-8")

        chk = update_attic.check_update(w, REPO_ROOT)
        self.assertEqual(chk["status"], "UPDATE_AVAILABLE")
        self.assertIn(".attic/manifest.json", chk["added_files"])
        self.assertIn(".attic/hooks/dispatch.py", chk["added_files"])
        self.assertIn(".attic/adapters/opencode/bridge.py", chk["added_files"])
        self.assertTrue(
            any(n["code"] == "OPENCODE_NOT_IN_ALLOWED_HARNESSES" for n in chk["policy_notices"]),
            chk["policy_notices"],
        )

        app = update_attic.apply_update(w, REPO_ROOT, confirm=True, check_report=chk)
        self.assertEqual(app["status"], "UPDATED", app)
        self.assertEqual(update_attic.check_update(w, REPO_ROOT)["status"], "UP_TO_DATE")
        self.assertEqual(access_path.read_bytes(), access_bytes_before)
        self.assertEqual(note_path.read_text(encoding="utf-8"), "# Preserved user note\n")

        # Separate operator-approved step via manage_policy.py clears the notice
        plan_f = self.base / "add_oc_plan.json"
        p_plan = subprocess.run(
            [
                sys.executable,
                "-B",
                str(w / ".attic" / "scripts" / "manage_policy.py"),
                "plan",
                "--root",
                str(w),
                "--add-harness",
                "opencode",
                "--out",
                str(plan_f),
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_plan.returncode, 0, p_plan.stdout + p_plan.stderr)
        phash = json.loads(p_plan.stdout)["plan_hash"]
        p_app = subprocess.run(
            [
                sys.executable,
                "-B",
                str(w / ".attic" / "scripts" / "manage_policy.py"),
                "apply",
                "--root",
                str(w),
                "--plan",
                str(plan_f),
                "--confirm-hash",
                phash,
                "--confirm-write",
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_app.returncode, 0, p_app.stdout + p_app.stderr)
        self.assertEqual(update_attic.check_update(w, REPO_ROOT)["policy_notices"], [])

        # Restore cleanly removes newly added files and preserves access/note
        res = update_attic.restore_update(w, Path(str(app["journal_path"])), confirm=True)
        self.assertEqual(res["status"], "RESTORED", res)
        self.assertFalse((w / ".attic" / "manifest.json").exists())

        # update-attic SKILL.md documents running the new package engine + --check-report + manage_policy.py
        skill_txt = (REPO_ROOT / "skills" / "update-attic" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("<new-package-root>/scripts/update_attic.py", skill_txt)
        self.assertIn("--check-report", skill_txt)
        self.assertIn("manage_policy.py", skill_txt)

    # -- P1 #5: Object model {providerID, id} & avatar reminder surviving compaction --
    def test_p1_structured_model_object_and_compaction_avatar_reminder(self) -> None:
        from adapters.opencode.bridge import evaluate_event
        from hooks.dispatch import _extract_model
        from scripts.init_attic import init_workspace

        # 1. Model extraction parity for string vs V2 object shapes
        self.assertEqual(_extract_model({"model": "vllm-local/probe"}), "vllm-local/probe")
        self.assertEqual(_extract_model({"model": {"providerID": "vllm-local", "id": "probe"}}), "vllm-local/probe")
        self.assertEqual(_extract_model({"model": {"providerID": "vllm-local", "modelID": "probe"}}), "vllm-local/probe")
        self.assertEqual(
            _extract_model({"model": {"data": {"providerID": "vllm-local", "modelID": "Qwen/Qwen2.5"}}}),
            "vllm-local/Qwen/Qwen2.5",
        )
        self.assertIsNone(_extract_model({}))

        book_a = self.base / "compact_book_a"
        book_b = self.base / "compact_book_b"
        self.assertEqual(
            init_workspace(
                book_a,
                harness="opencode",
                allowed_models=["vllm-local/probe"],
                current_model="vllm-local/probe",
                install_hooks=True,
                source_repo=REPO_ROOT,
            )["status"],
            "OK",
        )
        self.assertEqual(
            init_workspace(
                book_b,
                harness="opencode",
                allowed_models=["other-local/model-b"],
                current_model="other-local/model-b",
                install_hooks=True,
                source_repo=REPO_ROOT,
            )["status"],
            "OK",
        )
        sample_avatar = (REPO_ROOT / "docs" / "personalization" / "avatar.example.md").read_text(encoding="utf-8")
        (book_a / "personalization" / "avatar.md").write_text(sample_avatar, encoding="utf-8")
        (book_b / "personalization" / "avatar.md").write_text(sample_avatar, encoding="utf-8")

        # Bridge check: string and {providerID, id} both allow read; missing model denies
        r_str, _ = evaluate_event(
            "pre-tool-use",
            {"model": "vllm-local/probe", "tool_name": "Read", "tool_input": {"file_path": "AGENTS.md"}},
            cwd=book_a,
        )
        r_obj, _ = evaluate_event(
            "pre-tool-use",
            {"model": {"providerID": "vllm-local", "id": "probe"}, "tool_name": "Read", "tool_input": {"file_path": "AGENTS.md"}},
            cwd=book_a,
        )
        r_none, _ = evaluate_event(
            "pre-tool-use",
            {"tool_name": "Read", "tool_input": {"file_path": "AGENTS.md"}},
            cwd=book_a,
        )
        self.assertEqual(r_str["decision"], "allow")
        self.assertEqual(r_obj["decision"], "allow")
        self.assertEqual(r_none["decision"], "deny")

        # 2. Node V2 plugin.js: context -> compaction preserves avatar reminder; unknown/switched model or book denies!
        node_bin = shutil.which("node")
        if not node_bin:
            return
        plugin_uri = (book_a / ".opencode" / "plugins" / "meta-pc-corp.js").as_uri()
        node_script = f"""
import MetaPcCorpPlugin from {json.dumps(plugin_uri)};
const hooks = {{}};
const mk = (prefix) => ({{ async hook(n, fn) {{ hooks[prefix + "." + n] = fn; return {{ dispose() {{}} }}; }} }});
await MetaPcCorpPlugin.setup({{
  location: {{ directory: {json.dumps(str(book_a))} }},
  permission: mk("permission"),
  session: mk("session"),
  tool: mk("tool"),
}});

// A: session.context with object model {{providerID, id}} -> avatar reminder present
const ctxA = {{ cwd: {json.dumps(str(book_a))}, sessionID: "s-main", model: {{ providerID: "vllm-local", id: "probe" }}, system: [] }};
await hooks["session.context"](ctxA);

// A: session.compaction in SAME session/book WITHOUT model field -> inherits verified session model -> avatar present!
const cmpA = {{ cwd: {json.dumps(str(book_a))}, sessionID: "s-main", context: [] }};
await hooks["session.compaction"](cmpA);

// Unknown session with NO prior model -> compaction without model stays denied -> NO avatar reminder!
const cmpUnknown = {{ cwd: {json.dumps(str(book_a))}, sessionID: "s-never-seen", context: [] }};
await hooks["session.compaction"](cmpUnknown);

// Model switch to denied model in same session -> re-evaluated -> NO avatar reminder!
const ctxDenied = {{ cwd: {json.dumps(str(book_a))}, sessionID: "s-main", model: {{ providerID: "cloud", id: "forbidden" }}, system: [] }};
await hooks["session.context"](ctxDenied);
const cmpDenied = {{ cwd: {json.dumps(str(book_a))}, sessionID: "s-main", context: [] }};
await hooks["session.compaction"](cmpDenied);

// Restore allowed model in A, then switch to book B (where vllm-local/probe is NOT allowed) -> NO avatar reminder in B!
await hooks["session.context"]({{ cwd: {json.dumps(str(book_a))}, sessionID: "s-switch", model: {{ providerID: "vllm-local", id: "probe" }}, system: [] }});
const cmpBNoModel = {{ cwd: {json.dumps(str(book_b))}, sessionID: "s-switch", context: [] }};
await hooks["session.compaction"](cmpBNoModel);
const cmpBModelA = {{ cwd: {json.dumps(str(book_b))}, sessionID: "s-switch", model: {{ providerID: "vllm-local", id: "probe" }}, context: [] }};
await hooks["session.compaction"](cmpBModelA);

console.log(JSON.stringify({{
  ctxAHasAvatar: ctxA.system.join("\\n").includes("personalization/avatar.md"),
  cmpAHasAvatar: cmpA.context.join("\\n").includes("personalization/avatar.md"),
  cmpUnknownHasAvatar: cmpUnknown.context.join("\\n").includes("personalization/avatar.md"),
  cmpDeniedHasAvatar: cmpDenied.context.join("\\n").includes("personalization/avatar.md"),
  cmpBNoModelHasAvatar: cmpBNoModel.context.join("\\n").includes("personalization/avatar.md"),
  cmpBModelAHasAvatar: cmpBModelA.context.join("\\n").includes("personalization/avatar.md"),
}}));
"""
        proc = subprocess.run([node_bin, "--input-type=module", "-e", node_script], env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        verdict = json.loads(proc.stdout.strip())
        self.assertTrue(verdict["ctxAHasAvatar"], verdict)
        self.assertTrue(verdict["cmpAHasAvatar"], verdict)
        self.assertFalse(verdict["cmpUnknownHasAvatar"], verdict)
        self.assertFalse(verdict["cmpDeniedHasAvatar"], verdict)
        self.assertFalse(verdict["cmpBNoModelHasAvatar"], verdict)
        self.assertFalse(verdict["cmpBModelAHasAvatar"], verdict)

    # -- P2 #6: Importing test modules never leaks ATTIC_ALLOW_WRITE --
    def test_p2_importing_test_modules_does_not_leak_attic_allow_write(self) -> None:
        clean_env = dict(self.env)
        clean_env.pop("ATTIC_ALLOW_WRITE", None)
        probe_code = (
            "import os, sys;"
            f"sys.path.insert(0, {json.dumps(str(REPO_ROOT))});"
            "import tests.test_hooks, tests.test_experience_and_triage, tests.test_curate_tune_export_update;"
            "print(repr(os.environ.get('ATTIC_ALLOW_WRITE')))"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", probe_code],
            env=clean_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout.strip(), "None")


if __name__ == "__main__":
    unittest.main(verbosity=2)
