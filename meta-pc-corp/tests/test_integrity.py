import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

EXPECTED_SKILLS = {
    "init-attic",
    "scan-attic",
    "import-attic",
    "curate-attic",
    "tune-attic",
    "harvest-artifact",
    "export-sanitized",
    "ground-attic",
    "record-experience",
    "triage-attic",
    "update-attic",
    "push-to-hive-attic",
}

META_PROJECT_RESERVED_SKILLS = {
    "init-meta-project",
    "manage-meta-project",
    "decommission-meta-project",
    "ground-meta-project",
    "scan-meta-project",
    "tune-meta-project",
    "update-meta-project",
    "record-observation",
    "sync-architecture",
    "triage-incident",
    "relay-handoff",
    "relaunch-team",
}

EXPECTED_TEMPLATES = (
    "AGENTS.md",
    "gitignore.tmpl",
    "experience/failures.md",
    "experience/observations.md",
    "experience/solutions.md",
    "experience/tasks.md",
    "inbox/README.md",
    "knowledge/conventions/README.md",
    "knowledge/environment/README.md",
    "knowledge/infrastructure/README.md",
    "knowledge/organization/README.md",
    "policies/access.md",
    "policies/boundaries.md",
    "reports/curate_report.json",
    "reports/init_report.json",
    "reports/tune_report.json",
    "reports/update_report.json",
    "tools/catalog.md",
    "workflows/README.md",
)


class TestIntegrity(unittest.TestCase):
    def test_all_eleven_skills_canonical_and_disjoint_from_meta_project(self):
        from scripts._common import parse_frontmatter

        skills_dir = REPO_ROOT / "skills"
        self.assertTrue(skills_dir.is_dir(), f"Missing skills directory: {skills_dir}")
        found = {p.name for p in skills_dir.iterdir() if p.is_dir()}
        self.assertEqual(found, EXPECTED_SKILLS)
        self.assertEqual(found & META_PROJECT_RESERVED_SKILLS, set())

        for skill_name in sorted(EXPECTED_SKILLS):
            skill_md = skills_dir / skill_name / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
            text = skill_md.read_text(encoding="utf-8")
            meta, body = parse_frontmatter(text)
            self.assertEqual(meta.get("name"), skill_name)
            self.assertEqual(meta.get("license"), "MIT")
            self.assertEqual(meta.get("compatibility"), "Requires Python 3.10+")
            self.assertTrue(isinstance(meta.get("description"), str) and meta["description"].strip())
            self.assertIn("## When to invoke skill", body)
            self.assertIn("## Execution steps", body)
            self.assertIn("## Responsibility Boundaries", body)

    def test_all_plugin_manifests_valid_and_namespaced_meta_pc_corp(self):
        manifest_paths = [
            REPO_ROOT / "plugin.json",
            REPO_ROOT / "gemini-extension.json",
            REPO_ROOT / ".claude-plugin" / "plugin.json",
            REPO_ROOT / ".claude-plugin" / "marketplace.json",
            REPO_ROOT / ".cursor-plugin" / "plugin.json",
            REPO_ROOT / ".cursor-plugin" / "marketplace.json",
        ]
        for mp in manifest_paths:
            self.assertTrue(mp.is_file(), f"Missing manifest {mp}")
            data = json.loads(mp.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)
            self.assertEqual(data.get("name"), "meta-pc-corp")
            if mp.name == "marketplace.json":
                plugins = data.get("plugins")
                self.assertIsInstance(plugins, list)
                self.assertGreater(len(plugins), 0)
                self.assertEqual(plugins[0].get("name"), "meta-pc-corp")
            else:
                # A26 H2 bump (2026-12-25): the expected literal follows the
                # operator version decision — sanction «2 - да» on the
                # version-decision menu + dispatcher packet h-a65a26873515
                # (scope C: contract pin edit sanctioned; A9 re-adjudication
                # precedent). A36 release bump (2026-12-28): operator word
                # «делай новый релиз» + explicit 1-line pin sanction for
                # 1.4.2 -> 1.5.0 (Red-Zone disclosed in H12 + closeout).
                # A43 release bump (2026-12-29): operator word «делай релиз 1.5.1» = the
                # explicit version sanction for 1.5.0 -> 1.5.1 (A36 pattern;
                # Red-Zone disclosed in H20 + closeout).
                # A46 release bump (2026-12-29): operator word «делай релиз 1.5.2» = the
                # explicit version sanction for 1.5.1 -> 1.5.2 (A36/A43 pattern;
                # Red-Zone disclosed in H23 + closeout).
                # Pin semantics UNCHANGED: namespaced identity + valid
                # manifest + license + exact version.
                self.assertEqual(data.get("version"), "1.5.2")
                self.assertEqual(data.get("license"), "MIT")

        ag_hooks_path = REPO_ROOT / "hooks.json"
        self.assertTrue(ag_hooks_path.is_file(), "Missing root hooks.json")
        ag_hooks = json.loads(ag_hooks_path.read_text(encoding="utf-8"))
        self.assertIn("meta-pc-corp-guard", ag_hooks)
        guard = ag_hooks["meta-pc-corp-guard"]
        for event_name in ("SessionStart", "PreToolUse", "PostToolUse", "PreInvocation"):
            self.assertIn(event_name, guard)
        ag_text = json.dumps(guard)
        self.assertIn("hooks/dispatch.py --harness antigravity", ag_text)

        cc_hooks_path = REPO_ROOT / "hooks" / "hooks.json"
        self.assertTrue(cc_hooks_path.is_file(), "Missing hooks/hooks.json")
        cc_hooks = json.loads(cc_hooks_path.read_text(encoding="utf-8"))
        self.assertIn("hooks", cc_hooks)

    def test_templates_completeness_and_valid_json(self):
        templates_dir = REPO_ROOT / "templates"
        for rel in EXPECTED_TEMPLATES:
            target = templates_dir / rel
            self.assertTrue(target.is_file(), f"Missing template: {rel}")

        report_files = sorted((templates_dir / "reports").glob("*.json"))
        self.assertEqual(
            {p.name for p in report_files},
            {"curate_report.json", "init_report.json", "tune_report.json", "update_report.json"},
        )
        for rf in report_files:
            payload = json.loads(rf.read_text(encoding="utf-8"))
            self.assertIsInstance(payload, dict)
            self.assertEqual(payload.get("schema_version"), 1)

    def test_framework_repo_passes_strict_portable_export_privacy_audit(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "check_privacy.py"),
                "--profile",
                "portable-export",
                "--audit-tree",
                "--root",
                str(REPO_ROOT),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"Privacy violations in repo:\n{proc.stdout}\n{proc.stderr}",
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload.get("status"), "CLEAN")

    def test_end_to_end_init_curate_tune_export_lifecycle(self):
        from scripts.curate_inbox import promote_draft, scan_inbox_and_drafts
        from scripts.export_sanitized import export_context_pack
        from scripts.init_attic import init_workspace
        from scripts.inspect_attic import inspect_workspace
        from scripts.record_exp import record_entry
        from scripts.tune_attic import apply_tune_plan, restore_tune_plan

        corp_ip = "10." + "20.30.40"
        corp_dns = "dc01." + "corp." + "local"
        corp_user = "CORP\\" + "admin01"

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "e2e-attic"
            init_res = init_workspace(ws, harness="antigravity", probe_host=True)
            self.assertEqual(init_res["status"], "OK")

            info = inspect_workspace(ws, harness="antigravity")
            self.assertEqual(info["state"], "HEALTHY_ACTIVE")
            for skill_name in EXPECTED_SKILLS:
                self.assertTrue(
                    (ws / ".attic" / "skills" / skill_name / "SKILL.md").is_file(),
                    f"Missing copied skill in .attic/skills/: {skill_name}",
                )

            draft = ws / "tools" / "drafts" / "check_hosts.py"
            draft.write_text(
                "# status: draft\n# purpose: Check internal host reachability\nprint('ok')\n",
                encoding="utf-8",
            )
            inbox_note = ws / "inbox" / "2026-12-17-note.md"
            inbox_note.write_text("Raw discovery note.\n", encoding="utf-8")

            kn_page = ws / "knowledge" / "infrastructure" / "ad_hosts.md"
            kn_page.write_text(
                f"# AD Hosts\nPrimary DC is {corp_dns} ({corp_ip}) managed by {corp_user}.\n",
                encoding="utf-8",
            )

            # Sanctioned pin edit #2 (adjudication A1, h-5254293b255a): the
            # Write-Policy gate is now enforced INSIDE the library — the e2e
            # lifecycle authorizes its record/promote mutations via the env
            # override (scoped to this pin; zero assertion changes).
            import os
            from unittest import mock

            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
                rec = record_entry(
                    ws,
                    kind="solution",
                    category="ad",
                    target=corp_dns,
                    summary="LDAP query timeout",
                    outcome=f"Query {corp_ip} directly",
                )
            self.assertEqual(rec["status"], "OK")

            scan = scan_inbox_and_drafts(ws)
            self.assertEqual(scan["status"], "OK")
            self.assertEqual(len(scan["inbox"]), 1)
            self.assertEqual(len(scan["drafts"]), 1)
            self.assertTrue(scan["drafts"][0]["ready_for_promotion"])

            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
                promoted = promote_draft(
                    ws,
                    "tools/drafts/check_hosts.py",
                    target_name="check_hosts.py",
                    purpose="Check internal host reachability",
                )
            self.assertEqual(promoted["status"], "PROMOTED")
            self.assertTrue((ws / "tools" / "scripts" / "check_hosts.py").is_file())
            index_text = (ws / ".attic" / "index.md").read_text(encoding="utf-8")
            self.assertIn("check_hosts.py", index_text)

            orig_agents = (ws / "AGENTS.md").read_text(encoding="utf-8")
            plan_path = ws / ".attic" / "reports" / "tune-e2e.json"
            plan_path.write_text(
                json.dumps(
                    {
                        "plan_id": "tune-e2e",
                        "edits": [
                            {"path": "AGENTS.md", "content": orig_agents + "\n<!-- e2e-tuned -->\n"}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            # Sanctioned pin edit #1 (adjudication A1, h-5254293b255a):
            # apply_tune_plan now REQUIRES confirm_sha256 (s2 library
            # enforcement) — pass the SHA-256 of the plan file's RAW bytes.
            import hashlib

            # Sanctioned pin edit #4 (A16, h-9b1d38ee27f6 §3): the apply
            # directive gate is now enforced INSIDE the library (JC-5 shape;
            # sanction h-7304c7f1c362) — the e2e authorizes its apply
            # mutation via the env override (the edit-#1 block above stays
            # untouched; zero assertion changes; the assertions below are
            # byte-identical).
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
                applied = apply_tune_plan(
                    ws, plan_path, confirm_sha256=hashlib.sha256(plan_path.read_bytes()).hexdigest()
                )
            self.assertEqual(applied["status"], "APPLIED")
            self.assertIn("<!-- e2e-tuned -->", (ws / "AGENTS.md").read_text(encoding="utf-8"))

            # Sanctioned pin edit #3 (A15 JC-5, h-6f76a537dbc9 §1): the
            # restore directive gate is now enforced INSIDE the library —
            # the e2e authorizes its restore mutation via the env override
            # (promote_draft precedent shape; zero assertion changes).
            with mock.patch.dict(os.environ, {"ATTIC_ALLOW_WRITE": "1"}):
                restored = restore_tune_plan(ws, plan_path)
            self.assertEqual(restored["status"], "RESTORED")
            self.assertEqual((ws / "AGENTS.md").read_text(encoding="utf-8"), orig_agents)

            pack = export_context_pack(ws, query="Primary DC", max_chars=4000)
            self.assertEqual(pack["status"], "EXPORTED")
            content = str(pack["content"])
            self.assertNotIn(corp_ip, content)
            self.assertNotIn(corp_dns, content)
            self.assertNotIn(corp_user, content)
            self.assertIn("<SERVER_01>", content)

    def test_hook_install_all_keeps_boundary_audit_clean_and_red_zoned(self):
        from scripts.check_boundaries import classify_path, parse_boundaries
        from scripts.init_attic import init_workspace

        expected_hook_configs = (
            ".attic/hooks.json",
            ".claude/settings.json",
            ".codex/hooks.json",
            ".cursor/hooks.json",
            ".gemini/settings.json",
            ".github/hooks/meta-pc-corp.json",
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "hooked-attic"
            init_res = init_workspace(ws, harness="antigravity")
            self.assertEqual(init_res["status"], "OK")

            install_proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hooks" / "install.py"),
                    "install",
                    "--harness",
                    "all",
                    "--target",
                    str(ws),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(
                install_proc.returncode,
                0,
                msg=f"hooks/install.py failed:\n{install_proc.stdout}\n{install_proc.stderr}",
            )

            spec = parse_boundaries(ws / "policies" / "boundaries.md")
            self.assertIsNone(spec.policy_error)
            for rel in expected_hook_configs:
                with self.subTest(hook_config=rel):
                    self.assertTrue((ws / rel).is_file(), f"Expected installed hook config: {rel}")
                    self.assertEqual(classify_path(rel, spec), "red")

            audit_proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "check_boundaries.py"),
                    "--root",
                    str(ws),
                    "--audit-tree",
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(
                audit_proc.returncode,
                0,
                msg=f"check_boundaries.py --audit-tree failed:\n{audit_proc.stdout}\n{audit_proc.stderr}",
            )
            audit_payload = json.loads(audit_proc.stdout)
            self.assertEqual(audit_payload.get("status"), "CLEAN")
            self.assertEqual(audit_payload.get("black_files"), [])


if __name__ == "__main__":
    unittest.main()
