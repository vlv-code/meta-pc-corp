import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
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
            self.assertEqual(
                check_shell_command(pol, "git push corp main")["decision"],
                "allow",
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


if __name__ == "__main__":
    unittest.main()
