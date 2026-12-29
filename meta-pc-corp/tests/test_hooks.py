import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]

# A42 registry self-sandboxing (H18 INFO-1): every direct invocation gets a
# per-process temp trust registry — the shared user profile is never touched.
import sys as _sys
from pathlib import Path as _Path

_A42_ROOT = _Path(__file__).resolve().parents[1]
if str(_A42_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_A42_ROOT))
from tests._registry_sandbox import install as _reg_install, restore as _reg_restore


if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# v1.2 §B (s2, packet h-8b237f35730a): fixtures in this module run as
# AUTHORIZED hook sessions (ATTIC_ALLOW_WRITE=1) so the pre-s2 boundaries
# verdicts they pin stay unchanged; the Write-Policy decision class itself is
# pinned by TestWritePolicyHooks with explicit hermetic env control per case.
# Scoped to setUpModule/tearDownModule so importing this module in a shared
# unittest-discover process never leaks ATTIC_ALLOW_WRITE into sibling suites.
_PREV_ATTIC_ALLOW_WRITE: str | None = None


def setUpModule() -> None:
    _reg_install()  # A42: FIRST line of the body (merge rule — never a second def)
    global _PREV_ATTIC_ALLOW_WRITE
    _PREV_ATTIC_ALLOW_WRITE = os.environ.get("ATTIC_ALLOW_WRITE")
    os.environ["ATTIC_ALLOW_WRITE"] = "1"


def tearDownModule() -> None:
    if _PREV_ATTIC_ALLOW_WRITE is None:
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
    else:
        os.environ["ATTIC_ALLOW_WRITE"] = _PREV_ATTIC_ALLOW_WRITE
    _reg_restore()  # A42: LAST line of the body (merge rule)


ALL_HARNESSES = (
    "claude-code",
    "zcode",
    "antigravity",
    "codex",
    "gemini",
    "cursor",
    "copilot",
)


def _snapshot_tree(root: Path) -> dict[str, tuple[str, int]]:
    """Capture relative paths and stat fingerprints to assert zero workspace writes."""
    if not root.exists():
        return {}
    snap: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for d in dirnames:
            p = Path(dirpath) / d
            snap[p.relative_to(root).as_posix() + "/"] = ("dir", p.stat().st_mtime_ns)
        for f in sorted(filenames):
            p = Path(dirpath) / f
            st = p.stat()
            snap[p.relative_to(root).as_posix()] = ("file", st.st_mtime_ns ^ st.st_size)
    return snap


def _extract_decision(harness: str, data: dict) -> str:
    h = harness.lower()
    if h in ("claude-code", "zcode"):
        return str(data["hookSpecificOutput"]["permissionDecision"])
    if h == "copilot":
        return str(data["permissionDecision"])
    return str(data["decision"])


class TestHooksDispatcher(unittest.TestCase):
    def _run_hook(
        self,
        harness: str,
        event: str,
        payload: dict | str,
        cwd: Path,
        extra: list[str] | None = None,
        env_overrides: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [
            sys.executable,
            str(REPO_ROOT / "hooks" / "dispatch.py"),
            "--harness",
            harness,
            "--event",
            event,
            "--cwd",
            str(cwd),
            *(extra or []),
        ]
        stdin_text = payload if isinstance(payload, str) else json.dumps(payload)
        env = os.environ.copy()
        env.pop("ATTIC_ALLOW_RED_ZONE", None)
        env.pop("ATTIC_MODEL", None)
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=str(cwd),
        )

    def _run_hook_inproc(
        self,
        harness: str,
        event: str,
        payload: dict | str,
        cwd: Path,
        extra: list[str] | None = None,
    ) -> tuple[int, str]:
        from hooks import dispatch as hook_dispatch

        stdin_text = payload if isinstance(payload, str) else json.dumps(payload)
        argv = ["--harness", harness, "--event", event, "--cwd", str(cwd), *(extra or [])]
        buf = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), redirect_stdout(buf):
            rc = hook_dispatch.main(argv)
        return rc, buf.getvalue()

    def _assert_single_json_object(self, stdout: str) -> dict:
        stripped = stdout.strip()
        self.assertTrue(stripped, "stdout must not be empty")
        parsed = json.loads(stripped)
        self.assertIsInstance(parsed, dict)
        return parsed

    def test_silent_noop_outside_attic_and_inside_meta_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain_dir = Path(tmp) / "plain"
            plain_dir.mkdir()

            meta_repo = Path(tmp) / "meta-repo"
            (meta_repo / ".agents" / "project_knowledge").mkdir(parents=True)
            (meta_repo / ".agents" / "project_knowledge" / "boundaries.md").write_text(
                "# Meta-Project Boundaries\n", encoding="utf-8"
            )
            (meta_repo / "AGENTS.md").write_text("# Meta-Project\n", encoding="utf-8")

            partial_attic = Path(tmp) / "partial-attic"
            (partial_attic / ".attic").mkdir(parents=True)
            (partial_attic / ".attic" / "attic.json").write_text(
                json.dumps({"schema_version": 1, "harnesses": ["claude-code"]}),
                encoding="utf-8",
            )

            # Subprocess smoke across all 7 harnesses inside mock meta-project repo
            for harness in ALL_HARNESSES:
                proc = self._run_hook(
                    harness,
                    "session-start",
                    {"tool_name": "Write", "tool_input": {"file_path": "AGENTS.md"}},
                    meta_repo,
                )
                self.assertEqual(proc.returncode, 0, msg=f"{harness}: {proc.stderr}")
                self.assertEqual(self._assert_single_json_object(proc.stdout), {})

            for target in (plain_dir, meta_repo, partial_attic):
                before = _snapshot_tree(target)
                for harness in ALL_HARNESSES:
                    for event in ("session-start", "pre-tool-use", "post-tool-use", "pre-compact"):
                        with self.subTest(target=target.name, harness=harness, event=event):
                            rc, out = self._run_hook_inproc(
                                harness,
                                event,
                                {"tool_name": "Write", "tool_input": {"file_path": "AGENTS.md"}},
                                target,
                            )
                            self.assertEqual(rc, 0)
                            self.assertEqual(self._assert_single_json_object(out), {})
                self.assertEqual(before, _snapshot_tree(target))

    def test_session_start_schemas_digest_and_zero_writes(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")

            # Seed inbox, draft, stale recipe, open probe, and excess experience rows
            (attic / "inbox" / "note-1.md").write_text("# Inbox Note\n", encoding="utf-8")
            (attic / "tools" / "drafts" / "draft_tool.py").write_text("print('hi')\n", encoding="utf-8")
            (attic / "knowledge" / "environment" / "stale_host.md").write_text(
                "---\n"
                "title: Stale Recipe\n"
                "kind: source-recipe\n"
                "ttl_days: 7\n"
                "last_verified: 2020-01-01\n"
                "---\n\n# Stale\n",
                encoding="utf-8",
            )
            (attic / "experience" / "tasks.md").write_text(
                "# Active Tasks\n\n- [ ] [PROBE] DIAG-001 | 2026-12-17 | hypothesis: h | discriminator: d\n",
                encoding="utf-8",
            )
            obs_rows = "\n".join(
                f"| 2026-12-17 | env | obs-{i} | impact |" for i in range(32)
            )
            (attic / "experience" / "observations.md").write_text(
                "# Observations\n\n| Date | Scope | Observation | Impact |\n| --- | --- | --- | --- |\n"
                + obs_rows
                + "\n",
                encoding="utf-8",
            )
            # Restrict models with unknown_model_policy: warn so warning banner appears
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )

            before = _snapshot_tree(attic)
            for harness in ALL_HARNESSES:
                with self.subTest(harness=harness):
                    proc = self._run_hook(harness, "session-start", {}, attic)
                    self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                    data = self._assert_single_json_object(proc.stdout)

                    if harness in ("claude-code", "zcode", "codex"):
                        self.assertEqual(data["hookSpecificOutput"]["hookEventName"], "SessionStart")
                        msg = data["hookSpecificOutput"]["additionalContext"]
                    elif harness == "gemini":
                        msg = data["hookSpecificOutput"]["additionalContext"]
                        self.assertIn("systemMessage", data)
                        self.assertTrue(data["systemMessage"])
                    elif harness == "antigravity":
                        msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
                    else:  # cursor, copilot
                        msg = data["additionalContext"]

                    self.assertLessEqual(len(msg), 4000)
                    self.assertIn(".attic/index.md", msg)
                    self.assertIn("stale_host.md", msg)
                    self.assertIn("warn", msg.lower())
                    self.assertIn("compact", msg.lower())

            self.assertEqual(before, _snapshot_tree(attic))

    def test_pre_tool_use_boundaries_policies_and_read_exemption(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")
            # Explicit permissive fixture policy (adjudication h-db37f4ab77da, Option A):
            # this test targets boundary/read-exemption mechanics, not the deployed
            # corp-strict default (no-model payloads would deny rc=2).
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )
            before = _snapshot_tree(attic)

            # Green write -> allow on all harnesses
            for harness in ALL_HARNESSES:
                payload = (
                    {"toolCall": {"name": "write_file", "args": {"TargetFile": str(attic / "inbox" / "note.md")}}}
                    if harness == "antigravity"
                    else {"tool_name": "Write", "tool_input": {"file_path": str(attic / "inbox" / "note.md")}}
                )
                proc = self._run_hook(harness, "pre-tool-use", payload, attic, ["--red-policy", "ask"])
                self.assertEqual(proc.returncode, 0, msg=f"{harness}: {proc.stderr}")
                data = self._assert_single_json_object(proc.stdout)
                self.assertEqual(_extract_decision(harness, data), "allow")

            # Red write -> ask on interactive harnesses, block/deny (rc=2) on codex/cursor
            red_target = str(attic / "policies" / "access.md")
            expected_ask = {
                "claude-code": (0, "ask"),
                "zcode": (0, "ask"),
                "copilot": (0, "ask"),
                "gemini": (0, "ask"),
                "antigravity": (0, "ask"),
                "codex": (2, "block"),
                "cursor": (2, "deny"),
            }
            for harness, (exp_rc, exp_dec) in expected_ask.items():
                payload = (
                    {"toolCall": {"name": "edit_file", "args": {"TargetFile": red_target}}}
                    if harness == "antigravity"
                    else {"tool_name": "Edit", "tool_input": {"file_path": red_target}}
                )
                proc = self._run_hook(harness, "pre-tool-use", payload, attic, ["--red-policy", "ask"])
                self.assertEqual(proc.returncode, exp_rc, msg=f"{harness}: {proc.stdout} {proc.stderr}")
                data = self._assert_single_json_object(proc.stdout)
                self.assertEqual(_extract_decision(harness, data), exp_dec)

            # boundaries.md Red-Zone Policy: ask overrides CLI --red-policy force_ask
            proc_b_override = self._run_hook(
                "antigravity",
                "pre-tool-use",
                {"toolCall": {"name": "edit_file", "args": {"TargetFile": red_target}}},
                attic,
                ["--red-policy", "force_ask"],
            )
            self.assertEqual(proc_b_override.returncode, 0)
            self.assertEqual(_extract_decision("antigravity", self._assert_single_json_object(proc_b_override.stdout)), "ask")

            # Without Red-Zone Policy in boundaries.md, CLI --red-policy force_ask applies:
            # native force_ask on antigravity, degrades to ask on claude-code/copilot/gemini
            boundaries_path = attic / "policies" / "boundaries.md"
            orig_boundaries = boundaries_path.read_text(encoding="utf-8")
            boundaries_path.write_text(
                orig_boundaries.replace("Red-Zone Policy: ask\n", ""),
                encoding="utf-8",
            )

            proc_ag_fa = self._run_hook(
                "antigravity",
                "pre-tool-use",
                {"toolCall": {"name": "edit_file", "args": {"TargetFile": red_target}}},
                attic,
                ["--red-policy", "force_ask"],
            )
            self.assertEqual(proc_ag_fa.returncode, 0)
            self.assertEqual(_extract_decision("antigravity", self._assert_single_json_object(proc_ag_fa.stdout)), "force_ask")

            proc_cop_fa = self._run_hook(
                "copilot",
                "pre-tool-use",
                {"toolName": "Edit", "toolArgs": json.dumps({"file_path": red_target})},
                attic,
                ["--red-policy", "force_ask"],
            )
            self.assertEqual(proc_cop_fa.returncode, 0)
            self.assertEqual(_extract_decision("copilot", self._assert_single_json_object(proc_cop_fa.stdout)), "ask")
            boundaries_path.write_text(orig_boundaries, encoding="utf-8")

            # ADR #15: Read on Red Zone ALWAYS allow even under --red-policy deny
            for tool_name in ("Read", "read_file", "view_file", "grep_search", "list_dir"):
                proc_read = self._run_hook(
                    "codex",
                    "pre-tool-use",
                    {"tool_name": tool_name, "tool_input": {"file_path": red_target}},
                    attic,
                    ["--red-policy", "deny"],
                )
                self.assertEqual(proc_read.returncode, 0)
                self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_read.stdout)), "allow")

            # Relative traversal -> black (protected); external OS temp path -> allowed
            proc_trav = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "Write", "tool_input": {"file_path": "../escape.txt"}},
                attic,
                ["--red-policy", "ask"],
            )
            self.assertEqual(proc_trav.returncode, 2)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_trav.stdout)), "block")

            ext_temp = str(Path(tempfile.gettempdir()) / "outside_attic_probe.txt")
            proc_ext = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "Write", "tool_input": {"file_path": ext_temp}},
                attic,
                ["--red-policy", "deny"],
            )
            self.assertEqual(proc_ext.returncode, 0)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_ext.stdout)), "allow")

            # boundaries.md Red-Zone Policy: deny overrides CLI --red-policy ask
            boundaries_path = attic / "policies" / "boundaries.md"
            boundaries_text = boundaries_path.read_text(encoding="utf-8").replace(
                "Red-Zone Policy: ask", "Red-Zone Policy: deny"
            )
            boundaries_path.write_text(boundaries_text, encoding="utf-8")

            proc_override = self._run_hook(
                "claude-code",
                "pre-tool-use",
                {"tool_name": "Edit", "tool_input": {"file_path": red_target}},
                attic,
                ["--red-policy", "ask"],
            )
            # Re-adjudicated (A14 C6, audit L48): the deny CONTRACT is rc=0 +
            # structured JSON (exit 2 would send the harness looking for a
            # stderr reason and ignore the JSON) — the pre-fix rc=2 pin
            # encoded the violation itself.
            self.assertEqual(proc_override.returncode, 0)
            self.assertEqual(_extract_decision("claude-code", self._assert_single_json_object(proc_override.stdout)), "deny")

            proc_override_cop = self._run_hook(
                "copilot",
                "pre-tool-use",
                {"tool_name": "Edit", "tool_input": {"file_path": red_target}},
                attic,
                ["--red-policy", "ask"],
            )
            self.assertEqual(proc_override_cop.returncode, 2)
            self.assertEqual(_extract_decision("copilot", self._assert_single_json_object(proc_override_cop.stdout)), "deny")

            # Malformed stdin fails closed on pre-tool-use, gracefully handled on session-start
            proc_bad_pre = self._run_hook("claude-code", "pre-tool-use", "{not-json", attic)
            # Re-adjudicated (A14 C6): the fail-closed deny keeps the
            # structured contract — rc=0 + JSON (the pre-fix rc=2 encoded
            # the violation itself).
            self.assertEqual(proc_bad_pre.returncode, 0)
            self.assertEqual(_extract_decision("claude-code", self._assert_single_json_object(proc_bad_pre.stdout)), "deny")

            proc_bad_ss = self._run_hook("claude-code", "session-start", "{not-json", attic)
            self.assertEqual(proc_bad_ss.returncode, 0)
            self._assert_single_json_object(proc_bad_ss.stdout)

            # Restore boundaries file before tree equality check? No, we modified it intentionally above; check no extra files added
            self.assertEqual(
                set(before.keys()),
                set(_snapshot_tree(attic).keys()),
            )

    def test_c6_pre_tool_use_deny_contract_rc0_structured(self):
        """C6 (audit L48, «по коду / по документации»): the Claude/ZCode
        PreToolUse deny emitted rc=2 + structured JSON + EMPTY stderr — the
        documented contract violation (exit 2 takes the block reason from
        stderr and ignores stdout JSON; structured permissionDecision
        requires exit 0). Post-fix: claude-code/zcode deny → rc=0 with the
        reason riding hookSpecificOutput.permissionDecisionReason (the JSON
        IS the contract — no stderr duplication). Scope pins: the codex /
        cursor / copilot branches keep their audited exit codes (H24
        territory — C6 does not touch them). RED pre-fix: rc=2 on both
        harnesses."""
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )
            red_target = str(attic / "policies" / "access.md")
            # Deterministic internal deny: the deployed boundaries.md default
            # is Red-Zone Policy: ask, and the boundaries file OVERRIDES the
            # CLI flag (the proc_override semantics above) — flip the file
            # policy to deny exactly like that scenario.
            boundaries_path = attic / "policies" / "boundaries.md"
            boundaries_text = boundaries_path.read_text(encoding="utf-8").replace(
                "Red-Zone Policy: ask", "Red-Zone Policy: deny"
            )
            boundaries_path.write_text(boundaries_text, encoding="utf-8")

            # The contract fix: claude-code + zcode deny → rc=0 + structured.
            for harness in ("claude-code", "zcode"):
                proc = self._run_hook(
                    harness,
                    "pre-tool-use",
                    {"tool_name": "Edit", "tool_input": {"file_path": red_target}},
                    attic,
                    ["--red-policy", "deny"],
                )
                self.assertEqual(
                    proc.returncode, 0, msg=f"{harness}: {proc.stdout} {proc.stderr}"
                )
                data = self._assert_single_json_object(proc.stdout)
                hook_out = data["hookSpecificOutput"]
                self.assertEqual(hook_out["hookEventName"], "PreToolUse")
                self.assertEqual(hook_out["permissionDecision"], "deny")
                self.assertTrue(
                    hook_out.get("permissionDecisionReason"),
                    f"{harness}: permissionDecisionReason missing",
                )

            # Fail-closed deny on malformed stdin keeps the same contract.
            proc_bad = self._run_hook(
                "claude-code", "pre-tool-use", "{not-json", attic, ["--red-policy", "deny"]
            )
            self.assertEqual(proc_bad.returncode, 0, msg=proc_bad.stderr)
            hook_bad = self._assert_single_json_object(proc_bad.stdout)["hookSpecificOutput"]
            self.assertEqual(hook_bad["permissionDecision"], "deny")

            # Scope pins: untouched branches keep their audited exit codes.
            for harness, exp_rc in (("codex", 2), ("cursor", 2), ("copilot", 2)):
                proc = self._run_hook(
                    harness,
                    "pre-tool-use",
                    {"tool_name": "Edit", "tool_input": {"file_path": red_target}},
                    attic,
                    ["--red-policy", "deny"],
                )
                self.assertEqual(
                    proc.returncode, exp_rc, msg=f"{harness}: {proc.stdout} {proc.stderr}"
                )

    def test_codex_apply_patch_multifile_inspection(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="codex")
            # Explicit permissive fixture policy (adjudication h-db37f4ab77da, Option A):
            # this test targets apply-patch inspection (red-zone block), not the
            # deployed corp-strict default (no-model payloads would deny rc=2
            # before the patch verdict is reached).
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )

            patch_mixed = (
                "*** Begin Patch\n"
                "*** Add File: inbox/ok.md\n"
                "+hello\n"
                "*** Update File: policies/access.md\n"
                "@@\n"
                "-unknown_model_policy: warn\n"
                "+unknown_model_policy: deny\n"
                "*** End Patch\n"
            )
            proc_blocked = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "apply_patch", "tool_input": {"input": patch_mixed}},
                attic,
            )
            self.assertEqual(proc_blocked.returncode, 2)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_blocked.stdout)), "block")

            patch_move_red = (
                "*** Begin Patch\n"
                "*** Update File: inbox/ok.md\n"
                "*** Move to: policies/moved.md\n"
                "*** End Patch\n"
            )
            proc_move = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "apply_patch", "tool_input": {"patch": patch_move_red}},
                attic,
            )
            self.assertEqual(proc_move.returncode, 2)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_move.stdout)), "block")

            # Also check inline apply_patch inside shell command (including lowercase & malformed patch)
            proc_heredoc = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "bash", "tool_input": {"command": f"apply_patch <<'EOF'\n{patch_mixed}\nEOF"}},
                attic,
            )
            self.assertEqual(proc_heredoc.returncode, 2)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_heredoc.stdout)), "block")

            patch_lower = (
                "cat <<'EOF' | apply_patch\n"
                "*** begin patch\n"
                "*** update file: policies/access.md\n"
                "*** end patch\n"
                "EOF"
            )
            proc_lower = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "bash", "tool_input": {"command": patch_lower}},
                attic,
            )
            self.assertEqual(proc_lower.returncode, 2)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_lower.stdout)), "block")

            patch_malformed_sh = "apply_patch <<'EOF'\n*** begin patch\nnot a valid file header\n*** end patch\nEOF"
            proc_bad_patch = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "bash", "tool_input": {"command": patch_malformed_sh}},
                attic,
            )
            self.assertEqual(proc_bad_patch.returncode, 2)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_bad_patch.stdout)), "block")

            patch_green = (
                "*** Begin Patch\n"
                "*** Add File: inbox/ok.md\n"
                "+hello\n"
                "*** Update File: workspace/scratch.md\n"
                "+note\n"
                "*** End Patch\n"
            )
            proc_ok = self._run_hook(
                "codex",
                "pre-tool-use",
                {"tool_name": "apply_patch", "tool_input": {"input": patch_green}},
                attic,
            )
            self.assertEqual(proc_ok.returncode, 0)
            self.assertEqual(_extract_decision("codex", self._assert_single_json_object(proc_ok.stdout)), "allow")

    def test_gemini_before_tool_enforces_access_policy(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [claude-code, gemini]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: deny\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )

            # Disallowed model via payload -> denied on Gemini BeforeTool (rc=0, decision=deny)
            proc_bad_model = self._run_hook(
                "gemini",
                "pre-tool-use",
                {"tool_name": "write_file", "tool_input": {"file_path": "inbox/ok.md"}, "model": "cloud/gpt-5"},
                attic,
            )
            self.assertEqual(proc_bad_model.returncode, 0)
            self.assertEqual(_extract_decision("gemini", self._assert_single_json_object(proc_bad_model.stdout)), "deny")

            # Unknown model with unknown_model_policy: deny -> denied even on read_file
            proc_unknown = self._run_hook(
                "gemini",
                "pre-tool-use",
                {"tool_name": "read_file", "tool_input": {"file_path": "inbox/ok.md"}},
                attic,
            )
            self.assertEqual(proc_unknown.returncode, 0)
            self.assertEqual(_extract_decision("gemini", self._assert_single_json_object(proc_unknown.stdout)), "deny")

            # Allowed model via ATTIC_MODEL env -> allowed
            proc_ok = self._run_hook(
                "gemini",
                "pre-tool-use",
                {"tool_name": "write_file", "tool_input": {"file_path": "inbox/ok.md"}},
                attic,
                env_overrides={"ATTIC_MODEL": "local/llama-3.3"},
            )
            self.assertEqual(proc_ok.returncode, 0)
            self.assertEqual(_extract_decision("gemini", self._assert_single_json_object(proc_ok.stdout)), "allow")

            # Disallowed harness -> denied
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [claude-code]\n"
                "allowed_models: [\"*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )
            proc_bad_harness = self._run_hook(
                "gemini",
                "pre-tool-use",
                {"tool_name": "write_file", "tool_input": {"file_path": "inbox/ok.md"}},
                attic,
            )
            self.assertEqual(proc_bad_harness.returncode, 0)
            self.assertEqual(_extract_decision("gemini", self._assert_single_json_object(proc_bad_harness.stdout)), "deny")

    def test_shell_guards_not_bypassed_by_allow_red_zone(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")
            # Explicit permissive fixture policy (adjudication h-db37f4ab77da, Option A):
            # this test targets shell-guard non-bypass under ATTIC_ALLOW_RED_ZONE, not
            # the deployed corp-strict default (no-model payloads would deny rc=2).
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )
            override_env = {"ATTIC_ALLOW_RED_ZONE": "1"}

            # ATTIC_ALLOW_RED_ZONE=1 allows Red-Zone file edit
            proc_red = self._run_hook(
                "claude-code",
                "pre-tool-use",
                {"tool_name": "Edit", "tool_input": {"file_path": "policies/access.md"}},
                attic,
                env_overrides=override_env,
            )
            self.assertEqual(proc_red.returncode, 0)
            self.assertEqual(_extract_decision("claude-code", self._assert_single_json_object(proc_red.stdout)), "allow")

            # ATTIC_ALLOW_RED_ZONE=1 MUST NOT bypass git push / --no-verify / secret guards
            for dangerous_cmd in (
                "git push origin main",
                "git commit --no-verify -m 'bypass'",
                "echo $ANTIGRAVITY_CSRF_TOKEN",
            ):
                with self.subTest(cmd=dangerous_cmd):
                    proc_sh = self._run_hook(
                        "claude-code",
                        "pre-tool-use",
                        {"tool_name": "Bash", "tool_input": {"command": dangerous_cmd}},
                        attic,
                        env_overrides=override_env,
                    )
                    # Re-adjudicated (A14 C6, audit L48): the claude-code deny
                    # contract is rc=0 + structured JSON — this pin encoded the
                    # violation (rc=2 with the reason ignored).
                    self.assertEqual(proc_sh.returncode, 0)
                    self.assertEqual(
                        _extract_decision("claude-code", self._assert_single_json_object(proc_sh.stdout)),
                        "deny",
                    )

            # Safe command allowed
            proc_safe = self._run_hook(
                "claude-code",
                "pre-tool-use",
                {"tool_name": "Bash", "tool_input": {"command": "git status"}},
                attic,
            )
            self.assertEqual(proc_safe.returncode, 0)
            self.assertEqual(_extract_decision("claude-code", self._assert_single_json_object(proc_safe.stdout)), "allow")

            # Corrupted boundaries.md (conflicting Red-Zone Policy) must fail closed even with ATTIC_ALLOW_RED_ZONE=1 and green path
            boundaries_path = attic / "policies" / "boundaries.md"
            boundaries_path.write_text(
                "Red-Zone Policy: ask\nRed-Zone Policy: deny\n\n## Green Zone\n- `inbox/**`\n",
                encoding="utf-8",
            )
            proc_corrupt_b = self._run_hook(
                "claude-code",
                "pre-tool-use",
                {"tool_name": "Write", "tool_input": {"file_path": "inbox/ok.md"}},
                attic,
                env_overrides=override_env,
            )
            # Re-adjudicated (A14 C6, audit L48): the fail-closed corrupt-boundaries
            # deny keeps the structured contract — rc=0 + JSON (the pre-fix rc=2
            # encoded the violation itself).
            self.assertEqual(proc_corrupt_b.returncode, 0)
            self.assertEqual(_extract_decision("claude-code", self._assert_single_json_object(proc_corrupt_b.stdout)), "deny")

    def test_unhandled_runtime_error_preserves_stdout_json_purity(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")
            # Write invalid UTF-8 bytes into experience/tasks.md to trigger UnicodeDecodeError
            (attic / "experience" / "tasks.md").write_bytes(b"\xff\xfe\xfd\x80")

            proc_ss = self._run_hook("claude-code", "session-start", {}, attic)
            self.assertEqual(proc_ss.returncode, 0, msg=proc_ss.stderr)
            self.assertEqual(self._assert_single_json_object(proc_ss.stdout), {})
            self.assertTrue(proc_ss.stderr.strip())

    def test_circuit_breaker_and_pre_compact_without_workspace_writes(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            cb_temp = Path(tmp) / "ostemp"
            cb_temp.mkdir()
            init_workspace(attic, harness="antigravity")
            before = _snapshot_tree(attic)
            env_tmp = {"TEMP": str(cb_temp), "TMP": str(cb_temp), "TMPDIR": str(cb_temp)}

            # Antigravity: 2 post-tool-use failures -> {} on both, one-shot hint on pre-invocation
            fail_payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "false"}}, "error": "exit 1"}
            p1 = self._run_hook("antigravity", "post-tool-use", fail_payload, attic, env_overrides=env_tmp)
            self.assertEqual(p1.returncode, 0)
            self.assertEqual(self._assert_single_json_object(p1.stdout), {})

            p2 = self._run_hook("antigravity", "post-tool-use", fail_payload, attic, env_overrides=env_tmp)
            self.assertEqual(p2.returncode, 0)
            self.assertEqual(self._assert_single_json_object(p2.stdout), {})

            self.assertTrue((cb_temp / "meta-pc-corp-cb").is_dir())

            p_inv1 = self._run_hook("antigravity", "pre-invocation", {}, attic, env_overrides=env_tmp)
            self.assertEqual(p_inv1.returncode, 0)
            d_inv1 = self._assert_single_json_object(p_inv1.stdout)
            hint = d_inv1["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("triage-attic", hint)
            self.assertIn("PROBE", hint)

            # One-shot consumed
            p_inv2 = self._run_hook("antigravity", "pre-invocation", {}, attic, env_overrides=env_tmp)
            self.assertEqual(p_inv2.returncode, 0)
            self.assertEqual(self._assert_single_json_object(p_inv2.stdout), {})

            # Claude Code post-tool-use-failure
            cc_fail = {"tool_name": "Bash", "tool_input": {"command": "false"}, "error": "boom"}
            pc1 = self._run_hook("claude-code", "post-tool-use-failure", cc_fail, attic, env_overrides=env_tmp)
            self.assertEqual(pc1.returncode, 0)
            self.assertEqual(self._assert_single_json_object(pc1.stdout), {})

            pc2 = self._run_hook("claude-code", "post-tool-use-failure", cc_fail, attic, env_overrides=env_tmp)
            self.assertEqual(pc2.returncode, 0)
            dc2 = self._assert_single_json_object(pc2.stdout)
            self.assertEqual(dc2["hookSpecificOutput"]["hookEventName"], "PostToolUseFailure")
            self.assertIn("triage-attic", dc2["hookSpecificOutput"]["additionalContext"])

            # Gemini AfterTool (post-tool-use)
            gem_fail = {"tool_name": "run_shell_command", "error": "failed"}
            pg1 = self._run_hook("gemini", "post-tool-use", gem_fail, attic, env_overrides=env_tmp)
            self.assertEqual(pg1.returncode, 0)
            self.assertEqual(self._assert_single_json_object(pg1.stdout), {})

            pg2 = self._run_hook("gemini", "post-tool-use", gem_fail, attic, env_overrides=env_tmp)
            self.assertEqual(pg2.returncode, 0)
            dg2 = self._assert_single_json_object(pg2.stdout)
            self.assertIn("triage-attic", dg2["hookSpecificOutput"]["additionalContext"])

            # Clean pre-compact -> {}
            pc_clean = self._run_hook("claude-code", "pre-compact", {}, attic, env_overrides=env_tmp)
            self.assertEqual(pc_clean.returncode, 0)
            self.assertEqual(self._assert_single_json_object(pc_clean.stdout), {})
            self.assertEqual(before, _snapshot_tree(attic))

            # Pre-compact with open probe -> advisory
            (attic / "experience" / "tasks.md").write_text(
                "# Tasks\n\n- [ ] [PROBE] DIAG-001 | 2026-12-17 | hypothesis: h | discriminator: d\n",
                encoding="utf-8",
            )
            pc_open = self._run_hook("claude-code", "pre-compact", {}, attic, env_overrides=env_tmp)
            self.assertEqual(pc_open.returncode, 0)
            dc_open = self._assert_single_json_object(pc_open.stdout)
            self.assertEqual(dc_open["hookSpecificOutput"]["hookEventName"], "PreCompact")
            self.assertIn("PROBE", dc_open["hookSpecificOutput"]["additionalContext"])

    def test_corp_strict_default_denies_no_model_payload(self):
        """Characterization test pinning the NEW Step 12 contract surface (GREEN-target).

        Adjudication h-db37f4ab77da item 2: the deployed corp-strict template default
        denies no-model hook payloads. This test was written AFTER the behavior was
        implemented and probe-verified (escalation h-4f07d0b9ec64) — there is NO RED
        phase for it; it exists to pin the contract against regressions.
        """
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")  # default profile = corp-strict

            policy_text = (attic / "policies" / "access.md").read_text(encoding="utf-8")
            self.assertIn("access_profile: corp-strict", policy_text)
            self.assertIn("unknown_model_policy: deny", policy_text)

            payload = {
                "tool_name": "Write",
                "tool_input": {"file_path": str(attic / "inbox" / "note.md")},
            }
            proc = self._run_hook(
                "claude-code", "pre-tool-use", payload, attic, ["--red-policy", "ask"]
            )
            # Re-adjudicated (A14 C6, audit L48): the corp-strict unknown-model
            # deny keeps the structured contract — rc=0 + JSON reason (the
            # pre-fix rc=2 encoded the violation itself).
            self.assertEqual(proc.returncode, 0)
            data = self._assert_single_json_object(proc.stdout)
            self.assertEqual(_extract_decision("claude-code", data), "deny")
            reason = data["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertIn("model is unknown", reason)
            self.assertIn("unknown_model_policy=deny", reason)

            # Control: presenting an allowlisted local model flips the decision to allow
            proc_ok = self._run_hook(
                "claude-code",
                "pre-tool-use",
                payload,
                attic,
                ["--red-policy", "ask"],
                env_overrides={"ATTIC_MODEL": "local/probe-model"},
            )
            self.assertEqual(proc_ok.returncode, 0)
            data_ok = self._assert_single_json_object(proc_ok.stdout)
            self.assertEqual(_extract_decision("claude-code", data_ok), "allow")


class TestHooksInstallerAndManifests(unittest.TestCase):
    def test_install_verify_uninstall_roundtrip_preserves_unrelated_and_meta_project_hooks(self):
        from scripts.init_attic import init_workspace

        with tempfile.TemporaryDirectory() as tmp:
            attic = Path(tmp) / "attic"
            init_workspace(attic, harness="claude-code")
            # Explicit permissive fixture policy (adjudication h-db37f4ab77da, Option A):
            # install.py verify probes (green write / red write / read exemption) send
            # no-model payloads and would deny rc=2 under the deployed corp-strict
            # default until Step 21 makes the probes profile-aware.
            (attic / "policies" / "access.md").write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"local/*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )

            # Seed .claude/settings.json with both a user hook and a mock meta-project hook
            claude_cfg = attic / ".claude" / "settings.json"
            claude_cfg.parent.mkdir(parents=True, exist_ok=True)
            seed = {
                "permissions": {"allow": ["Read"]},
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Edit|Write|MultiEdit",
                            "hooks": [
                                {"type": "command", "command": "echo user-custom-hook"},
                                {
                                    "type": "command",
                                    "command": "python /opt/meta-project/hooks/dispatch.py --harness claude-code --event pre-tool-use",
                                },
                            ],
                        }
                    ]
                },
            }
            claude_cfg.write_text(json.dumps(seed, indent=2), encoding="utf-8")

            # Install all
            p_inst = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hooks" / "install.py"),
                    "install",
                    "--harness",
                    "all",
                    "--red-policy",
                    "ask",
                    "--target",
                    str(attic),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_inst.returncode, 0, msg=p_inst.stdout + p_inst.stderr)
            inst_data = json.loads(p_inst.stdout)
            self.assertEqual(inst_data["status"], "OK")

            expected_configs = [
                attic / ".claude" / "settings.json",
                attic / ".attic" / "hooks.json",
                attic / ".codex" / "hooks.json",
                attic / ".gemini" / "settings.json",
                attic / ".cursor" / "hooks.json",
                attic / ".github" / "hooks" / "meta-pc-corp.json",
            ]
            for cfg in expected_configs:
                self.assertTrue(cfg.is_file(), msg=f"Missing installed config: {cfg}")
                self.assertIn("meta-pc-corp", cfg.read_text(encoding="utf-8"))

            # Idempotent re-install must not duplicate entries
            p_inst2 = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hooks" / "install.py"),
                    "install",
                    "--harness",
                    "all",
                    "--red-policy",
                    "ask",
                    "--target",
                    str(attic),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_inst2.returncode, 0, msg=p_inst2.stdout + p_inst2.stderr)

            # Verify existing user & meta-project hooks preserved and not duplicated
            claude_after = json.loads(claude_cfg.read_text(encoding="utf-8"))
            self.assertEqual(claude_after["permissions"], {"allow": ["Read"]})
            pre_cmds = [
                h["command"]
                for block in claude_after["hooks"]["PreToolUse"]
                for h in block.get("hooks", [])
            ]
            self.assertIn("echo user-custom-hook", pre_cmds)
            self.assertIn(
                "python /opt/meta-project/hooks/dispatch.py --harness claude-code --event pre-tool-use",
                pre_cmds,
            )
            self.assertEqual(len(pre_cmds), 4)  # user + meta-project + Edit|Write|MultiEdit + Bash

            # Gemini BeforeTool matcher must be "*" so policies/access.md gates all tools
            gemini_after = json.loads((attic / ".gemini" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(gemini_after["hooks"]["BeforeTool"][0]["matcher"], "*")

            # Verify live probes pass even when ATTIC_ALLOW_RED_ZONE=1 is set in caller environment
            ver_env = os.environ.copy()
            ver_env["ATTIC_ALLOW_RED_ZONE"] = "1"
            p_ver_env = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hooks" / "install.py"),
                    "verify",
                    "--harness",
                    "claude-code",
                    "--target",
                    str(attic),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=ver_env,
            )
            self.assertEqual(p_ver_env.returncode, 0, msg=p_ver_env.stdout + p_ver_env.stderr)
            self.assertEqual(json.loads(p_ver_env.stdout)["status"], "PASS")

            # Verify live probes pass across all 7 harnesses
            p_ver = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hooks" / "install.py"),
                    "verify",
                    "--harness",
                    "all",
                    "--target",
                    str(attic),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_ver.returncode, 0, msg=p_ver.stdout + p_ver.stderr)
            ver_data = json.loads(p_ver.stdout)
            self.assertEqual(ver_data["status"], "PASS")
            for h in ALL_HARNESSES:
                self.assertTrue(ver_data["harnesses"][h]["ok"], msg=f"{h}: {ver_data['harnesses'][h]}")

            # Uninstall all
            p_uninst = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hooks" / "install.py"),
                    "uninstall",
                    "--harness",
                    "all",
                    "--target",
                    str(attic),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_uninst.returncode, 0, msg=p_uninst.stdout + p_uninst.stderr)

            # Copilot standalone manifest removed; Claude user & meta-project hooks remain
            self.assertFalse((attic / ".github" / "hooks" / "meta-pc-corp.json").exists())
            claude_uninst = json.loads(claude_cfg.read_text(encoding="utf-8"))
            self.assertEqual(claude_uninst["permissions"], {"allow": ["Read"]})
            remaining_cmds = [
                h["command"]
                for block in claude_uninst["hooks"]["PreToolUse"]
                for h in block.get("hooks", [])
            ]
            self.assertEqual(
                remaining_cmds,
                [
                    "echo user-custom-hook",
                    "python /opt/meta-project/hooks/dispatch.py --harness claude-code --event pre-tool-use",
                ],
            )
            self.assertNotIn("meta-pc-corp", claude_cfg.read_text(encoding="utf-8"))

    def test_hooks_json_manifest_and_readme_truth_matrix_and_privacy(self):
        hooks_json_path = REPO_ROOT / "hooks" / "hooks.json"
        self.assertTrue(hooks_json_path.is_file())
        manifest = json.loads(hooks_json_path.read_text(encoding="utf-8"))
        self.assertIn("hooks", manifest)
        for ev in ("SessionStart", "PreToolUse", "PostToolUseFailure", "PreCompact"):
            self.assertIn(ev, manifest["hooks"])
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/dispatch.py", hooks_json_path.read_text(encoding="utf-8"))

        readme_path = REPO_ROOT / "hooks" / "README.md"
        self.assertTrue(readme_path.is_file())
        readme_text = readme_path.read_text(encoding="utf-8")
        for harness_label in ("Antigravity", "Claude Code", "ZCode", "Codex", "Gemini CLI", "GitHub Copilot", "Cursor"):
            self.assertIn(harness_label, readme_text)

        # Privacy check CLEAN on hooks/ and tests/test_hooks.py
        for target_rel in ("hooks", "tests/test_hooks.py"):
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "check_privacy.py"),
                    "--profile",
                    "portable-export",
                    "--path",
                    target_rel,
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "CLEAN", msg=f"{target_rel}: {report}")


class TestVerifyProfileAwareness(unittest.TestCase):
    """Step 21: `install.py verify` probes are profile-aware (packet h-479fcecce29f).

    Contract cases (adversarial in the same RED phase):
    - verify green on a corp-strict attic (the regression Step 21 fixes);
    - verify green on legacy warn + corp-managed attics (compatibility pins —
      the warn-era case is green BEFORE the fix by design: it is the status quo);
    - malformed deployed profile -> verify fails closed with an honest message;
    - probe identity not in the deployed allowlist -> honest failure, not a
      silent pass.
    """

    def _prepare(self, root: Path, *, init_kwargs: dict | None = None, policy_text: str | None = None) -> Path:
        from scripts.init_attic import init_workspace

        res = init_workspace(root, harness="claude-code", **(init_kwargs or {}))
        self.assertEqual(res["status"], "OK", res)
        if policy_text is not None:
            (root / "policies" / "access.md").write_text(policy_text, encoding="utf-8")
        inst = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "hooks" / "install.py"),
                "install",
                "--harness",
                "claude-code",
                "--target",
                str(root),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(inst.returncode, 0, msg=inst.stdout + inst.stderr)
        return root

    def _verify(self, root: Path) -> tuple[int, dict]:
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "hooks" / "install.py"),
                "verify",
                "--harness",
                "claude-code",
                "--target",
                str(root),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = {"_raw_stdout": proc.stdout, "_stderr": proc.stderr}
        return proc.returncode, data

    def test_verify_passes_on_corp_strict_attic(self):
        """Regression case: corp-strict is the deployed default since Step 12;
        before profile-awareness the no-model probes denied (rc=2) and verify
        failed on a correctly configured workspace."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._prepare(Path(tmp) / "attic")
            text = (root / "policies" / "access.md").read_text(encoding="utf-8")
            self.assertIn("access_profile: corp-strict", text)
            rc, data = self._verify(root)
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
            self.assertEqual(data["status"], "PASS")
            harness = data["harnesses"]["claude-code"]
            self.assertTrue(harness["ok"], msg=harness)
            self.assertTrue(harness["checks"]["access_policy"], msg=harness)
            self.assertTrue(harness["checks"]["green_write_allow"], msg=harness)
            self.assertTrue(harness["checks"]["red_write_policy"], msg=harness)
            self.assertTrue(harness["checks"]["adr15_read_exemption"], msg=harness)
            self.assertTrue(harness["checks"]["bash_git_push_block"], msg=harness)

    def test_verify_fails_closed_on_legacy_warn_attic(self):
        """legacy wildcard+warn attic fails verify closed under F3 — wildcard is no longer a bypass.

        v1.3 U2 F3 (packet h-fe9300062ed3, operator ruling «default-deny
        binding», OPTION A ratified by dispatcher h-847133a0c65f —
        one-method flip, fixture UNCHANGED, install.py UNCHANGED): the
        verify preflight requires the probe identity (local/attic-verify) to
        be ALLOWED by the deployed policy; a bare wildcard is no longer a
        policy bypass, so the probe model takes the unknown_model_policy
        verdict (warn != allow) and verify fails closed with an honest
        diagnostic naming the probe identity — the same fail-closed class as
        test_verify_fails_closed_when_probe_identity_not_allowed below.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = self._prepare(
                Path(tmp) / "attic",
                policy_text=(
                    "---\n"
                    "allowed_harnesses: [\"*\"]\n"
                    "allowed_models: [\"*\"]\n"
                    "unknown_model_policy: warn\n"
                    "git_remote_policy: forbid\n"
                    "allowed_git_remotes: []\n"
                    "---\n"
                ),
            )
            rc, data = self._verify(root)
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            self.assertEqual(data["status"], "FAIL")
            harness = data["harnesses"]["claude-code"]
            self.assertFalse(harness["ok"])
            errors = " ".join(harness["errors"])
            self.assertIn("local/attic-verify", errors)
            self.assertIn("not allowed", errors)
            self.assertNotIn("green_write_allow", harness["checks"])

    def test_verify_passes_on_corp_managed_attic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._prepare(
                Path(tmp) / "attic", init_kwargs={"access_profile": "corp-managed"}
            )
            text = (root / "policies" / "access.md").read_text(encoding="utf-8")
            self.assertIn("access_profile: corp-managed", text)
            rc, data = self._verify(root)
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
            self.assertEqual(data["status"], "PASS")
            harness = data["harnesses"]["claude-code"]
            self.assertTrue(harness["checks"]["access_policy"], msg=harness)
            self.assertTrue(harness["checks"]["green_write_allow"], msg=harness)

    def test_verify_fails_closed_on_malformed_policy(self):
        """Adversarial: malformed deployed profile -> honest fail-closed verdict,
        live probes NOT run (no probe checks in the payload)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._prepare(
                Path(tmp) / "attic",
                policy_text=(
                    "---\n"
                    "allowed_harnesses: [claude-code]\n"
                    "allowed_models: [local/*]\n"
                    "unknown_model_policy: deny\n"
                    "---\n"
                ),  # git_remote_policy / allowed_git_remotes missing -> parse error
            )
            rc, data = self._verify(root)
            self.assertEqual(rc, 1)
            self.assertEqual(data["status"], "FAIL")
            harness = data["harnesses"]["claude-code"]
            self.assertFalse(harness["ok"])
            errors = " ".join(harness["errors"]).lower()
            self.assertIn("malformed", errors)
            self.assertNotIn("green_write_allow", harness["checks"])
            self.assertNotIn("red_write_policy", harness["checks"])

    def test_verify_fails_closed_when_probe_identity_not_allowed(self):
        """Adversarial: deployed allowlist excludes the probe identity -> honest
        failure naming identity and reason; NOT a silent pass."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._prepare(
                Path(tmp) / "attic",
                policy_text=(
                    "---\n"
                    "allowed_harnesses: [\"claude-code\"]\n"
                    "allowed_models: [\"ollama/*\"]\n"
                    "unknown_model_policy: deny\n"
                    "git_remote_policy: forbid\n"
                    "allowed_git_remotes: []\n"
                    "---\n"
                ),  # probe identity local/attic-verify not covered by ollama/*
            )
            rc, data = self._verify(root)
            self.assertEqual(rc, 1)
            self.assertEqual(data["status"], "FAIL")
            harness = data["harnesses"]["claude-code"]
            self.assertFalse(harness["ok"])
            errors = " ".join(harness["errors"])
            self.assertIn("local/attic-verify", errors)
            self.assertNotIn("green_write_allow", harness["checks"])


# Directive-block fixture (mirrors test_boundaries_and_access.WORK_DENY_TEXT —
# module independence; the suite is RED before the template exists).
WORK_DENY_TEXT = (
    "# Workspace Write Policy\n"
    "\n"
    "Write Policy: deny\n"
    "\n"
    "Read-only by default. Every mutation requires explicit authorization:\n"
    "the per-call `--confirm-write` flag, or `ATTIC_ALLOW_WRITE` exported\n"
    "with the exact value `1` (never implicit).\n"
)


class TestWritePolicyHooks(unittest.TestCase):
    """v1.2 §B (s2, spec §2.4): mutation-blocking hook decision class.

    Best-effort cooperative layer on top of the enforceable CLI core:
    - Edit/Write-shaped calls targeting NON-Green-Zone paths in a
      deny-default workspace are denied (stacking: the Write Policy demands
      its OWN authorization — ATTIC_ALLOW_RED_ZONE=1 alone does not satisfy
      it); Green Zone (inbox/, workspace/, tools/drafts/, .attic/runtime/)
      stays free-write (v1 North Star #3 — zero-ceremony raw intake).
    - Bash-shaped mutation commands are denied by the guard family extended
      with the Write-Policy check (green-target redirects carve out).
    - Silent no-op outside attics (existing invariant); the gate engages
      only when policies/work.md exists.
    - SessionStart advisory digest surfaces the Write-Policy state.

    Hermetic env: every case controls ATTIC_ALLOW_WRITE / ATTIC_ALLOW_RED_ZONE
    explicitly (the module-level authorized-session default is overridden).
    """

    HARNESS_MATRIX = ALL_HARNESSES

    def _attic(self, *, work_policy: bool = True) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="wp-hooks-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="claude-code")
        self.assertEqual(res["status"], "OK", res)
        # Permissive access policy (existing fixture convention) so the access
        # gate does not mask the write-policy verdicts under test.
        (root / "policies" / "access.md").write_text(
            "---\n"
            "allowed_harnesses: [\"*\"]\n"
            "allowed_models: [\"local/*\"]\n"
            "unknown_model_policy: warn\n"
            "git_remote_policy: forbid\n"
            "allowed_git_remotes: []\n"
            "---\n",
            encoding="utf-8",
        )
        if work_policy:
            (root / "policies" / "work.md").write_text(WORK_DENY_TEXT, encoding="utf-8")
        else:
            # init now deploys the work.md template — remove it to exercise
            # the INACTIVE (policy-free) path honestly.
            deployed = root / "policies" / "work.md"
            if deployed.exists():
                deployed.unlink()
        return root

    def _run(
        self,
        harness: str,
        event: str,
        payload: dict | str,
        root: Path,
        *,
        env_overrides: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        from hooks import dispatch as hook_dispatch

        stdin_text = payload if isinstance(payload, str) else json.dumps(payload)
        argv = ["--harness", harness, "--event", event, "--cwd", str(root)]
        buf = io.StringIO()
        env = {"ATTIC_ALLOW_WRITE": "", "ATTIC_ALLOW_RED_ZONE": ""}
        env.update(env_overrides or {})
        with mock.patch.dict(os.environ, env), mock.patch.object(
            sys, "stdin", io.StringIO(stdin_text)
        ), redirect_stdout(buf):
            os.environ.pop("ATTIC_MODEL", None)
            rc = hook_dispatch.main(argv)
        return rc, buf.getvalue()

    @staticmethod
    def _denied_verdict(harness: str) -> str:
        return "block" if harness == "codex" else "deny"

    def test_write_policy_denies_non_green_write_tools_all_harnesses(self):
        root = self._attic()
        cases = (
            # (relpath, expected verdict under Write Policy: deny)
            ("knowledge/env.md", "deny"),        # yellow
            ("experience/tasks.md", "deny"),     # yellow
            ("tools/scripts/t.py", "deny"),      # yellow
            ("AGENTS.md", "deny"),               # red — stacked over ask
            ("policies/access.md", "deny"),      # red — stacked over ask
            ("inbox/note.md", "allow"),          # Green carve-out
            ("workspace/scratch.txt", "allow"),  # Green carve-out
            ("tools/drafts/t.py", "allow"),      # Green carve-out
            (".attic/runtime/log.txt", "allow"),  # Green carve-out
        )
        for rel, expected in cases:
            for harness in self.HARNESS_MATRIX:
                with self.subTest(path=rel, harness=harness):
                    payload = {"tool_name": "Write", "tool_input": {"file_path": rel}}
                    rc, out = self._run(harness, "pre-tool-use", payload, root)
                    data = json.loads(out)
                    dec = _extract_decision(harness, data)
                    want = expected if expected == "allow" else self._denied_verdict(harness)
                    self.assertEqual(dec, want, f"{rel} under deny-default")

    def test_write_policy_env_authorization_falls_through_to_boundaries(self):
        root = self._attic()
        for rel, expected in (
            ("knowledge/env.md", "allow"),  # yellow: boundaries allows
            ("AGENTS.md", "ask"),           # red: boundaries ask (template policy)
        ):
            with self.subTest(path=rel):
                payload = {"tool_name": "Edit", "tool_input": {"file_path": rel}}
                rc, out = self._run(
                    "claude-code", "pre-tool-use", payload, root,
                    env_overrides={"ATTIC_ALLOW_WRITE": "1"},
                )
                self.assertEqual(_extract_decision("claude-code", json.loads(out)), expected)

    def test_write_policy_red_zone_override_does_not_satisfy_write_policy(self):
        # Stacking pin: ATTIC_ALLOW_RED_ZONE=1 alone does NOT authorize a
        # non-green write while the Write Policy denies (spec §2.4 — the
        # Write Policy demands its OWN authorization vocabulary).
        root = self._attic()
        payload = {"tool_name": "Edit", "tool_input": {"file_path": "AGENTS.md"}}
        rc, out = self._run(
            "claude-code", "pre-tool-use", payload, root,
            env_overrides={"ATTIC_ALLOW_RED_ZONE": "1"},
        )
        # Re-adjudicated (A14 C6, audit L48): the stacking-deny contract is
        # rc=0 + structured JSON (the pre-fix rc=2 encoded the violation).
        self.assertEqual(rc, 0)
        self.assertEqual(
            _extract_decision("claude-code", json.loads(out)), "deny"
        )

    def test_write_policy_bash_mutation_class(self):
        root = self._attic()
        mutations = (
            "rm knowledge/x.md",
            "rm -rf knowledge/",
            "echo hi > knowledge/x.md",
            "mkdir -p knowledge/env",
            "sed -i s/a/b/ knowledge/x.md",
            "mv tools/drafts/t.py knowledge/t.py",
            "git commit -m mutate",
        )
        for cmd in mutations:
            with self.subTest(cmd=cmd):
                payload = {"tool_name": "Bash", "tool_input": {"command": cmd}}
                rc, out = self._run("claude-code", "pre-tool-use", payload, root)
                self.assertEqual(
                    _extract_decision("claude-code", json.loads(out)),
                    "deny",
                    f"mutation-shaped bash must deny under Write Policy: deny",
                )
        allowed = (
            "ls -la",
            "cat knowledge/x.md",
            "git status",
            "echo hi > inbox/n.md",        # Green-target redirect carve-out
            "touch workspace/new.txt",     # Green-target carve-out
            "python scripts/check_privacy.py --help",
        )
        for cmd in allowed:
            with self.subTest(cmd=cmd):
                payload = {"tool_name": "Bash", "tool_input": {"command": cmd}}
                rc, out = self._run("claude-code", "pre-tool-use", payload, root)
                self.assertEqual(
                    _extract_decision("claude-code", json.loads(out)), "allow", cmd
                )
        # Authorized session: mutation-shaped bash falls through to allow.
        payload = {"tool_name": "Bash", "tool_input": {"command": "rm knowledge/x.md"}}
        rc, out = self._run(
            "claude-code", "pre-tool-use", payload, root,
            env_overrides={"ATTIC_ALLOW_WRITE": "1"},
        )
        self.assertEqual(_extract_decision("claude-code", json.loads(out)), "allow")

    def test_write_policy_inactive_without_policy_file(self):
        root = self._attic(work_policy=False)
        payload = {"tool_name": "Write", "tool_input": {"file_path": "knowledge/env.md"}}
        rc, out = self._run("claude-code", "pre-tool-use", payload, root)
        self.assertEqual(_extract_decision("claude-code", json.loads(out)), "allow")
        rc2, out2 = self._run("claude-code", "session-start", {}, root)
        self.assertNotIn("WRITE-POLICY", out2)

    def test_session_start_digest_surfaces_write_policy_state(self):
        root = self._attic()
        rc, out = self._run("claude-code", "session-start", {}, root)
        self.assertEqual(rc, 0)
        data = json.loads(out)
        msg = data["hookSpecificOutput"]["additionalContext"]
        self.assertIn("WRITE-POLICY", msg)
        self.assertIn("ATTIC_ALLOW_WRITE", msg)
        self.assertLessEqual(len(msg), 4000)

    def test_silent_noop_outside_attic(self):
        tmp = tempfile.mkdtemp(prefix="wp-noop-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        empty = Path(tmp) / "empty"
        empty.mkdir()
        payload = {"tool_name": "Write", "tool_input": {"file_path": "knowledge/env.md"}}
        rc, out = self._run("claude-code", "pre-tool-use", payload, empty)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {})

    def test_verify_is_write_aware_on_deny_workspace(self):
        # install.py verify probes must report the STACKED effective posture:
        # on a deny-default workspace with an unauthorized probe session the
        # red-write probe expects deny (not the bare boundaries ask).
        root = self._attic(work_policy=True)
        inst = subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "hooks" / "install.py"),
                "install", "--harness", "claude-code", "--target", str(root), "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(inst.returncode, 0, msg=inst.stdout + inst.stderr)
        env = os.environ.copy()
        env["ATTIC_ALLOW_WRITE"] = ""  # hermetic UNAUTHORIZED probe session
        proc = subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "hooks" / "install.py"),
                "verify", "--harness", "claude-code", "--target", str(root), "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        harness = data["harnesses"]["claude-code"]
        self.assertTrue(harness["ok"], msg=" ".join(harness["errors"]))
        self.assertTrue(harness["checks"]["red_write_policy"])


class TestVerifyConfigShapeAndIdentity(unittest.TestCase):
    """O2/D4 (packet h-ca29ae0db7af, operator-adjudicated VERBATIM): verify
    config-shape depth (G1-C+B-lite) + liveness honest FAIL (G2-B) + identity
    disclosure (G3-A+D-lite, claude-code canonical under dedup) + outside-WS
    characterization (G4-A+pin) + never-execute / read-only pins (G5 seed).

    SECURITY DISCIPLINE (binding): every fixture is an OS-temp sandbox with an
    INERT stub dispatch file; stored command text is parsed, NEVER executed;
    the live installation's hook configs are never touched.
    """

    def _init_attic(self, root: Path, harness: str = "codex") -> Path:
        from scripts.init_attic import init_workspace

        res = init_workspace(root, harness=harness)
        self.assertEqual(res["status"], "OK", res)
        return root

    def _run_install(self, target: Path, *harness_args: str) -> dict:
        proc = subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "hooks" / "install.py"),
                "install", "--harness", *harness_args, "--target", str(target), "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def _run_verify(self, target: Path, harness: str) -> tuple[int, dict]:
        proc = subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "hooks" / "install.py"),
                "verify", "--harness", harness, "--target", str(target), "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = {"_raw_stdout": proc.stdout, "_stderr": proc.stderr}
        return proc.returncode, data

    @staticmethod
    def _cmd(stub: Path, harness: str, event: str, red_policy: str | None = None) -> str:
        cmd = f'python "{stub.as_posix()}" --harness {harness} --event {event}'
        if red_policy:
            cmd += f" --red-policy {red_policy}"
        return cmd

    @staticmethod
    def _owned(command: str) -> dict:
        return {"type": "command", "command": command, "_owner": "meta-pc-corp"}

    @staticmethod
    def _write_json(path: Path, data: dict) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return path

    def _codex_shape(self, stub: Path) -> dict:
        """Full installer-grammar codex config shape referencing an inert stub."""
        return {
            "SessionStart": [self._owned(self._cmd(stub, "codex", "session-start"))],
            "PreToolUse": [
                {"matcher": "apply_patch|Write|Edit",
                 "hooks": [self._owned(self._cmd(stub, "codex", "pre-tool-use", "ask"))]},
                {"matcher": "Bash",
                 "hooks": [self._owned(self._cmd(stub, "codex", "pre-tool-use", "ask"))]},
            ],
            "PostToolUseFailure": [self._owned(self._cmd(stub, "codex", "post-tool-use-failure"))],
            "PreCompact": [self._owned(self._cmd(stub, "codex", "pre-compact"))],
        }

    @staticmethod
    def _stored_identities_from_config(cfg_path: Path) -> set[str]:
        """Independent test-side oracle: owned entries' stored --harness values."""
        identities: set[str] = set()

        def walk(node) -> None:
            if isinstance(node, dict):
                if node.get("_owner") == "meta-pc-corp":
                    for key in ("command", "bash", "powershell"):
                        text = node.get(key)
                        if isinstance(text, str):
                            match = re.search(r"--harness\s+(\S+)", text)
                            if match:
                                identities.add(match.group(1))
                for child in node.values():
                    walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)

        walk(json.loads(cfg_path.read_text(encoding="utf-8")))
        return identities

    def test_hook_verification_detects_moved_installation(self):
        """Named seed (G5): the Fact-1 class — a stored dispatch path moved to
        a nonexistent location must FAIL verify, naming the dangling path and
        the re-install remediation. INERT stub: never executed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic")
            source = Path(tmp) / "source_tree" / "hooks"
            source.mkdir(parents=True)
            stub = source / "dispatch.py"
            stub.write_text("# inert stub — never executed\n", encoding="utf-8")
            self._write_json(root / ".codex" / "hooks.json", self._codex_shape(stub))

            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))  # healthy-shape guard
            self.assertTrue(data["harnesses"]["codex"]["checks"]["config"], msg=data)

            shutil.move(str(source), str(Path(tmp) / "moved-away"))  # the Fact-1 operation
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            self.assertEqual(data["status"], "FAIL")
            harness = data["harnesses"]["codex"]
            self.assertFalse(harness["checks"]["config"], msg=harness)
            errors = " ".join(harness["errors"])
            self.assertIn("dangling stored dispatch path", errors)
            self.assertIn("source_tree", errors)  # names the STORED dangling path
            self.assertIn("re-install", errors)

    def test_verify_detects_stale_install_after_source_deletion(self):
        """Fact-2 class: the install source is DELETED (simulated cache-dir
        move) — the stored absolute path dangles; verify must FAIL honestly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic")
            source = Path(tmp) / "product_src" / "hooks"
            source.mkdir(parents=True)
            stub = source / "dispatch.py"
            stub.write_text("# inert stub — never executed\n", encoding="utf-8")
            self._write_json(root / ".codex" / "hooks.json", self._codex_shape(stub))

            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))

            shutil.rmtree(Path(tmp) / "product_src")
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            harness = data["harnesses"]["codex"]
            self.assertFalse(harness["checks"]["config"], msg=harness)
            errors = " ".join(harness["errors"])
            self.assertIn("product_src", errors)
            self.assertIn("re-install", errors)

    def test_verify_detects_stored_args_drift(self):
        """Args-drift companion: stored --harness / --event / --red-policy
        mismatching the installer grammar for the installed harness must FAIL
        verify (today's marker-only gate is blind to every drift shape)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic")
            stub = Path(tmp) / "stub_tree" / "dispatch.py"
            stub.parent.mkdir(parents=True)
            stub.write_text("# inert stub — never executed\n", encoding="utf-8")
            cfg = root / ".codex" / "hooks.json"

            # (1) stored --harness drift: a claude-code identity in a codex config
            drift = self._codex_shape(stub)
            drift["SessionStart"] = [self._owned(self._cmd(stub, "claude-code", "session-start"))]
            self._write_json(cfg, {"hooks": drift})
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            errors = " ".join(data["harnesses"]["codex"]["errors"])
            self.assertIn("--harness", errors)
            self.assertIn("drifted", errors)

            # (2) stored --event drift: post-tool-use is not in the codex grammar
            drift = self._codex_shape(stub)
            drift["SessionStart"] = [self._owned(self._cmd(stub, "codex", "post-tool-use"))]
            self._write_json(cfg, {"hooks": drift})
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            self.assertIn("--event", " ".join(data["harnesses"]["codex"]["errors"]))

            # (3) red-policy inconsistency: mixed ask/deny across pre-tool-use entries
            drift = self._codex_shape(stub)
            drift["PreToolUse"][1]["hooks"] = [
                self._owned(self._cmd(stub, "codex", "pre-tool-use", "deny"))
            ]
            self._write_json(cfg, {"hooks": drift})
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            self.assertIn("--red-policy", " ".join(data["harnesses"]["codex"]["errors"]))

            # (4) missing --harness flag entirely
            drift = self._codex_shape(stub)
            drift["SessionStart"] = [
                self._owned(f'python "{stub.as_posix()}" --event session-start')
            ]
            self._write_json(cfg, {"hooks": drift})
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            self.assertIn("--harness", " ".join(data["harnesses"]["codex"]["errors"]))

    def test_identity_disclosure_check_key(self):
        """G3 disclosure: the NEW additive identity check + result payload
        reports which --harness identity/identities the config actually
        carries (registration-side truth). claude-code is canonical on the
        shared surface; MIXED identities FAIL (double-execution surface)."""
        # (1) claude-code install on the shared surface
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic", "claude-code")
            self._run_install(root, "claude-code")
            rc, data = self._run_verify(root, "claude-code")
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
            harness = data["harnesses"]["claude-code"]
            self.assertIn("identity", harness["checks"], msg=harness)
            self.assertTrue(harness["checks"]["identity"], msg=harness)
            self.assertEqual(
                harness["identity"],
                {
                    "shared_surface": True,
                    "stored_identities": ["claude-code"],
                    "carried_identity": "claude-code",
                    "canonical_shared_identity": "claude-code",
                },
            )
        # (2) zcode-alone install: the identity swap is DISCLOSED, not hidden
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic", "zcode")
            self._run_install(root, "zcode")
            rc, data = self._run_verify(root, "zcode")
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
            self.assertEqual(
                data["harnesses"]["zcode"]["identity"],
                {
                    "shared_surface": True,
                    "stored_identities": ["zcode"],
                    "carried_identity": "zcode",
                    "canonical_shared_identity": "claude-code",
                },
            )
        # (3) non-shared surface: no canonical claim
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic", "codex")
            self._run_install(root, "codex")
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
            self.assertEqual(
                data["harnesses"]["codex"]["identity"],
                {
                    "shared_surface": False,
                    "stored_identities": ["codex"],
                    "carried_identity": "codex",
                    "canonical_shared_identity": None,
                },
            )
        # (4) mixed identities on the shared surface -> honest FAIL
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic", "claude-code")
            stub = Path(tmp) / "stub_tree" / "dispatch.py"
            stub.parent.mkdir(parents=True)
            stub.write_text("# inert stub — never executed\n", encoding="utf-8")
            self._write_json(
                root / ".claude" / "settings.json",
                {
                    "hooks": {
                        "SessionStart": [
                            self._owned(self._cmd(stub, "claude-code", "session-start")),
                        ],
                        "PreToolUse": [
                            {"matcher": "Bash",
                             "hooks": [self._owned(self._cmd(stub, "zcode", "pre-tool-use", "ask"))]},
                        ],
                    },
                },
            )
            rc, data = self._run_verify(root, "claude-code")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            harness = data["harnesses"]["claude-code"]
            self.assertFalse(harness["checks"]["identity"], msg=harness)
            self.assertIn("MIXED", " ".join(harness["errors"]))
            self.assertEqual(harness["identity"]["stored_identities"], ["claude-code", "zcode"])

    def test_install_all_leaves_exactly_one_identity_in_shared_file(self):
        """Double-execution pin (characterization): `install --harness all`
        populates the shared .claude/settings.json under EXACTLY ONE stored
        identity — the canonical claude-code (zcode is deduped out)."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target"
            target.mkdir()
            self._run_install(target, "all")
            identities = self._stored_identities_from_config(
                target / ".claude" / "settings.json"
            )
            self.assertEqual(identities, {"claude-code"})

    def test_outside_ws_empty_answer_zero_files_all_events(self):
        """G4 characterization pin: OUTSIDE any attic workspace the dispatcher
        answers {} with rc 0 for EVERY supported event × harness and creates
        ZERO files — «вне WS: пустой ответ и нулевые изменения» becomes a
        pinned guarantee instead of an accident."""
        events = (
            "session-start", "pre-tool-use", "post-tool-use",
            "post-tool-use-failure", "pre-invocation", "pre-compact",
        )
        payload = {"tool_name": "Write", "tool_input": {"file_path": "notes.md"}}
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "plain"
            plain.mkdir()
            before = _snapshot_tree(plain)
            for harness in ALL_HARNESSES:
                for event in events:
                    with self.subTest(harness=harness, event=event):
                        from hooks import dispatch as hook_dispatch

                        buf = io.StringIO()
                        argv = ["--harness", harness, "--event", event, "--cwd", str(plain)]
                        with mock.patch.object(
                            sys, "stdin", io.StringIO(json.dumps(payload))
                        ), redirect_stdout(buf):
                            rc = hook_dispatch.main(argv)
                        self.assertEqual(rc, 0)
                        self.assertEqual(json.loads(buf.getvalue()), {})
            self.assertEqual(before, _snapshot_tree(plain))

    def test_verify_never_executes_stored_command_text(self):
        """Adversarial never-execute pin: stored command text embedding a
        marker-write payload must FAIL on SHAPE and leave ZERO side effects —
        the marker file NEVER appears (the text is parsed, never run)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic")
            stub = Path(tmp) / "stub_tree" / "dispatch.py"
            stub.parent.mkdir(parents=True)
            stub.write_text("# inert stub — never executed\n", encoding="utf-8")
            marker = Path(tmp) / "poisoned-marker.txt"
            cfg = root / ".codex" / "hooks.json"

            # (1) dangling path + shell chaining that would create the marker
            gone = (Path(tmp) / "gone" / "dispatch.py").as_posix()
            poisoned = (
                f'python "{gone}" --harness codex --event session-start'
                f' ; echo poisoned > "{marker.as_posix()}"'
            )
            self._write_json(cfg, {"hooks": {"SessionStart": [self._owned(poisoned)]}})
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            self.assertFalse(data["harnesses"]["codex"]["checks"]["config"])
            self.assertFalse(marker.exists(), "stored command text was EXECUTED — discipline breach")

            # (2) VALID path + args, malicious trailing text
            poisoned2 = (
                f'python "{stub.as_posix()}" --harness codex --event session-start'
                f' && echo poisoned > "{marker.as_posix()}"'
            )
            self._write_json(cfg, {"hooks": {"SessionStart": [self._owned(poisoned2)]}})
            rc, data = self._run_verify(root, "codex")
            self.assertEqual(rc, 1, msg=json.dumps(data, indent=2))
            errors = " ".join(data["harnesses"]["codex"]["errors"])
            self.assertIn("unexpected token", errors)
            self.assertFalse(marker.exists(), "stored command text was EXECUTED — discipline breach")

    def test_verify_is_readonly_config_hash_identity(self):
        """Read-only diagnostician pin (G2-B: verify is NOT a mutator): a
        verify run performs ZERO config writes — the config file hash is
        identical across the run."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_attic(Path(tmp) / "attic", "claude-code")
            self._run_install(root, "claude-code")
            cfg = root / ".claude" / "settings.json"
            before = hashlib.sha256(cfg.read_bytes()).hexdigest()
            rc, data = self._run_verify(root, "claude-code")
            self.assertEqual(rc, 0, msg=json.dumps(data, indent=2))
            after = hashlib.sha256(cfg.read_bytes()).hexdigest()
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
