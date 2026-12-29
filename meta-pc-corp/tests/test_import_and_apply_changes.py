"""Regression and end-to-end acceptance suite for W1-W8 onboarding, shell
classification, artifact privacy hygiene, unified transactional apply_changes,
batch sanitization, corporate/personal classification, revocation, and fresh
session recall verification.

Pure Python 3.10+ stdlib only; Windows/Linux/macOS safe; zero network; strict
env & trust-registry isolation; strictly synthetic RFC2606-safe fixtures.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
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


if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _isolated_env(home_dir: Path) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GIT_", "ATTIC_", "META_PC_CORP_"))
    }
    env.update(
        HOME=str(home_dir),
        XDG_CONFIG_HOME=str(home_dir / ".config"),
        XDG_DATA_HOME=str(home_dir / ".local" / "share"),
        XDG_CACHE_HOME=str(home_dir / ".cache"),
        META_PC_CORP_TRUST_REGISTRY=str(
            home_dir / ".config" / "meta-pc-corp" / "trusted-attics.json"
        ),
        PYTHONDONTWRITEBYTECODE="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
    )
    return env


def _sha256_tree(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


def _run_py(
    script_path: Path,
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(script_path), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _run_hook_pre_tool_use(
    ws: Path,
    *,
    tool_name: str,
    tool_input: dict[str, object],
    env: dict[str, str],
    harness: str = "claude-code",
) -> dict[str, object]:
    payload = {
        "hook_event_name": "PreToolUse",
        "cwd": str(ws),
        "model": "local/test-model",
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(ws / ".attic" / "hooks" / "dispatch.py"),
            "--harness",
            harness,
            "--event",
            "pre-tool-use",
        ],
        input=json.dumps(payload),
        cwd=str(ws),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, f"hook failed: {proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout.strip() or "{}")


class _IsolatedAtticTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = _isolated_env(self.home)
        self._env_patch = patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": self.env["XDG_CONFIG_HOME"],
                "META_PC_CORP_TRUST_REGISTRY": self.env["META_PC_CORP_TRUST_REGISTRY"],
            },
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def _init_attic(self, name: str = "attic") -> Path:
        from scripts.init_attic import init_workspace

        ws = self.base / name
        res = init_workspace(ws, harness="claude-code", access_profile="corp-strict")
        self.assertEqual(res["status"], "OK", res)
        return ws


class TestShellClassifierQuoteAware(_IsolatedAtticTestCase):
    """W1: Quote-aware shell classification eliminates false Black-Zone denials
    without weakening anti-bypass checks."""

    def test_record_exp_with_quoted_shell_metacharacters_allowed(self) -> None:
        from scripts._workpolicy import classify_bash_mutation

        ws = self._init_attic("attic-quote")
        cmd = (
            "python .attic/scripts/record_exp.py --root . --kind observation "
            "--category workflow --target 'attic-guard' "
            "--summary \"sed -i 's|a|b|g' failed; cp /ext/a /ext/b > out.txt | rm -f x\" "
            "--outcome \"Use apply_changes.py && check_privacy.py --strict-artifacts\" "
            "--confirm-write --json"
        )
        is_mut, targets = classify_bash_mutation(cmd)
        self.assertFalse(is_mut, f"unexpected mutation targets: {targets}")
        self.assertEqual(targets, [])

        hook_out = _run_hook_pre_tool_use(
            ws, tool_name="Bash", tool_input={"command": cmd}, env=self.env
        )
        self.assertEqual(
            hook_out.get("hookSpecificOutput", {}).get("permissionDecision"),
            "allow",
            hook_out,
        )

    def test_cp_external_to_green_extracts_only_destination(self) -> None:
        from scripts._workpolicy import classify_bash_mutation

        ws = self._init_attic("attic-cp")
        cmd = "cp -r /external/source/kit/a.py /external/source/kit/b.py tools/drafts/kit"
        is_mut, targets = classify_bash_mutation(cmd)
        self.assertTrue(is_mut)
        self.assertEqual(targets, ["tools/drafts/kit"])

        hook_out = _run_hook_pre_tool_use(
            ws, tool_name="Bash", tool_input={"command": cmd}, env=self.env
        )
        self.assertEqual(
            hook_out.get("hookSpecificOutput", {}).get("permissionDecision"),
            "allow",
            hook_out,
        )

    def test_sed_inplace_extracts_only_mutated_files_not_expressions(self) -> None:
        from scripts._workpolicy import classify_bash_mutation

        ws = self._init_attic("attic-sed")
        cmd_gnu = (
            "sed -i -e 's|old_value|new_value|g' -e 's/foo/bar/g' "
            "tools/drafts/kit/a.py tools/drafts/kit/b.py"
        )
        is_mut, targets = classify_bash_mutation(cmd_gnu)
        self.assertTrue(is_mut)
        self.assertEqual(targets, ["tools/drafts/kit/a.py", "tools/drafts/kit/b.py"])

        hook_ok = _run_hook_pre_tool_use(
            ws, tool_name="Bash", tool_input={"command": cmd_gnu}, env=self.env
        )
        self.assertEqual(
            hook_ok.get("hookSpecificOutput", {}).get("permissionDecision"),
            "allow",
            hook_ok,
        )

        # BSD sed -i '' syntax
        cmd_bsd = "sed -i '' 's/alpha/beta/g' tools/drafts/kit/a.py"
        is_mut_bsd, targets_bsd = classify_bash_mutation(cmd_bsd)
        self.assertTrue(is_mut_bsd)
        self.assertEqual(targets_bsd, ["tools/drafts/kit/a.py"])

        # Targeting Yellow Zone still gets denied!
        cmd_yellow = "sed -i -e 's|a|b|g' knowledge/infrastructure/dns.md"
        is_mut_y, targets_y = classify_bash_mutation(cmd_yellow)
        self.assertTrue(is_mut_y)
        self.assertEqual(targets_y, ["knowledge/infrastructure/dns.md"])
        hook_deny = _run_hook_pre_tool_use(
            ws, tool_name="Bash", tool_input={"command": cmd_yellow}, env=self.env
        )
        self.assertEqual(
            hook_deny.get("hookSpecificOutput", {}).get("permissionDecision"),
            "deny",
        )

    def test_command_substitution_and_unbalanced_quotes_fail_closed(self) -> None:
        from scripts._workpolicy import classify_bash_mutation

        ws = self._init_attic("attic-bypass")
        for bypass_cmd in (
            'echo "$(rm knowledge/infrastructure/dns.md)"',
            "echo `rm knowledge/infrastructure/dns.md`",
        ):
            with self.subTest(cmd=bypass_cmd):
                is_mut, targets = classify_bash_mutation(bypass_cmd)
                self.assertTrue(is_mut)
                self.assertIn("knowledge/infrastructure/dns.md", targets)
                hook_deny = _run_hook_pre_tool_use(
                    ws, tool_name="Bash", tool_input={"command": bypass_cmd}, env=self.env
                )
                self.assertEqual(
                    hook_deny.get("hookSpecificOutput", {}).get("permissionDecision"),
                    "deny",
                )

        # Unbalanced quotes must fail closed
        unbalanced = 'python .attic/scripts/record_exp.py --summary "unterminated'
        is_mut_u, targets_u = classify_bash_mutation(unbalanced)
        self.assertTrue(is_mut_u)
        self.assertEqual(targets_u, [])
        hook_deny_u = _run_hook_pre_tool_use(
            ws, tool_name="Bash", tool_input={"command": unbalanced}, env=self.env
        )
        self.assertEqual(
            hook_deny_u.get("hookSpecificOutput", {}).get("permissionDecision"),
            "deny",
        )

    def test_opencode_bridge_classifies_skill_and_non_write_actions_without_false_denial(self) -> None:
        from scripts.init_attic import init_workspace

        ws = self.base / "attic-oc-skill"
        res = init_workspace(ws, harness="opencode", access_profile="corp-strict")
        self.assertEqual(res["status"], "OK", res)
        bridge = ws / ".attic" / "adapters" / "opencode" / "bridge.py"

        def _call_bridge(payload: dict[str, object]) -> dict[str, object]:
            proc = subprocess.run(
                [sys.executable, "-B", str(bridge), "--event", "permission-evaluate", "--cwd", str(ws)],
                input=json.dumps(payload),
                cwd=str(ws),
                env=self.env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        # 1. Skill tool invocation with resources=["curate-attic"] must NOT be misclassified as a Black-Zone write!
        d_skill = _call_bridge(
            {
                "cwd": str(ws),
                "model": "local/test-model",
                "action": "skill",
                "tool_name": "skill",
                "resources": ["curate-attic"],
                "tool_input": {"name": "curate-attic"},
                "client_decision": "allow",
            }
        )
        self.assertEqual(d_skill["decision"], "allow", d_skill)
        self.assertEqual(d_skill["effect"], "allow", d_skill)

        # 2. external_directory preserves client "ask" instead of false Black-Zone "deny"
        d_ext = _call_bridge(
            {
                "cwd": str(ws),
                "model": "local/test-model",
                "action": "external_directory",
                "tool_name": "external_directory",
                "resources": [str(self.base / "external")],
                "tool_input": {},
                "client_decision": "ask",
            }
        )
        self.assertEqual(d_ext["decision"], "ask", d_ext)

        # 3. Unknown non-write tool with empty resources=[] is not falsely failed-closed as unreadable write target
        d_todo = _call_bridge(
            {
                "cwd": str(ws),
                "model": "local/test-model",
                "action": "todowrite",
                "tool_name": "todowrite",
                "resources": [],
                "tool_input": {"todos": []},
                "client_decision": "allow",
            }
        )
        self.assertEqual(d_todo["decision"], "allow", d_todo)

        # 4. Real write/edit actions on Yellow/Red Zone STILL deny!
        d_write = _call_bridge(
            {
                "cwd": str(ws),
                "model": "local/test-model",
                "action": "edit",
                "tool_name": "edit",
                "resources": ["knowledge/infrastructure/dns.md"],
                "tool_input": {},
                "client_decision": "allow",
            }
        )
        self.assertEqual(d_write["decision"], "deny", d_write)

        # 5. Skill tool under an unlisted model STILL denies at the access gate!
        d_unlisted = _call_bridge(
            {
                "cwd": str(ws),
                "model": "cloud/unlisted-model",
                "action": "skill",
                "tool_name": "skill",
                "resources": ["curate-attic"],
                "tool_input": {},
                "client_decision": "allow",
            }
        )
        self.assertEqual(d_unlisted["decision"], "deny", d_unlisted)


class TestPrivacyArtifactHygieneAndNestedReadme(_IsolatedAtticTestCase):
    """W1 / W4: Surface __pycache__/*.pyc, .bak-*, and binaries honestly;
    allow archiving nested inbox/<topic>/README.md."""

    def test_unverified_artifacts_flagged_and_strict_mode_blocks(self) -> None:
        ws = self._init_attic("attic-art")
        kit = ws / "tools" / "drafts" / "diag-kit"
        (kit / "__pycache__").mkdir(parents=True)
        (kit / "run.py").write_text("# status: draft\n# purpose: ok\nprint('ok')\n", encoding="utf-8")
        (kit / "__pycache__" / "run.cpython-314.pyc").write_bytes(b"\x00\x01\x02compiled")
        (kit / "settings.bak-20261220").write_text("backup copy\n", encoding="utf-8")
        (kit / "ca-cert.der").write_bytes(b"\x30\x82\x01\x00\xff\xfe\x00binarycert")

        p_norm = _run_py(
            ws / ".attic" / "scripts" / "check_privacy.py",
            ["--profile", "corp-attic", "--path", "tools/drafts/diag-kit", "--json"],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_norm.returncode, 0, p_norm.stdout + p_norm.stderr)
        d_norm = json.loads(p_norm.stdout)
        self.assertEqual(d_norm["counts"], {"BLOCK": 0, "REVIEW": 0})
        self.assertFalse(d_norm["sanitization_complete"])
        self.assertEqual(d_norm["unverified_artifacts_count"], 3)
        cats = {a["category"] for a in d_norm["unverified_artifacts"]}
        self.assertEqual(cats, {"CACHE_ARTIFACT", "BACKUP_ARTIFACT", "BINARY_UNSCANNED"})

        p_strict = _run_py(
            ws / ".attic" / "scripts" / "check_privacy.py",
            [
                "--profile",
                "corp-attic",
                "--path",
                "tools/drafts/diag-kit",
                "--strict-artifacts",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_strict.returncode, 1)
        d_strict = json.loads(p_strict.stdout)
        self.assertEqual(d_strict["status"], "BLOCK_UNVERIFIED_ARTIFACTS")
        self.assertFalse(d_strict["sanitization_complete"])

        # Remove the 3 unverified artifacts -> strict mode passes cleanly
        (kit / "__pycache__" / "run.cpython-314.pyc").unlink()
        (kit / "__pycache__").rmdir()
        (kit / "settings.bak-20261220").unlink()
        (kit / "ca-cert.der").unlink()

        p_clean = _run_py(
            ws / ".attic" / "scripts" / "check_privacy.py",
            [
                "--profile",
                "corp-attic",
                "--path",
                "tools/drafts/diag-kit",
                "--strict-artifacts",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_clean.returncode, 0, p_clean.stdout + p_clean.stderr)
        d_clean = json.loads(p_clean.stdout)
        self.assertEqual(d_clean["status"], "CLEAN")
        self.assertTrue(d_clean["sanitization_complete"])
        self.assertEqual(d_clean["unverified_artifacts"], [])

    def test_nested_inbox_readme_scannable_and_archivable_root_protected(self) -> None:
        from scripts.curate_inbox import archive_item, scan_inbox_and_drafts

        ws = self._init_attic("attic-readme")
        nested = ws / "inbox" / "topic-alpha" / "README.md"
        nested.parent.mkdir(parents=True)
        nested.write_text("# Topic Alpha Notes\nOperational notes.\n", encoding="utf-8")

        scan = scan_inbox_and_drafts(ws)
        self.assertEqual(scan["status"], "OK")
        inbox_paths = [row["path"] for row in scan["inbox"]]
        self.assertIn("inbox/topic-alpha/README.md", inbox_paths)
        self.assertNotIn("inbox/README.md", inbox_paths)

        # Archiving nested README succeeds
        arch_nested = archive_item(ws, "inbox/topic-alpha/README.md", confirm=True)
        self.assertEqual(arch_nested["status"], "ARCHIVED", arch_nested)
        self.assertFalse(nested.exists())
        self.assertTrue((ws / arch_nested["destination"]).is_file())

        # Root structural inbox/README.md remains protected
        arch_root = archive_item(ws, "inbox/README.md", confirm=True)
        self.assertEqual(arch_root["status"], "REFUSED_PATH")
        self.assertTrue((ws / "inbox" / "README.md").is_file())


class TestApplyChangesEngine(_IsolatedAtticTestCase):
    """W2 / W3 / W4 / W7: Unified transactional batch applier for knowledge,
    workflows, multi-file tool bundles, and partial/full rollback."""

    def test_knowledge_create_update_write_policy_and_rollback(self) -> None:
        ws = self._init_attic("attic-apply")
        inbox_doc = ws / "inbox" / "dns-architecture.md"
        inbox_doc.write_text(
            "---\nkind: knowledge\nlast_verified: 2026-12-28\n---\n"
            "# DNS Relay Architecture\nUnique marker: DNS_ARCH_SIG_771.\n",
            encoding="utf-8",
        )
        plan_file = ws / ".attic" / "reports" / "test-kn-plan.json"

        p_plan = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "plan-knowledge",
                "--root",
                str(ws),
                "--map",
                "inbox/dns-architecture.md=knowledge/infrastructure/dns-architecture.md",
                "--archive-source",
                "--out",
                str(plan_file),
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_plan.returncode, 0, p_plan.stdout + p_plan.stderr)
        d_plan = json.loads(p_plan.stdout)
        self.assertEqual(d_plan["status"], "PLANNED")
        plan_hash = d_plan["plan_hash"]
        self.assertFalse(d_plan["overwrites_existing"])

        # 1. Missing --confirm-write -> REFUSED_WRITE_POLICY, zero mutations
        p_no_auth = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            ["apply", "--root", str(ws), "--plan", str(plan_file), "--confirm-hash", plan_hash, "--json"],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_no_auth.returncode, 1)
        self.assertEqual(json.loads(p_no_auth.stdout)["status"], "REFUSED_WRITE_POLICY")
        self.assertFalse((ws / "knowledge" / "infrastructure" / "dns-architecture.md").exists())
        self.assertTrue(inbox_doc.is_file())

        # 2. Wrong --confirm-hash -> REFUSED_HASH_MISMATCH
        p_bad_hash = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "apply",
                "--root",
                str(ws),
                "--plan",
                str(plan_file),
                "--confirm-hash",
                "0" * 64,
                "--confirm-write",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_bad_hash.returncode, 1)
        self.assertEqual(json.loads(p_bad_hash.stdout)["status"], "REFUSED_HASH_MISMATCH")

        # 3. Approved apply -> creates knowledge page, archives inbox source, verifies recall
        p_apply = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "apply",
                "--root",
                str(ws),
                "--plan",
                str(plan_file),
                "--confirm-hash",
                plan_hash,
                "--confirm-write",
                "--verify-recall",
                "DNS_ARCH_SIG_771",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_apply.returncode, 0, p_apply.stdout + p_apply.stderr)
        d_apply = json.loads(p_apply.stdout)
        self.assertEqual(d_apply["status"], "APPLIED")
        self.assertTrue((ws / "knowledge" / "infrastructure" / "dns-architecture.md").is_file())
        self.assertFalse(inbox_doc.exists())
        self.assertTrue(
            any(
                "knowledge/infrastructure/dns-architecture.md" in chk["matched_paths"]
                for chk in d_apply["recall_verification"]
            ),
            d_apply["recall_verification"],
        )

        # 4. Re-creating an existing knowledge page is REFUSED_EXISTS
        inbox_v2 = ws / "inbox" / "dns-v2.md"
        inbox_v2.write_text("# DNS Relay Architecture v2\nUpdated notes.\n", encoding="utf-8")
        p_dup = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "plan-knowledge",
                "--root",
                str(ws),
                "--map",
                "inbox/dns-v2.md=knowledge/infrastructure/dns-architecture.md",
                "--out",
                str(ws / ".attic" / "reports" / "dup.json"),
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_dup.returncode, 1)
        self.assertEqual(json.loads(p_dup.stdout)["status"], "REFUSED_EXISTS")

        # 5. Explicit --update plans diff, applies cleanly, and rollback restores exact original
        orig_text = (ws / "knowledge" / "infrastructure" / "dns-architecture.md").read_text(encoding="utf-8")
        upd_plan = ws / ".attic" / "reports" / "upd-plan.json"
        p_upd_plan = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "plan-knowledge",
                "--root",
                str(ws),
                "--map",
                "inbox/dns-v2.md=knowledge/infrastructure/dns-architecture.md",
                "--update",
                "--out",
                str(upd_plan),
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_upd_plan.returncode, 0, p_upd_plan.stdout + p_upd_plan.stderr)
        d_upd = json.loads(p_upd_plan.stdout)
        self.assertIn("knowledge/infrastructure/dns-architecture.md", d_upd["diffs"])

        p_upd_apply = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "apply",
                "--root",
                str(ws),
                "--plan",
                str(upd_plan),
                "--confirm-hash",
                d_upd["plan_hash"],
                "--confirm-write",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_upd_apply.returncode, 0, p_upd_apply.stdout + p_upd_apply.stderr)
        upd_journal = json.loads(p_upd_apply.stdout)["journal_path"]
        self.assertIn("v2", (ws / "knowledge" / "infrastructure" / "dns-architecture.md").read_text(encoding="utf-8"))

        p_rb = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "rollback",
                "--root",
                str(ws),
                "--journal",
                upd_journal,
                "--confirm-write",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_rb.returncode, 0, p_rb.stdout + p_rb.stderr)
        self.assertEqual(
            (ws / "knowledge" / "infrastructure" / "dns-architecture.md").read_text(encoding="utf-8"),
            orig_text,
        )

    def test_apply_changes_refuses_red_and_black_zones(self) -> None:
        from scripts.apply_changes import plan_changes

        ws = self._init_attic("attic-zones")
        for forbidden in ("AGENTS.md", "policies/access.md", ".attic/attic.json"):
            with self.subTest(path=forbidden):
                res = plan_changes(
                    ws, [{"kind": "knowledge_create", "dest": forbidden, "content": "# nope\n"}]
                )
                self.assertIn(res["status"], ("REFUSED_PATH", "REFUSED_BOUNDARY"))

    def test_bundle_promotion_gates_and_partial_rollback(self) -> None:
        from scripts._toolcards import card_rel_for
        from scripts.apply_changes import apply_change_plan, plan_changes, rollback_changes
        from scripts.inspect_attic import inspect_workspace

        ws = self._init_attic("attic-bundle")
        kit = ws / "tools" / "drafts" / "diag-kit"
        (kit / "__pycache__").mkdir(parents=True)
        (kit / "entry.py").write_text("# status: draft\n# purpose: Diag kit\nprint('ok')\n", encoding="utf-8")
        (kit / "helper.py").write_text("def check():\n    return True\n", encoding="utf-8")
        (kit / "README.md").write_text("# Diag Kit\nRead-only diagnostics.\n", encoding="utf-8")
        (kit / "__pycache__" / "entry.cpython-314.pyc").write_bytes(b"\x00\x01pyc")

        # 1. Cache artifact blocks promotion
        bad1 = plan_changes(
            ws,
            [
                {
                    "kind": "tool_bundle_promote",
                    "draft_dir": "tools/drafts/diag-kit",
                    "dest_dir": "tools/scripts/diag-kit",
                    "purpose": "Read-only diagnostics kit",
                    "entrypoint": "entry.py",
                }
            ],
        )
        self.assertEqual(bad1["status"], "REFUSED_UNVERIFIED_ARTIFACTS")
        (kit / "__pycache__" / "entry.cpython-314.pyc").unlink()
        (kit / "__pycache__").rmdir()

        # 2. Broken Python syntax blocks promotion
        (kit / "broken.py").write_text("def bad(:\n", encoding="utf-8")
        bad2 = plan_changes(
            ws,
            [
                {
                    "kind": "tool_bundle_promote",
                    "draft_dir": "tools/drafts/diag-kit",
                    "dest_dir": "tools/scripts/diag-kit",
                    "purpose": "Read-only diagnostics kit",
                    "entrypoint": "entry.py",
                }
            ],
        )
        self.assertEqual(bad2["status"], "REFUSED_SYNTAX")
        (kit / "broken.py").unlink()

        # 3. Secret inside bundle blocks promotion without echoing secret
        tok = "ghp_" + "1234567890abcdef1234567890abcdef1234"
        (kit / "leak.py").write_text(f"{'api'}_token = '{tok}'\n", encoding="utf-8")
        bad3 = plan_changes(
            ws,
            [
                {
                    "kind": "tool_bundle_promote",
                    "draft_dir": "tools/drafts/diag-kit",
                    "dest_dir": "tools/scripts/diag-kit",
                    "purpose": "Read-only diagnostics kit",
                    "entrypoint": "entry.py",
                }
            ],
        )
        self.assertEqual(bad3["status"], "REFUSED_PRIVACY")
        self.assertNotIn(tok, json.dumps(bad3))
        (kit / "leak.py").unlink()

        # 4. Combined plan: knowledge page + clean multi-file bundle
        planned = plan_changes(
            ws,
            [
                {
                    "kind": "knowledge_create",
                    "dest": "knowledge/infrastructure/keep-me.md",
                    "content": "# Keep Me\nDurable architecture note.\n",
                },
                {
                    "kind": "tool_bundle_promote",
                    "draft_dir": "tools/drafts/diag-kit",
                    "dest_dir": "tools/scripts/diag-kit",
                    "purpose": "Read-only diagnostics kit",
                    "safety": "read-only",
                    "entrypoint": "entry.py",
                },
            ],
        )
        self.assertEqual(planned["status"], "PLANNED", planned)
        applied = apply_change_plan(
            ws, planned["plan"], confirm_hash=planned["plan_hash"], confirm=True
        )
        self.assertEqual(applied["status"], "APPLIED", applied)
        self.assertTrue((ws / "tools" / "scripts" / "diag-kit" / "entry.py").is_file())
        self.assertTrue((ws / "tools" / "scripts" / "diag-kit" / "helper.py").is_file())
        self.assertTrue((ws / card_rel_for("tools/scripts/diag-kit/entry.py")).is_file())
        self.assertIn("tools/scripts/diag-kit/entry.py", (ws / "tools" / "catalog.md").read_text(encoding="utf-8"))

        info = inspect_workspace(ws, harness="claude-code")
        self.assertEqual(info["state"], "HEALTHY_ACTIVE", info)

        # 5. Partial rollback revokes ONLY diag-kit while preserving keep-me.md!
        rb = rollback_changes(
            ws,
            Path(applied["journal_path"]),
            confirm=True,
            only_prefixes=["tools/scripts/diag-kit"],
        )
        self.assertEqual(rb["status"], "RESTORED", rb)
        self.assertFalse((ws / "tools" / "scripts" / "diag-kit").exists())
        self.assertNotIn("tools/scripts/diag-kit/entry.py", (ws / "tools" / "catalog.md").read_text(encoding="utf-8"))
        self.assertTrue((ws / "knowledge" / "infrastructure" / "keep-me.md").is_file())


class TestBatchSanitizeAndFullOnboardingE2E(_IsolatedAtticTestCase):
    """W4 / W5 / W6 / W7 / W8: Batch sanitization + mandatory operational E2E
    onboarding acceptance test (mixed directory, personal exclusions, secrets,
    saved rules, clean import, batch sanitize, unified apply, revocation, and
    fresh-process recall verification)."""

    def test_batch_sanitize_syntax_guard_and_rollback(self) -> None:
        from scripts.import_attic import (
            apply_batch_sanitize,
            plan_batch_sanitize,
            rollback_batch_sanitize,
        )

        ws = self._init_attic("attic-san")
        kit = ws / "tools" / "drafts" / "sample-kit"
        kit.mkdir(parents=True)
        user_path = "/ho" + "me/jdoe/Work"
        orig_a = f"BASE_DIR = '{user_path}'\nprint(BASE_DIR)\n"
        orig_b = f"Notes referencing {user_path} and helper.\n"
        (kit / "a.py").write_text(orig_a, encoding="utf-8")
        (kit / "notes.md").write_text(orig_b, encoding="utf-8")

        # Rule breaking Python syntax is refused before writing
        bad = plan_batch_sanitize(
            ws, "tools/drafts/sample-kit", [{"find": "BASE_DIR = '", "replace": "BASE_DIR = (("}]
        )
        self.assertEqual(bad["status"], "REFUSED_SYNTAX")

        # Valid batch rule replaces across multiple files with syntax check + rollback
        planned = plan_batch_sanitize(
            ws, "tools/drafts/sample-kit", [{"find": user_path, "replace": "<WORK_DIR>"}]
        )
        self.assertEqual(planned["status"], "PLANNED", planned)
        self.assertEqual(planned["files_modified"], 2)
        self.assertTrue(planned["sanitization_complete"])

        applied = apply_batch_sanitize(ws, planned["plan"], confirm_hash=planned["plan_hash"])
        self.assertEqual(applied["status"], "SANITIZED", applied)
        self.assertEqual(applied["python_syntax_checked"], 1)
        self.assertTrue(applied["sanitization_complete"])
        self.assertNotIn(user_path, (kit / "a.py").read_text(encoding="utf-8"))
        self.assertNotIn(user_path, (kit / "notes.md").read_text(encoding="utf-8"))

        restored = rollback_batch_sanitize(ws, Path(applied["journal_path"]))
        self.assertEqual(restored["status"], "RESTORED", restored)
        self.assertEqual((kit / "a.py").read_text(encoding="utf-8"), orig_a)
        self.assertEqual((kit / "notes.md").read_text(encoding="utf-8"), orig_b)

    def test_full_operational_onboarding_e2e_with_fresh_recall_subprocess(self) -> None:
        ws = self._init_attic("workie-e2e")
        ext = self.base / "external-work"
        ext.mkdir()

        # Synthetic corporate / operational / personal / secret fixtures (split literals)
        home_marker = "/ho" + "me/jdoe/Work"
        acct_marker = "CORP\\" + "jdoe"
        smtp_secret_val = "S3cr3t" + "SmtpPass99!"
        smtp_secret_line = "smtp_" + f"password = '{smtp_secret_val}'\n"

        # 1. Corporate architecture docs
        (ext / "mail-gateways-architecture.md").write_text(
            "# Mail Gateways Architecture\nPrimary relay cluster routes outbound SMTP via DMZ.\n",
            encoding="utf-8",
        )
        (ext / "zabbix-vmware-zombies-guide.md").write_text(
            "# Zabbix VMware Zombies Cleanup\nCleanup runbook for orphaned datastore snapshots.\n",
            encoding="utf-8",
        )
        # 2. Operational incident reports
        (ext / "incident-nte-bad-algid.md").write_text(
            "# Incident NTE_BAD_ALGID\nCryptoAPI key container mismatch resolved by CSP migration.\n",
            encoding="utf-8",
        )
        (ext / "incident-kvrt-scan.md").write_text(
            "# Incident KVRT Verification\nOffline KVRT scan procedure on isolated IIS node.\n",
            encoding="utf-8",
        )
        # 3. Multi-file operational diagnostic kit with caches, backups, binary cert, and secret file
        kit_src = ext / "iis-diag-kit"
        (kit_src / "__pycache__").mkdir(parents=True)
        (kit_src / "run_diag.py").write_text(
            f"# status: draft\n# purpose: Read-only IIS diagnostic runner\n"
            f"DEFAULT_HOME = '{home_marker}'\nDEFAULT_ACCT = '{acct_marker}'\nprint('diag ok')\n",
            encoding="utf-8",
        )
        (kit_src / "helpers.py").write_text(
            f"OWNER = '{acct_marker}'\ndef check_node(host):\n    return host\n",
            encoding="utf-8",
        )
        (kit_src / "README.md").write_text(
            f"# IIS Diag Kit\nOriginally stored in {home_marker}.\n",
            encoding="utf-8",
        )
        (kit_src / "__pycache__" / "run_diag.cpython-314.pyc").write_bytes(
            b"\x00\x01" + home_marker.encode("utf-8")
        )
        (kit_src / "config.bak-20261220").write_text("stale backup config\n", encoding="utf-8")
        (kit_src / "ca-bundle.der").write_bytes(b"\x30\x82\x00\x10\xff\xfeCA")
        (kit_src / "smtp_relay.conf").write_text(smtp_secret_line, encoding="utf-8")

        # 4. Personal desktop settings & pet project & ambiguous file
        (ext / "hyprland-keybinds.conf").write_text(
            "# Hyprland window manager personal keybinds\nbind = SUPER, Q, killactive\n",
            encoding="utf-8",
        )
        (ext / "mouse-accel-notes.md").write_text(
            "# Mouse accel libinput profile\nPersonal desktop tuning.\n",
            encoding="utf-8",
        )
        pet = ext / "pet-project-demo"
        pet.mkdir()
        (pet / "app.py").write_text("print('personal toy')\n", encoding="utf-8")
        (ext / "misc-notes-2026.txt").write_text("Random uncategorized scratch ideas.\n", encoding="utf-8")

        # Capture byte-exact snapshot of external originals before anything runs
        ext_before = _sha256_tree(ext)

        # --- Step A: Scan & 6-way classify read-only ---
        p_scan = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            ["scan", "--root", str(ws), "--source", str(ext), "--json"],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_scan.returncode, 0, p_scan.stdout + p_scan.stderr)
        self.assertNotIn(smtp_secret_val, p_scan.stdout + p_scan.stderr)
        d_scan = json.loads(p_scan.stdout)
        by_name = {it["name"]: it for it in d_scan["items"]}
        self.assertEqual(by_name["mail-gateways-architecture.md"]["category"], "CORPORATE")
        self.assertEqual(by_name["incident-nte-bad-algid.md"]["category"], "OPERATIONAL")
        self.assertEqual(by_name["iis-diag-kit"]["category"], "MIXED")
        self.assertTrue(by_name["iis-diag-kit"]["has_secrets"])
        self.assertEqual(by_name["hyprland-keybinds.conf"]["category"], "PERSONAL_WORKSPACE")
        self.assertEqual(by_name["mouse-accel-notes.md"]["category"], "PERSONAL_WORKSPACE")
        self.assertEqual(by_name["pet-project-demo"]["category"], "PERSONAL_PROJECT")
        self.assertEqual(by_name["misc-notes-2026.txt"]["category"], "UNKNOWN")
        self.assertGreaterEqual(len(d_scan["excluded_artifacts"]), 3)
        self.assertGreaterEqual(len(d_scan["secret_bearing_files"]), 1)

        # --- Step B: Persist operator classification decisions into personalization/import-rules.md ---
        p_sr = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            [
                "save-rules",
                "--root",
                str(ws),
                "--rule",
                "pet-project-*=PERSONAL_PROJECT",
                "--rule",
                "misc-notes-*=PERSONAL_PROJECT",
                "--personalization",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_sr.returncode, 0, p_sr.stdout + p_sr.stderr)
        self.assertTrue((ws / "personalization" / "import-rules.md").is_file())

        # Re-scan confirms saved rules override heuristic for misc-notes-2026.txt
        p_scan2 = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            ["scan", "--root", str(ws), "--source", str(ext), "--json"],
            cwd=ws,
            env=self.env,
        )
        d_scan2 = json.loads(p_scan2.stdout)
        by_name2 = {it["name"]: it for it in d_scan2["items"]}
        self.assertEqual(by_name2["misc-notes-2026.txt"]["category"], "PERSONAL_PROJECT")
        self.assertEqual(by_name2["misc-notes-2026.txt"]["classification_source"], "saved_rule")

        # Verify import-rules is protected from automatic compaction in pref_ledger
        p_pref = _run_py(
            ws / ".attic" / "scripts" / "pref_ledger.py",
            ["list", "--root", str(ws), "--json"],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_pref.returncode, 0, p_pref.stdout + p_pref.stderr)
        self.assertIn("import-rules", json.loads(p_pref.stdout)["protected_pages"])

        # --- Step C: Clean import of diag-kit + mistaken import + clean revocation ---
        p_imp = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            [
                "import",
                "--root",
                str(ws),
                "--source",
                str(kit_src),
                "--dest-zone",
                "tools/drafts",
                "--dest-name",
                "iis-diag-kit",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_imp.returncode, 0, p_imp.stdout + p_imp.stderr)
        self.assertNotIn(smtp_secret_val, p_imp.stdout + p_imp.stderr)
        d_imp = json.loads(p_imp.stdout)
        self.assertEqual(d_imp["status"], "IMPORTED")
        self.assertEqual(d_imp["imported_count"], 3)
        self.assertEqual(len(d_imp["refused_secret_files"]), 1)
        draft_kit = ws / "tools" / "drafts" / "iis-diag-kit"
        self.assertFalse((draft_kit / "__pycache__").exists())
        self.assertFalse((draft_kit / "config.bak-20261220").exists())
        self.assertFalse((draft_kit / "ca-bundle.der").exists())
        self.assertFalse((draft_kit / "smtp_relay.conf").exists())
        self.assertTrue((draft_kit / "run_diag.py").is_file())

        # Mistakenly import pet project and revoke cleanly via import journal
        p_mistake = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            [
                "import",
                "--root",
                str(ws),
                "--source",
                str(pet),
                "--dest-zone",
                "tools/drafts",
                "--dest-name",
                "pet-project-demo",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_mistake.returncode, 0, p_mistake.stdout + p_mistake.stderr)
        mistake_journal = json.loads(p_mistake.stdout)["journal_path"]
        self.assertTrue((ws / "tools" / "drafts" / "pet-project-demo" / "app.py").is_file())

        p_rev = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            ["revoke", "--root", str(ws), "--journal", mistake_journal, "--json"],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_rev.returncode, 0, p_rev.stdout + p_rev.stderr)
        self.assertFalse((ws / "tools" / "drafts" / "pet-project-demo").exists())

        # --- Step D: Batch sanitize imported drafts + strict-artifacts privacy verification ---
        rules_file = ws / "workspace" / "sanitize-rules.json"
        rules_file.write_text(
            json.dumps(
                [
                    {"find": home_marker, "replace": "<WORK_HOME>"},
                    {"find": acct_marker, "replace": "<DOMAIN_ADMIN>"},
                ]
            ),
            encoding="utf-8",
        )
        san_plan_file = ws / ".attic" / "reports" / "san-plan.json"
        p_sp = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            [
                "sanitize-plan",
                "--root",
                str(ws),
                "--path",
                "tools/drafts/iis-diag-kit",
                "--rules",
                str(rules_file),
                "--out",
                str(san_plan_file),
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_sp.returncode, 0, p_sp.stdout + p_sp.stderr)
        d_sp = json.loads(p_sp.stdout)
        self.assertEqual(d_sp["files_modified"], 3)

        p_sa = _run_py(
            ws / ".attic" / "scripts" / "import_attic.py",
            [
                "sanitize-apply",
                "--root",
                str(ws),
                "--plan",
                str(san_plan_file),
                "--confirm-hash",
                d_sp["plan_hash"],
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_sa.returncode, 0, p_sa.stdout + p_sa.stderr)
        d_sa = json.loads(p_sa.stdout)
        self.assertEqual(d_sa["status"], "SANITIZED")
        self.assertEqual(d_sa["python_syntax_checked"], 2)
        self.assertTrue(d_sa["sanitization_complete"])

        p_priv = _run_py(
            ws / ".attic" / "scripts" / "check_privacy.py",
            [
                "--profile",
                "corp-attic",
                "--path",
                "tools/drafts/iis-diag-kit",
                "--strict-artifacts",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_priv.returncode, 0, p_priv.stdout + p_priv.stderr)
        d_priv = json.loads(p_priv.stdout)
        self.assertEqual(d_priv["status"], "CLEAN")
        self.assertTrue(d_priv["sanitization_complete"])

        # --- Step E: Prepare 7 knowledge pages in inbox/ + promote ALL + tool bundle in ONE batch ---
        pages = [
            ("nte-bad-algid.md", "knowledge/infrastructure/nte-bad-algid.md", "# NTE_BAD_ALGID Remediation\nCryptoAPI NTE_BAD_ALGID fix by migrating certificate container CSP.\n"),
            ("kvrt-scan.md", "knowledge/infrastructure/kvrt-scan.md", "# KVRT Offline Scan\nProcedure for running KVRT on isolated IIS servers.\n"),
            ("mail-gateways.md", "knowledge/infrastructure/mail-gateways.md", "# Mail Gateways\nCorporate mail-gateways relay topology and queue inspection.\n"),
            ("zabbix-vmware-zombies.md", "knowledge/infrastructure/zabbix-vmware-zombies.md", "# Zabbix VMware Zombies\nDetect and remove zabbix-vmware-zombies orphaned snapshots.\n"),
            ("iis-diag-overview.md", "knowledge/infrastructure/iis-diag-overview.md", "# IIS Diagnostics Kit\nRead-only diagnostic workflow for web farms.\n"),
            ("ad-lockout-triage.md", "knowledge/infrastructure/ad-lockout-triage.md", "# AD Lockout Triage\nCorrelate 4740 and 4776 events across domain controllers.\n"),
            ("router-backup-policy.md", "knowledge/conventions/router-backup-policy.md", "# Router Backup Policy\nMandatory backup before any production router change.\n"),
        ]
        operations: list[dict[str, object]] = []
        for src_name, dest_rel, body in pages:
            (ws / "inbox" / src_name).write_text(
                f"---\nkind: knowledge\nlast_verified: 2026-12-28\n---\n{body}",
                encoding="utf-8",
            )
            operations.append(
                {
                    "kind": "knowledge_create",
                    "source": f"inbox/{src_name}",
                    "dest": dest_rel,
                    "archive_source": True,
                }
            )
        operations.append(
            {
                "kind": "tool_bundle_promote",
                "draft_dir": "tools/drafts/iis-diag-kit",
                "dest_dir": "tools/scripts/iis-diag-kit",
                "purpose": "Read-only IIS diagnostic kit",
                "safety": "read-only",
                "entrypoint": "run_diag.py",
            }
        )
        spec_file = ws / "workspace" / "onboarding-spec.json"
        spec_file.write_text(json.dumps({"operations": operations}), encoding="utf-8")
        batch_plan_file = ws / ".attic" / "reports" / "onboarding-plan.json"

        p_bp = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "plan",
                "--root",
                str(ws),
                "--spec",
                str(spec_file),
                "--out",
                str(batch_plan_file),
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_bp.returncode, 0, p_bp.stdout + p_bp.stderr)
        d_bp = json.loads(p_bp.stdout)
        self.assertEqual(d_bp["counts"]["knowledge_create"], 7)
        self.assertEqual(d_bp["counts"]["tool_bundle_promote"], 1)

        p_ba = _run_py(
            ws / ".attic" / "scripts" / "apply_changes.py",
            [
                "apply",
                "--root",
                str(ws),
                "--plan",
                str(batch_plan_file),
                "--confirm-hash",
                d_bp["plan_hash"],
                "--confirm-write",
                "--json",
            ],
            cwd=ws,
            env=self.env,
        )
        self.assertEqual(p_ba.returncode, 0, p_ba.stdout + p_ba.stderr)
        self.assertEqual(json.loads(p_ba.stdout)["status"], "APPLIED")

        # --- Step F: Fresh subprocess recall.py verifies every promoted page is discoverable ---
        expected_recalls = (
            ("NTE_BAD_ALGID", "knowledge/infrastructure/nte-bad-algid.md"),
            ("KVRT", "knowledge/infrastructure/kvrt-scan.md"),
            ("mail-gateways", "knowledge/infrastructure/mail-gateways.md"),
            ("zabbix-vmware-zombies", "knowledge/infrastructure/zabbix-vmware-zombies.md"),
        )
        for query, expected_path in expected_recalls:
            with self.subTest(recall_query=query):
                p_rec = _run_py(
                    ws / ".attic" / "scripts" / "recall.py",
                    ["--root", str(ws), "--query", query, "--json"],
                    cwd=ws,
                    env=self.env,
                )
                self.assertEqual(p_rec.returncode, 0, p_rec.stdout + p_rec.stderr)
                rec_data = json.loads(p_rec.stdout)
                found_paths = [
                    row["path"]
                    for rows in rec_data.get("sections", {}).values()
                    if isinstance(rows, list)
                    for row in rows
                    if isinstance(row, dict) and "path" in row
                ]
                self.assertIn(expected_path, found_paths, f"recall({query!r}) -> {found_paths}")

        # --- Step G: External originals remain byte-for-byte untouched ---
        self.assertEqual(_sha256_tree(ext), ext_before)


if __name__ == "__main__":
    unittest.main()
