"""A44-W0 reproduction-first pins for the P0 pair (packet h-9c40b013329d).

External audit «Обслуживание Чердака и надёжность хуков» 2026-12-29, base
dev 6dc12ef / main 5b4e0d9 (v1.5.1). W0 is REPRODUCTION-FIRST: every defect
below must be pinned by a failing test BEFORE any W1 implementation code.

F1 — refusal-reason clarity (audit §2 F1, §4 operations matrix):
  The Write-Policy deny reasons delivered to flag-less agent tools must name
  an APPLICABLE canonical procedure/owner for the target at hand, and must
  NOT advise ``--confirm-write`` / ``ATTIC_ALLOW_WRITE=1`` as the
  authorization path when the calling tool has no such flag (an OpenCode
  ``edit``/``file_edit`` tool or a Claude/ZCode ``Edit`` call cannot pass a
  CLI flag). Defective strings pinned here:
    - adapters/opencode/bridge.py L538 (patch gate): "authorize with
      {WORK_WRITE_ENV}=1 or CLI --confirm-write"
    - bridge.py L569 (shell non-Green) + L635 (file target): "use per-call
      --confirm-write; never set {WORK_WRITE_ENV}=1 globally"
    - hooks/dispatch.py L570-571 (stacked verdict, all non-OpenCode
      harnesses): "authorize with {WORK_WRITE_ENV}=1 (exact value) or the
      per-call CLI flag on mutators"
  The CORRECT posture model is bridge.py L374 (guard_footer): name the
  canonical route, never present global env as authorization, keep the
  no-bypass stop discipline.
  Canonical procedure for a protected ``knowledge/**`` page under the deny
  policy: ``apply_changes.py`` plan route (plan-knowledge -> operator
  consent -> apply --confirm-hash --confirm-write; templates/AGENTS.md and
  the audit §4 matrix agree). The W1 reason must therefore NAME
  ``apply_changes`` (owner) for a knowledge target; the exact wording is
  free, the contract is not.

F3.2 — verify readiness honesty (audit §6):
  ``install.py`` L773 sets ``overall`` from trust status ONLY:
  ``ACTION_REQUIRED if not trust registered else PASS`` — so a failed
  verification (ok=false, e.g. a dangling stored dispatch path) still
  reports ``overall == "PASS"`` whenever the book is trusted. «При
  обязательном провале ok=false несовместим с вложенным overall=PASS».
  Three path states are pinned:
    state 1 (control): stored dispatch = book-local runtime copy -> PASS;
    state 2 (control): stored dispatch = source-package copy, no book-local
      runtime (probes fall back to the package dispatch, X == Y aligned)
      -> PASS;
    state 3 (RED): the source package holding the stored dispatch path is
      MOVED (dangling) -> config false / ok false / overall MUST NOT be
      PASS.
  Plus the mismatch blind spot (RED until W1): config points at file X
  while the verified local runtime is Y != X and the probes pass on Y —
  verify must NOT report full readiness (it validated the wrong file).

Old-book compatibility (audit §7 W0.4):
  - ``policies/work.md`` ABSENT -> legacy inactive Write-Policy semantics
    preserved: the gate adds no verdict and no auto-authority (the
    dispatch-level leg is already pinned by
    test_hooks.test_write_policy_inactive_without_policy_file; the
    function-level leg is pinned here so W1 cannot silently change it).
  - Existing (tuned) policy books survive update-attic: ``policies/**`` is
    NOT in the update-managed diff set (_is_managed_relpath exclusion), so
    update never rewrites a deployed book — preservation is ALREADY
    handled structurally; this pin documents it (packet: «if preservation
    is already handled, the pin documents it»). The whole-missing
    structural path (migrate-plan/migrate-apply, R3: existing files are
    never edited in place) is pinned by
    test_curate_tune_export_update.TestMigrationLifecycle.

RED-first accounting (recorded before any W1 code):
  expected RED now — F1a, F1b, F1c, state 3 overall, mismatch readiness (5);
  expected GREEN now and through W1 — state 1 control, state 2 control,
  old-book pins (4).
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

PRODUCT = Path(__file__).resolve().parents[1]

# A42 registry self-sandboxing (H18 INFO-1): every direct invocation gets a
# per-process temp trust registry — the shared user profile is never touched.
import sys as _sys
from pathlib import Path as _Path

_A42_ROOT = _Path(__file__).resolve().parents[1]
if str(_A42_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_A42_ROOT))
from tests._registry_sandbox import install as _reg_install, restore as _reg_restore

if str(PRODUCT) not in sys.path:
    sys.path.insert(0, str(PRODUCT))

_PREV_ATTIC_ALLOW_WRITE: str | None = None


def setUpModule() -> None:
    _reg_install()  # A42: FIRST line of the body (merge rule — never a second def)
    global _PREV_ATTIC_ALLOW_WRITE
    _PREV_ATTIC_ALLOW_WRITE = os.environ.get("ATTIC_ALLOW_WRITE")
    # Gate ACTIVE (unauthorized) for the whole module: F1 needs the deny
    # verdicts; F3.2 verify is write-aware and mirrors the stacked verdict.
    os.environ["ATTIC_ALLOW_WRITE"] = ""
    os.environ.pop("ATTIC_ALLOW_RED_ZONE", None)


def tearDownModule() -> None:
    if _PREV_ATTIC_ALLOW_WRITE is None:
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
    else:
        os.environ["ATTIC_ALLOW_WRITE"] = _PREV_ATTIC_ALLOW_WRITE
    _reg_restore()  # A42: LAST line of the body (merge rule)


# --------------------------------------------------------------------------
# Fixture helpers (temp books only — no live books, configs, or credentials)
# --------------------------------------------------------------------------

PERMISSIVE_ACCESS = (
    "---\n"
    "allowed_harnesses: [\"*\"]\n"
    "allowed_models: [\"local/*\"]\n"
    "unknown_model_policy: warn\n"
    "git_remote_policy: forbid\n"
    "allowed_git_remotes: []\n"
    "---\n"
)


def _init_book(root: Path, harness: str = "codex") -> None:
    from scripts.init_attic import init_workspace

    res = init_workspace(root, harness=harness)
    if res.get("status") != "OK":
        raise AssertionError(f"init_workspace failed: {res}")


def _write_permissive_access(root: Path) -> None:
    # Existing fixture convention (test_hooks._attic): the access gate must
    # not mask the write-policy verdicts under test.
    (root / "policies" / "access.md").write_text(PERMISSIVE_ACCESS, encoding="utf-8")


def _run_bridge(event: str, root: Path, payload: dict) -> tuple[int, dict]:
    """Drive the REAL product bridge subprocess (production invocation path)."""
    env = os.environ.copy()
    env["ATTIC_ALLOW_WRITE"] = ""
    env["ATTIC_ALLOW_RED_ZONE"] = ""
    proc = subprocess.run(
        [
            sys.executable,
            str(PRODUCT / "adapters" / "opencode" / "bridge.py"),
            "--event",
            event,
            "--cwd",
            str(root),
        ],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(PRODUCT),
        timeout=120,
    )
    try:
        data = json.loads(proc.stdout.strip())
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout, "_stderr": proc.stderr}
    return proc.returncode, data if isinstance(data, dict) else {"_parsed": data}


def _run_dispatch(harness: str, event: str, payload: dict, root: Path) -> tuple[int, str]:
    """In-process dispatch drive (test_hooks._run convention: hermetic env)."""
    from hooks import dispatch as hook_dispatch

    stdin_text = json.dumps(payload)
    argv = ["--harness", harness, "--event", event, "--cwd", str(root)]
    buf = io.StringIO()
    env = {"ATTIC_ALLOW_WRITE": "", "ATTIC_ALLOW_RED_ZONE": ""}
    with mock.patch.dict(os.environ, env), mock.patch.object(
        sys, "stdin", io.StringIO(stdin_text)
    ), redirect_stdout(buf):
        os.environ.pop("ATTIC_MODEL", None)
        rc = hook_dispatch.main(argv)
    return rc, buf.getvalue()


def _run_install(target: Path, *harness_args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [
            sys.executable, str(PRODUCT / "hooks" / "install.py"),
            "install", "--harness", *harness_args, "--target", str(target), "--json",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180,
    )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout, "_stderr": proc.stderr}
    return proc.returncode, data if isinstance(data, dict) else {}


def _run_verify(target: Path, harness: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [
            sys.executable, str(PRODUCT / "hooks" / "install.py"),
            "verify", "--harness", harness, "--target", str(target), "--json",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300,
    )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout, "_stderr": proc.stderr}
    return proc.returncode, data if isinstance(data, dict) else {}


def _cmd(stub: Path, harness: str, event: str, red_policy: str | None = None) -> str:
    cmd = f'python "{stub.as_posix()}" --harness {harness} --event {event}'
    if red_policy:
        cmd += f" --red-policy {red_policy}"
    return cmd


def _owned(command: str) -> dict:
    return {"type": "command", "command": command, "_owner": "meta-pc-corp"}


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def _codex_shape(stub: Path) -> dict:
    """Full installer-grammar codex config shape referencing a given dispatch."""
    return {
        "SessionStart": [_owned(_cmd(stub, "codex", "session-start"))],
        "PreToolUse": [
            {"matcher": "apply_patch|Write|Edit",
             "hooks": [_owned(_cmd(stub, "codex", "pre-tool-use", "ask"))]},
            {"matcher": "Bash",
             "hooks": [_owned(_cmd(stub, "codex", "pre-tool-use", "ask"))]},
        ],
        "PostToolUseFailure": [_owned(_cmd(stub, "codex", "post-tool-use-failure"))],
        "PreCompact": [_owned(_cmd(stub, "codex", "pre-compact"))],
    }


def _stored_codex_commands(root: Path) -> list[str]:
    cfg = root / ".codex" / "hooks.json"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    found: list[str] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("_owner") == "meta-pc-corp":
                for key in ("command", "bash", "powershell"):
                    value = node.get(key)
                    if isinstance(value, str):
                        found.append(value)
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return found


def _bridge_write_payload(root: Path, *, event: str, session: str) -> dict:
    """OpenCode write-gate payload for a protected knowledge/ target."""
    kb_page = str(root / "knowledge" / "w0-page.md")
    if event == "permission-evaluate":
        return {
            "cwd": str(root),
            "session_id": session,
            "model": "local/attic-verify",
            "endpoint": None,
            "action": "file_edit",
            "tool_name": "file_edit",
            "resources": [kb_page],
            "tool_input": {},
            "client_decision": None,
        }
    return {
        "cwd": str(root),
        "session_id": session,
        "model": "local/attic-verify",
        "endpoint": None,
        "tool_name": "file_edit",
        "tool_input": {"filePath": kb_page},
        "resources": [],
    }


# --------------------------------------------------------------------------
# F1 — refusal-reason clarity (expected RED until W1)
# --------------------------------------------------------------------------


class TestF1RefusalClarity(unittest.TestCase):
    """The deny reason must name the applicable procedure; never advise
    flags the calling tool does not have."""

    def _book(self) -> Path:
        tmp = tempfile.mkdtemp(prefix="w0-wgc-f1-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root, harness="claude-code")
        _write_permissive_access(root)
        return root

    def _assert_reason_contract(self, reason: str) -> None:
        # (1) names the canonical procedure/owner for a knowledge/ target
        self.assertIn(
            "apply_changes", reason,
            "deny reason must name the applicable canonical procedure "
            "(owner) for the target at hand — got: " + reason,
        )
        # (2) never advises flags the calling (flag-less) tool does not have
        self.assertNotIn(
            "--confirm-write", reason,
            "deny reason must not advise --confirm-write to a tool that "
            "has no such flag — got: " + reason,
        )
        self.assertNotIn(
            "authorize with ATTIC_ALLOW_WRITE", reason,
            "deny reason must not advise the global env as the "
            "authorization path — got: " + reason,
        )

    def test_f1a_permission_evaluate_reason_names_applicable_procedure(self):
        root = self._book()
        rc, data = _run_bridge(
            "permission-evaluate", root,
            _bridge_write_payload(root, event="permission-evaluate", session="w0-f1a"),
        )
        self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
        # Sanity: the write gate fired (not the access gate, not boundaries).
        self.assertEqual(data.get("decision"), "deny", msg=data)
        self.assertEqual(data.get("category"), "write_policy", msg=data)
        self._assert_reason_contract(str(data.get("reason", "")))

    def test_f1b_pre_tool_use_reason_names_applicable_procedure(self):
        root = self._book()
        rc, data = _run_bridge(
            "pre-tool-use", root,
            _bridge_write_payload(root, event="pre-tool-use", session="w0-f1b"),
        )
        self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
        self.assertEqual(data.get("decision"), "deny", msg=data)
        self.assertEqual(data.get("category"), "write_policy", msg=data)
        self._assert_reason_contract(str(data.get("reason", "")))

    def test_f1c_plain_dispatch_reason_names_applicable_procedure(self):
        root = self._book()
        rc, out = _run_dispatch(
            "claude-code", "pre-tool-use",
            {"tool_name": "Edit", "tool_input": {"file_path": "knowledge/w0-page.md"}},
            root,
        )
        self.assertEqual(rc, 0, msg=out)
        data = json.loads(out)
        # claude-code contract: the verdict rides hookSpecificOutput (C6 rc=0
        # structured shape); tolerate a flat shape defensively.
        hook_out = data.get("hookSpecificOutput", data)
        self.assertEqual(hook_out.get("permissionDecision"), "deny", msg=data)
        reason = str(hook_out.get("permissionDecisionReason", ""))
        self._assert_reason_contract(reason)


# --------------------------------------------------------------------------
# F3.2 — verify readiness honesty (state 3 + mismatch expected RED)
# --------------------------------------------------------------------------


class TestF32ReadinessStates(unittest.TestCase):
    def _book(self, harness: str = "codex") -> Path:
        tmp = tempfile.mkdtemp(prefix="w0-wgc-f32-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root, harness=harness)
        return root

    def test_f32_state1_book_local_dispatch_control_pass(self):
        """CONTROL: stored dispatch = the book-local runtime copy (X == Y,
        both inside the book) -> config true / ok true / overall PASS.
        Must stay GREEN through W1 (the fix must not break the aligned case).
        """
        root = self._book()
        # The installer stores the RESOLVED dispatch path — compare resolved
        # forms (mkdtemp may hand back the 8.3 short form on Windows).
        local = (root / ".attic" / "hooks" / "dispatch.py").resolve()
        self.assertTrue(local.is_file(), "init must deploy the book-local runtime")
        rc, inst = _run_install(root, "codex")
        self.assertEqual(rc, 0, msg=json.dumps(inst, indent=2))
        stored = _stored_codex_commands(root)
        self.assertTrue(stored, "installer must store owned dispatch commands")
        self.assertTrue(
            any(local.as_posix() in text for text in stored),
            f"state 1: stored path must be the book-local copy, got {stored}",
        )
        rc, data = _run_verify(root, "codex")
        self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
        self.assertEqual(data.get("status"), "PASS", msg=data)
        h = data["harnesses"]["codex"]
        self.assertTrue(h["checks"]["config"], msg=h)
        self.assertTrue(h["ok"], msg=h)
        self.assertEqual(h["overall"], "PASS", msg=h)

    def test_f32_state2_package_dispatch_control_pass(self):
        """CONTROL: no book-local runtime -> the installer stores the
        source-package dispatch (X) and the probes fall back to the same X
        (aligned) -> true PASS. Must stay GREEN through W1 (mismatch
        detection must not fire when X == the verified runtime).
        """
        root = self._book()
        local_dir = root / ".attic" / "hooks"
        self.assertTrue((local_dir / "dispatch.py").is_file())
        shutil.rmtree(local_dir)  # simulate: no autonomous local runtime
        package_dispatch = PRODUCT / "hooks" / "dispatch.py"
        self.assertTrue(package_dispatch.is_file())
        rc, inst = _run_install(root, "codex")
        self.assertEqual(rc, 0, msg=json.dumps(inst, indent=2))
        stored = _stored_codex_commands(root)
        self.assertTrue(
            any(package_dispatch.as_posix() in text for text in stored),
            f"state 2: stored path must be the package dispatch, got {stored}",
        )
        rc, data = _run_verify(root, "codex")
        self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
        self.assertEqual(data.get("status"), "PASS", msg=data)
        h = data["harnesses"]["codex"]
        self.assertTrue(h["checks"]["config"], msg=h)
        self.assertTrue(h["ok"], msg=h)
        self.assertEqual(h["overall"], "PASS", msg=h)

    def test_f32_state3_moved_source_package_overall_not_pass(self):
        """RED: the source package holding the stored dispatch path is
        MOVED -> config false / ok false / overall MUST NOT be PASS.
        Current defect: install.py L773 derives overall from trust status
        ONLY, so a trusted book reports overall=PASS while ok=false.
        """
        root = self._book()
        source = Path(root.parent) / "source_pkg" / "hooks"
        source.mkdir(parents=True)
        stub = source / "dispatch.py"
        stub.write_text("# inert stub — never executed\n", encoding="utf-8")
        _write_json(root / ".codex" / "hooks.json", _codex_shape(stub))

        # Healthy-shape guard: while X exists, verify passes.
        rc, data = _run_verify(root, "codex")
        self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
        self.assertTrue(data["harnesses"]["codex"]["checks"]["config"], msg=data)

        # The Fact-1 operation: move the source package away.
        shutil.move(str(source), str(Path(root.parent) / "moved-away"))

        rc, data = _run_verify(root, "codex")
        self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
        self.assertEqual(data.get("status"), "FAIL", msg=data)
        h = data["harnesses"]["codex"]
        self.assertFalse(h["checks"]["config"], msg=h)
        self.assertFalse(h["ok"], msg=h)
        self.assertNotEqual(
            h["overall"], "PASS",
            "ok=false is incompatible with nested overall=PASS (audit §6) — "
            f"got {h!r}",
        )

    def test_f32_mismatch_configured_vs_verified_runtime_not_full_readiness(self):
        """RED (blind spot): config points at file X (an unrelated existing
        dispatch copy) while the book HAS a local runtime Y != X; the probes
        pass on Y (install.py prefers the book-local runtime), the stored
        shape is valid on X -> verify currently reports FULL readiness
        although it validated a different file than the one configured.
        W1 must add path-mismatch detection so verify never reports full
        readiness for X != Y.
        """
        root = self._book()
        local = root / ".attic" / "hooks" / "dispatch.py"
        self.assertTrue(local.is_file(), "the book-local runtime Y must exist")
        unrelated = Path(root.parent) / "unrelated_pkg" / "dispatch.py"
        unrelated.parent.mkdir(parents=True)
        unrelated.write_text("# inert stub — parse-only shape check\n", encoding="utf-8")
        self.assertNotEqual(local.resolve(), unrelated.resolve())
        _write_json(root / ".codex" / "hooks.json", _codex_shape(unrelated))

        rc, data = _run_verify(root, "codex")
        h = data.get("harnesses", {}).get("codex", {})
        full_readiness = (
            rc == 0
            and data.get("status") == "PASS"
            and h.get("ok") is True
            and h.get("overall") == "PASS"
            and all(bool(v) for v in h.get("checks", {}).values())
        )
        self.assertFalse(
            full_readiness,
            "verify must not report full readiness when the configured "
            "dispatch (X) differs from the verified local runtime (Y) — "
            f"got rc={rc} status={data.get('status')} harness={h!r}",
        )


# --------------------------------------------------------------------------
# Old-book compatibility pins (GREEN now; regression net through W1)
# --------------------------------------------------------------------------


class TestOldBookCompatibility(unittest.TestCase):
    def test_old_book_absent_workmd_legacy_inactive_semantics(self):
        """work.md ABSENT -> the Write-Policy gate is INACTIVE: no verdict,
        no auto-authority, legacy semantics preserved. The dispatch-level
        leg is pinned by test_hooks.test_write_policy_inactive_without_policy_file;
        the function-level leg (parse/resolve/stacked-verdict) is pinned here
        so W1 cannot silently change the old-book contract.
        """
        from scripts._workpolicy import parse_work_policy, resolve_work_policy
        from hooks.dispatch import _evaluate_write_policy

        with tempfile.TemporaryDirectory(prefix="w0-wgc-old-") as tmp:
            root = Path(tmp) / "attic"
            _init_book(root, harness="codex")
            work_md = root / "policies" / "work.md"
            self.assertTrue(work_md.is_file(), "init deploys the deny book")
            self.assertEqual(
                resolve_work_policy(parse_work_policy(work_md)), "deny",
                "the deployed template book must resolve to deny (stability leg)",
            )
            work_md.unlink()
            # Legacy INACTIVE semantics: no policy, no verdict, no authority.
            self.assertIsNone(resolve_work_policy(parse_work_policy(work_md)))
            verdict, detail = _evaluate_write_policy(
                [str(root / "knowledge" / "w0-page.md")], root, cwd=root,
            )
            self.assertIsNone(verdict, "inactive gate must add NO verdict")
            self.assertEqual(detail, "")
            # And the inactive gate grants nothing: a non-Green target still
            # falls through to the boundaries layer (deny there is the
            # boundaries verdict, never a Write-Policy auto-authority).
            dec, _ = _evaluate_write_policy(
                [str(root / ".attic" / "scripts" / "x.py")], root, cwd=root,
            )
            self.assertIsNone(dec)

    def test_old_book_policies_excluded_from_update_managed_diff(self):
        """Existing (tuned) policy books survive update-attic: policies/** is
        NOT in the update-managed diff set, so update never rewrites a
        deployed book. Preservation is ALREADY handled structurally — this
        pin documents the mechanism (packet W0.4). Positive control: the
        delivery composition itself IS managed (the guard is not vacuously
        False). Whole-missing structural files ride the separate
        migrate-plan/migrate-apply path (R3: existing files never edited in
        place — test_curate_tune_export_update.TestMigrationLifecycle).
        """
        from scripts.update_attic import _is_managed_relpath

        self.assertFalse(_is_managed_relpath("policies/work.md"))
        self.assertFalse(_is_managed_relpath("policies/access.md"))
        self.assertFalse(_is_managed_relpath("policies/privacy.md"))
        # Positive control — the delivery composition is managed.
        self.assertTrue(_is_managed_relpath(".attic/hooks/dispatch.py"))
        self.assertTrue(_is_managed_relpath(".attic/scripts/apply_changes.py"))


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    """Byte snapshot for the read-only (no side effects) pin."""
    snap: dict[str, bytes] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            snap[p.relative_to(root).as_posix()] = p.read_bytes()
    return snap


class TestWriteRouteFunction(unittest.TestCase):
    """A44-W1.1 contract pins for the route-decision helper (audit §5).

    RED until scripts/_write_routes.py lands. The helper HELPS CHOOSE: it is
    NOT a grant, NOT a bypass, never exempts plan verification, ``mode`` is
    ALWAYS legacy-effective "manual" (Maintenance Mode parsing is the W2
    wave), and unknown operations produce diagnostics without promising
    automatic allowance.
    """

    def _book(self) -> Path:
        tmp = tempfile.mkdtemp(prefix="w0-wgc-route-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root, harness="codex")
        return root

    @staticmethod
    def _route(root: Path, **kwargs) -> dict:
        from scripts._write_routes import decide_write_route

        return decide_write_route(root, **kwargs)

    def test_route_core_shape_and_always_manual_mode(self):
        root = self._book()
        r = self._route(root, action="write", paths=["knowledge/x.md"])
        for key in (
            "operation", "zone", "mode", "direct_write",
            "route", "requires_confirmation", "decision",
        ):
            self.assertIn(key, r, f"missing core key {key}: {r}")
        self.assertEqual(r["mode"], "manual")
        r2 = self._route(root, action="edit", paths=["inbox/n.md"])
        self.assertEqual(
            r2["mode"], "manual",
            "mode is legacy-effective in W1 (no Maintenance Mode parsing)",
        )

    def test_route_knowledge_target_under_deny_names_plan_route(self):
        root = self._book()
        r = self._route(root, action="write", paths=["knowledge/x.md"])
        self.assertEqual(r["zone"], "yellow", r)
        self.assertEqual(r["decision"], "plan_required", r)
        self.assertFalse(r["direct_write"], r)
        self.assertTrue(r["requires_confirmation"], r)
        self.assertIn("apply_changes", r["route"], r)

    def test_route_green_intake_is_direct_write(self):
        root = self._book()
        r = self._route(root, action="write", paths=["inbox/n.md"])
        self.assertEqual(r["decision"], "allowed_direct", r)
        self.assertTrue(r["direct_write"], r)
        self.assertIn("Green", r["route"], r)

    def test_route_unknown_operation_promises_nothing(self):
        root = self._book()
        r = self._route(root, action="teleport", paths=["knowledge/x.md"])
        self.assertNotIn(r["decision"], ("allowed", "allowed_direct"), r)
        self.assertTrue(
            r.get("diagnostics"),
            "an unknown operation must surface diagnostics, not a promise",
        )

    def test_route_is_not_a_grant_and_has_no_side_effects(self):
        root = self._book()
        before = _snapshot_tree(root)
        r = self._route(
            root, action="write",
            paths=["knowledge/x.md", "AGENTS.md", "policies/access.md"],
        )
        self.assertNotIn(r["decision"], ("allowed", "allowed_direct"), r)
        self.assertFalse(r["direct_write"], r)
        self.assertEqual(
            _snapshot_tree(root), before,
            "the route helper is advisory: zero filesystem side effects",
        )

    def test_route_inactive_policy_still_names_canonical_route(self):
        root = self._book()
        (root / "policies" / "work.md").unlink()
        r = self._route(root, action="write", paths=["knowledge/x.md"])
        self.assertIn("apply_changes", r["route"], r)
        self.assertTrue(
            r.get("diagnostics"),
            "the inactive-policy state must be disclosed, never silent",
        )


class TestBridgeShellGuards(unittest.TestCase):
    """A44 late-fix pins: the REAL bridge shell path (benign allow / mutation
    deny / unverifiable fail-closed).

    Coverage gap disclosed: NO pre-existing battery module exercises the real
    bridge shell section (test_session_isolation stubs the bridge; test_hooks
    drives dispatch; the F1 pins above use file-edit tools) — an indentation
    slip in the W1 edit that moved «if not targets» OUT of «if is_mutation»
    (wrongly denying every benign shell command under a deny policy) compiled
    clean and survived the whole battery until these pins. TDD: the
    benign-allow pin is RED against the slip; mutation pins hold the contract.
    """

    def _book(self) -> Path:
        tmp = tempfile.mkdtemp(prefix="w0-wgc-shell-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root, harness="claude-code")
        _write_permissive_access(root)
        return root

    def _shell(self, root: Path, cmd: str, session: str) -> tuple[int, dict]:
        return _run_bridge("pre-tool-use", root, {
            "cwd": str(root),
            "session_id": session,
            "model": "local/attic-verify",
            "endpoint": None,
            "tool_name": "bash",
            "tool_input": {"command": cmd},
            "resources": [],
        })

    def test_bridge_shell_benign_commands_stay_allowed(self):
        root = self._book()
        for cmd in ("ls -la", "cat knowledge/x.md"):
            with self.subTest(cmd=cmd):
                rc, data = self._shell(root, cmd, "w0-shell-benign")
                self.assertEqual(rc, 0, msg=json.dumps(data))
                self.assertEqual(data.get("decision"), "allow", msg=data)
                self.assertEqual(data.get("category"), "shell_allowed", msg=data)

    def test_bridge_shell_mutation_with_target_denies_with_route(self):
        root = self._book()
        rc, data = self._shell(root, "rm knowledge/x.md", "w0-shell-mut")
        self.assertEqual(rc, 0, msg=data)
        self.assertEqual(data.get("decision"), "deny", msg=data)
        self.assertEqual(data.get("category"), "write_policy", msg=data)
        self.assertIn("apply_changes", str(data.get("reason", "")), msg=data)

    def test_bridge_shell_mutation_unverifiable_target_fail_closed(self):
        root = self._book()
        rc, data = self._shell(root, "git commit -m mutate", "w0-shell-unver")
        self.assertEqual(rc, 0, msg=data)
        self.assertEqual(data.get("decision"), "deny", msg=data)
        self.assertEqual(data.get("category"), "write_policy", msg=data)
        self.assertIn("unverifiable", str(data.get("reason", "")), msg=data)


if __name__ == "__main__":
    unittest.main()