"""A45-W4 hook-migration pins (packet h-3e5ed3fe0135, report §6).

RED-first contract suite for `migrate-hooks` — the safe dry-run + confirmable
migration of MANAGED hook records for old installations.

W4 exit criterion (report §7): «Проверены сохранность сторонних настроек,
общие конфиги, восстановление после ошибки, отсутствие повторных изменений
и независимость глобального OpenCode от конкретной книги» — third-party
preservation, shared Claude+ZCode config, restore-after-error, zero-record
re-migration, and global-OpenCode independence from any single book are ALL
pinned here.

Report §6 taxonomy (every state classified, never conflated):
canonical_local / old_package_binding / missing_path / mixed_config
(ambiguous owned targets -> left to the operator) / client_absent (never
installed by the survey); syntax / trust / path-consistency / client
readiness are stored SEPARATELY (verify keys + NOT_CHECKED honesty); stored
command text is NEVER executed (parse-only, sentinel-protected fixture);
whole configs are NEVER printed (foreign-content markers must not leak).

Apply contract: separate explicit approval (default = report-only); originals
saved under .attic/runtime/ (excluded from Git); atomic update of OWNED
records only — foreign hooks, order, settings, interpreter and red_policy
preserved; result verified; affected configs restored on error. The
local+global adapter DUPLICATION stays the separate consent-gated mechanism
(update_attic.py apply --migrate-adapters, A37) — migrate-hooks never runs
both under one implicit permission and never touches the global plugin.

Isolation (A45 boundary): temporary books + OS-temp fixtures + sandboxed
trust registry (A42, wired from birth) + temp XDG_CONFIG_HOME; no live hook
configs, no live credentials, no network, sibling ../meta-project ZERO
contact; markers are runtime-generated (no session-id literals).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

PRODUCT = Path(__file__).resolve().parents[1]

# A42 registry self-sandboxing (H18 INFO-1): per-process temp trust registry.
import sys as _sys
from pathlib import Path as _Path

_A42_ROOT = _Path(__file__).resolve().parents[1]
if str(_A42_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_A42_ROOT))
from tests._registry_sandbox import install as _reg_install, restore as _reg_restore

if str(PRODUCT) not in sys.path:
    sys.path.insert(0, str(PRODUCT))

_PREV_ATTIC_ALLOW_WRITE: str | None = None
_PREV_XDG_CONFIG_HOME: str | None = None

_CFG_REL = {
    "claude-code": ".claude/settings.json",
    "zcode": ".claude/settings.json",  # shared config file (SHARED_IDENTITY_FAMILY)
    "codex": ".codex/hooks.json",
    "opencode": ".opencode/plugins/meta-pc-corp.js",
}


def setUpModule() -> None:
    _reg_install()  # A42: FIRST line of the body (merge rule — never a second def)
    global _PREV_ATTIC_ALLOW_WRITE, _PREV_XDG_CONFIG_HOME
    _PREV_ATTIC_ALLOW_WRITE = os.environ.get("ATTIC_ALLOW_WRITE")
    _PREV_XDG_CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME")
    # Hermetic: no ambient write override; the global-OpenCode survey scope is
    # redirected to a per-module temp dir (the user profile stays isolated).
    os.environ["ATTIC_ALLOW_WRITE"] = ""
    os.environ.pop("ATTIC_ALLOW_RED_ZONE", None)


def tearDownModule() -> None:
    _reg_restore()
    if _PREV_ATTIC_ALLOW_WRITE is None:
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
    else:
        os.environ["ATTIC_ALLOW_WRITE"] = _PREV_ATTIC_ALLOW_WRITE
    if _PREV_XDG_CONFIG_HOME is None:
        os.environ.pop("XDG_CONFIG_HOME", None)
    else:
        os.environ["XDG_CONFIG_HOME"] = _PREV_XDG_CONFIG_HOME


# ---------------------------------------------------------------------------
# Fixture helpers (all paths OS-temp; nothing live is touched)
# ---------------------------------------------------------------------------

def _sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _owned_command_nodes(data):
    """Yield (owner_dict, key) refs of every OWNED hook entry command (fixture-only)."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("_owner") == "meta-pc-corp":
                for key in ("command", "bash", "powershell"):
                    if isinstance(node.get(key), str):
                        found.append((node, key))
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return found


def _rewrite_owned(book: Path, harness: str, fn, *, event: str | None = None) -> int:
    """Apply fn(text) -> text to OWNED command strings in the harness config."""
    cfg = book / _CFG_REL[harness]
    data = json.loads(cfg.read_text(encoding="utf-8"))
    target = data
    if event is not None:
        hooks = data.get("hooks")
        if not isinstance(hooks, dict) or event not in hooks:
            return 0
        target = hooks[event]
    count = 0
    for node, key in _owned_command_nodes(target):
        node[key] = fn(node[key])
        count += 1
    cfg.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return count


def _make_old_package(tmp: Path, *, sentinel: Path | None = None) -> tuple[Path, str]:
    """A fake OLD PACKAGE copy with an EXISTING dispatch.py (old binding target)."""
    old_dir = tmp / "old-package" / "hooks"
    old_dir.mkdir(parents=True, exist_ok=True)
    old_dispatch = old_dir / "dispatch.py"
    if sentinel is not None:
        old_dispatch.write_text(
            f"import pathlib; pathlib.Path({str(sentinel)!r}).write_text('EXECUTED')\n",
            encoding="utf-8",
        )
    else:
        old_dispatch.write_text("# old package copy (never executed by the survey)\n", encoding="utf-8")
    return old_dispatch, old_dispatch.resolve().as_posix()


class _BookFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mpc-w4-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.xdg = self.tmp / "xdg"
        self.xdg.mkdir(parents=True, exist_ok=True)
        os.environ["XDG_CONFIG_HOME"] = str(self.xdg)

    def _book(self, name: str = "attic", *, harness: str = "claude-code") -> Path:
        from scripts.init_attic import init_workspace

        book = self.tmp / name
        res = init_workspace(book, harness=harness)
        self.assertEqual(res["status"], "OK", res)
        return book

    def _install(self, book: Path, harness: str = "claude-code", *, red_policy: str = "ask") -> None:
        from hooks.install import install_harness

        install_harness(book, harness, red_policy=red_policy)

    def _old_binding(self, book: Path, harness: str = "claude-code", *, sentinel: Path | None = None):
        """Canonical install, then re-point OWNED records at an existing old-package copy."""
        self._install(book, harness)
        local_dispatch = (book / ".attic" / "hooks" / "dispatch.py").resolve()
        self.assertTrue(local_dispatch.is_file())
        _old, old_posix = _make_old_package(self.tmp, sentinel=sentinel)
        count = _rewrite_owned(book, harness, lambda t: t.replace(local_dispatch.as_posix(), old_posix))
        self.assertGreater(count, 0)
        return local_dispatch, old_posix

    def _add_foreign(self, book: Path, harness: str = "claude-code", *, marker: str | None = None):
        """Add a foreign (non-owned) hook entry + a custom settings key."""
        marker = marker or f"PRIVATE-FOREIGN-MARKER-{uuid4().hex[:10]}"
        cfg = book / _CFG_REL[harness]
        data = json.loads(cfg.read_text(encoding="utf-8"))
        hooks = data.setdefault("hooks", {})
        foreign = {"type": "command", "command": f"echo {marker}"}
        hooks.setdefault("PreToolUse", []).append({"matcher": "ForeignTool", "hooks": [foreign]})
        data["customSetting"] = {"keep": "me"}
        cfg.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return marker

    def _survey(self, book: Path, **kwargs):
        from scripts._delivery import survey_hook_migration

        return survey_hook_migration(book, **kwargs)

    def _migrate(self, book: Path, **kwargs):
        from hooks.install import migrate_hooks

        return migrate_hooks(book, **kwargs)

    def _cli(self, book: Path, *extra: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["ATTIC_ALLOW_WRITE"] = ""
        env.pop("ATTIC_ALLOW_RED_ZONE", None)
        env["XDG_CONFIG_HOME"] = str(self.xdg)
        return subprocess.run(
            [sys.executable, str(PRODUCT / "hooks" / "install.py"), "migrate-hooks",
             "--target", str(book), *extra],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, env=env,
        )


# ---------------------------------------------------------------------------
# 1. Survey — read-only classification (report §6 taxonomy)
# ---------------------------------------------------------------------------

class TestMigrateHooksSurvey(_BookFixture):
    def test_survey_classifies_old_package_binding(self):
        book = self._book()
        _local, old_posix = self._old_binding(book)
        res = self._survey(book, client_config_dir=self.xdg)
        self.assertEqual(res["status"], "OK", res)
        h = res["harnesses"]["claude-code"]
        self.assertEqual(h["state"], "old_package_binding", h)
        self.assertTrue(h["migration_needed"], h)
        self.assertFalse(h["restore_first"], h)
        records = h["managed_records"]
        self.assertTrue(records, h)
        self.assertTrue(all(not r["book_local"] for r in records), records)
        self.assertTrue(all(r["path_exists"] for r in records), records)
        self.assertEqual(records[0]["path"], old_posix, records)
        self.assertTrue(res["migration_needed"], res)
        self.assertGreater(res["records_total"], 0, res)
        self.assertIn("migrate-hooks", str(res["next_step"]), res)

    def test_survey_classifies_canonical_local(self):
        book = self._book()
        self._install(book)
        res = self._survey(book, client_config_dir=self.xdg)
        h = res["harnesses"]["claude-code"]
        self.assertEqual(h["state"], "canonical_local", h)
        self.assertFalse(h["migration_needed"], h)
        records = h["managed_records"]
        self.assertTrue(records, h)
        self.assertTrue(all(r["book_local"] for r in records), records)
        self.assertFalse(res["migration_needed"], res)
        self.assertEqual(res["records_total"], 0, res)

    def test_survey_missing_runtime_is_restore_first(self):
        book = self._book()
        local_dispatch, _old = self._old_binding(book)
        local_dispatch.unlink()  # the book-local runtime copy is GONE
        res = self._survey(book, client_config_dir=self.xdg)
        h = res["harnesses"]["claude-code"]
        # Taxonomy refinement (pre-GREEN, disclosed): the STATE describes the
        # stored records (here: an existing old-package binding); the runtime
        # condition is the ORTHOGONAL restore_first flag — restore is proposed
        # first, the binding is never re-pointed at an unverified file.
        self.assertEqual(h["state"], "old_package_binding", h)
        self.assertTrue(h["restore_first"], h)
        self.assertTrue(h["migration_needed"], h)

    def test_survey_dangling_path_with_healthy_runtime_is_rebindable(self):
        book = self._book()
        self._install(book)
        local_dispatch = (book / ".attic" / "hooks" / "dispatch.py").resolve()
        gone = (self.tmp / "gone" / "dispatch.py").resolve().as_posix()
        _rewrite_owned(book, "claude-code", lambda t: t.replace(local_dispatch.as_posix(), gone))
        self.assertTrue(local_dispatch.is_file())  # runtime healthy
        res = self._survey(book, client_config_dir=self.xdg)
        h = res["harnesses"]["claude-code"]
        self.assertEqual(h["state"], "missing_path", h)
        self.assertFalse(h["restore_first"], h)  # rebind to the VERIFIED local runtime is safe
        self.assertTrue(h["migration_needed"], h)

    def test_survey_absent_client_not_installed_zero_writes(self):
        book = self._book()
        self._install(book)
        codex_cfg = book / _CFG_REL["codex"]
        self.assertFalse(codex_cfg.exists())
        before = _sha_file(book / _CFG_REL["claude-code"])
        res = self._survey(book, client_config_dir=self.xdg)
        h = res["harnesses"]["codex"]
        self.assertEqual(h["state"], "client_absent", h)
        self.assertFalse(h["migration_needed"], h)
        self.assertFalse(codex_cfg.exists())  # the survey NEVER installs missing clients
        self.assertEqual(before, _sha_file(book / _CFG_REL["claude-code"]))

    def test_survey_shared_claude_zcode_config_single_file(self):
        book = self._book()
        self._install(book, "claude-code")
        cfg = book / ".claude/settings.json"
        res = self._survey(book, client_config_dir=self.xdg)
        claude = res["harnesses"]["claude-code"]
        zcode = res["harnesses"]["zcode"]
        self.assertEqual(claude["config"], zcode["config"], (claude, zcode))
        self.assertEqual(Path(claude["config"]).name, "settings.json")
        # Shared family: ONE file surveyed once; BOTH harness keys map to it.
        # The stored canonical identity is claude-code (a separate zcode
        # install would REPLACE the family entries — last identity wins in the
        # shared-file installer grammar; the family documentation lives in
        # verify_harness and the init-attic skill, not in this survey).
        identities = {r["identity"] for r in claude["managed_records"]}
        self.assertIn("claude-code", identities, claude)
        self.assertEqual(claude["state"], "canonical_local", claude)
        self.assertEqual(zcode["state"], "canonical_local", zcode)
        self.assertTrue(cfg.is_file())

    def test_survey_counts_foreign_entries_without_printing_them(self):
        book = self._book()
        self._install(book)
        marker = self._add_foreign(book)
        res = self._survey(book, client_config_dir=self.xdg)
        h = res["harnesses"]["claude-code"]
        self.assertGreaterEqual(h["foreign_entries"], 1, h)
        self.assertEqual(h["state"], "canonical_local", h)  # foreign coexistence is normal
        serialized = json.dumps(res, ensure_ascii=False)
        self.assertNotIn(marker, serialized)  # foreign content is NEVER printed

    def test_survey_ambiguous_owned_targets_left_to_operator(self):
        book = self._book()
        self._install(book)
        local_dispatch = (book / ".attic" / "hooks" / "dispatch.py").resolve()
        _old_a, posix_a = _make_old_package(self.tmp / "pkgA")
        _old_b, posix_b = _make_old_package(self.tmp / "pkgB")
        n1 = _rewrite_owned(book, "claude-code", lambda t: t.replace(local_dispatch.as_posix(), posix_a),
                            event="SessionStart")
        n2 = _rewrite_owned(book, "claude-code", lambda t: t.replace(local_dispatch.as_posix(), posix_b),
                            event="PreToolUse")
        self.assertGreater(n1, 0)
        self.assertGreater(n2, 0)
        res = self._survey(book, client_config_dir=self.xdg)
        h = res["harnesses"]["claude-code"]
        self.assertEqual(h["state"], "mixed_config", h)
        self.assertTrue(h["operator_decision"], h)  # ambiguous configs stay with the operator
        self.assertTrue(h["migration_needed"], h)

    def test_survey_readonly_and_never_executes_stored_commands(self):
        book = self._book()
        sentinel = self.tmp / "sentinel.txt"
        self._old_binding(book, sentinel=sentinel)
        cfg = book / _CFG_REL["claude-code"]
        before_cfg = _sha_file(cfg)
        listing_before = sorted(p.relative_to(book).as_posix() for p in book.rglob("*"))
        res = self._survey(book, client_config_dir=self.xdg)
        self.assertEqual(res["status"], "OK", res)
        self.assertFalse(sentinel.exists())  # the stored dispatch.py was NEVER executed
        self.assertEqual(before_cfg, _sha_file(cfg))
        listing_after = sorted(p.relative_to(book).as_posix() for p in book.rglob("*"))
        self.assertEqual(listing_before, listing_after)  # zero writes, zero new files

    def test_survey_global_opencode_scope_reported_separately(self):
        from hooks.install import install_global_adapter

        book = self._book()
        self._install(book)
        install_global_adapter("opencode", config_dir=self.xdg)
        res = self._survey(book, client_config_dir=self.xdg)
        g = res["global_opencode"]
        self.assertTrue(g["present"], g)
        self.assertTrue(g["managed"], g)
        self.assertEqual(g["scope"], "global")
        self.assertFalse(res["migration_needed"], res)  # the global adapter is book-independent
        self.assertEqual(g["migration_needed"], False, g)


# ---------------------------------------------------------------------------
# 2. CLI dry-run — report-only by default
# ---------------------------------------------------------------------------

class TestMigrateHooksDryRunCLI(_BookFixture):
    def test_cli_dry_run_reports_without_any_write(self):
        book = self._book()
        self._old_binding(book)
        cfg = book / _CFG_REL["claude-code"]
        before = _sha_file(cfg)
        proc = self._cli(book, "--dry-run", "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("status"), "OK", data)
        self.assertTrue(data.get("dry_run"), data)
        self.assertFalse(data.get("applied"), data)
        self.assertEqual(data.get("changed_configs"), [], data)
        self.assertEqual(data.get("records_total", -1), 0, data)  # dry-run changes NOTHING
        survey = data.get("survey") or {}
        self.assertEqual((survey.get("harnesses") or {}).get("claude-code", {}).get("state"),
                         "old_package_binding", survey)
        self.assertEqual(before, _sha_file(cfg))

    def test_cli_default_is_report_only_and_flags_are_exclusive(self):
        book = self._book()
        self._old_binding(book)
        cfg = book / _CFG_REL["claude-code"]
        before = _sha_file(cfg)
        proc_default = self._cli(book, "--json")  # NO flags: default = report-only
        self.assertEqual(proc_default.returncode, 0, proc_default.stdout + proc_default.stderr)
        data = json.loads(proc_default.stdout)
        self.assertTrue(data.get("dry_run"), data)
        self.assertFalse(data.get("applied"), data)
        self.assertEqual(before, _sha_file(cfg))
        proc_both = self._cli(book, "--dry-run", "--apply", "--json")
        self.assertEqual(proc_both.returncode, 2, proc_both.stdout + proc_both.stderr)
        self.assertEqual(before, _sha_file(cfg))

    def test_cli_missing_target_is_an_error(self):
        env = dict(os.environ)
        env["ATTIC_ALLOW_WRITE"] = ""
        env["XDG_CONFIG_HOME"] = str(self.xdg)
        proc = subprocess.run(
            [sys.executable, str(PRODUCT / "hooks" / "install.py"), "migrate-hooks", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, env=env,
        )
        self.assertNotEqual(proc.returncode, 0)


# ---------------------------------------------------------------------------
# 3. Apply — confirmable migration with preservation + restore-on-error
# ---------------------------------------------------------------------------

class TestMigrateHooksApply(_BookFixture):
    def test_apply_rebinds_preserving_foreign_order_settings_interpreter(self):
        book = self._book()
        local_dispatch, old_posix = self._old_binding(book)
        marker = self._add_foreign(book)
        # Interpreter variation: owned commands switch to python3 BEFORE migration.
        n_interp = _rewrite_owned(
            book, "claude-code", lambda t: t.replace('python "', 'python3 "', 1)
        )
        self.assertGreater(n_interp, 0)
        cfg = book / _CFG_REL["claude-code"]
        data_before = json.loads(cfg.read_text(encoding="utf-8"))
        foreign_before = json.dumps(
            [e for e in data_before["hooks"]["PreToolUse"] if not any(
                h.get("_owner") == "meta-pc-corp" for h in e.get("hooks", []) if isinstance(h, dict))],
            sort_keys=True,
        )
        events_before = list(data_before["hooks"].keys())

        res = self._migrate(book, apply=True, client_config_dir=self.xdg)
        self.assertEqual(res.get("status"), "OK", res)
        self.assertTrue(res.get("applied"), res)
        changed = [Path(str(p)).as_posix().replace("\\", "/") for p in res.get("changed_configs", [])]
        self.assertTrue(
            any(c.endswith(_CFG_REL["claude-code"]) for c in changed),
            f"claude config not in changed_configs: {changed}",
        )
        self.assertGreater(res.get("records_total", 0), 0, res)
        backup = Path(str(res.get("backup_dir")))
        self.assertTrue(backup.is_dir(), res)
        self.assertIn(".attic/runtime", backup.as_posix().replace("\\", "/"), res)  # Git-excluded zone

        data_after = json.loads(cfg.read_text(encoding="utf-8"))
        owned_cmds = [node[key] for node, key in _owned_command_nodes(data_after)]
        self.assertTrue(owned_cmds)
        for cmd in owned_cmds:
            self.assertNotIn(old_posix, cmd)
            self.assertIn(local_dispatch.as_posix(), cmd)
            self.assertTrue(cmd.startswith("python3 "), cmd)  # interpreter preserved
            if "--event pre-tool-use" in cmd:
                self.assertIn("--red-policy ask", cmd)  # red_policy preserved
        foreign_after = json.dumps(
            [e for e in data_after["hooks"]["PreToolUse"] if not any(
                h.get("_owner") == "meta-pc-corp" for h in e.get("hooks", []) if isinstance(h, dict))],
            sort_keys=True,
        )
        self.assertEqual(foreign_before, foreign_after)  # third-party byte-identical
        self.assertIn(marker, cfg.read_text(encoding="utf-8"))
        self.assertEqual(data_after["customSetting"], {"keep": "me"})  # settings preserved
        self.assertEqual(list(data_after["hooks"].keys()), events_before)  # order preserved

        survey = self._survey(book, client_config_dir=self.xdg)
        self.assertEqual(survey["harnesses"]["claude-code"]["state"], "canonical_local", survey)
        self.assertFalse(survey["migration_needed"], survey)

    def test_apply_missing_runtime_never_rebinds_restore_proposed(self):
        book = self._book()
        local_dispatch, _old = self._old_binding(book)
        local_dispatch.unlink()  # runtime copy missing -> restore FIRST, never rebind
        cfg = book / _CFG_REL["claude-code"]
        before = _sha_file(cfg)
        res = self._migrate(book, apply=True, client_config_dir=self.xdg)
        self.assertEqual(before, _sha_file(cfg))  # zero writes on the unverified target
        self.assertEqual(res.get("changed_configs"), [], res)
        self.assertEqual(res.get("records_total", 1), 0, res)
        self.assertTrue(str(res.get("next_step") or ""), res)
        self.assertIn("install", str(res["next_step"]), res)  # canonical restore named

    def test_apply_dangling_path_rebinds_when_runtime_healthy(self):
        book = self._book()
        self._install(book)
        local_dispatch = (book / ".attic" / "hooks" / "dispatch.py").resolve()
        gone = (self.tmp / "gone" / "dispatch.py").resolve().as_posix()
        _rewrite_owned(book, "claude-code", lambda t: t.replace(local_dispatch.as_posix(), gone))
        res = self._migrate(book, apply=True, client_config_dir=self.xdg)
        self.assertEqual(res.get("status"), "OK", res)
        self.assertGreater(res.get("records_total", 0), 0, res)
        cfg_text = (book / _CFG_REL["claude-code"]).read_text(encoding="utf-8")
        self.assertNotIn(gone, cfg_text)
        self.assertIn(local_dispatch.as_posix(), cfg_text)
        survey = self._survey(book, client_config_dir=self.xdg)
        self.assertEqual(survey["harnesses"]["claude-code"]["state"], "canonical_local", survey)

    def test_apply_restores_affected_configs_on_error(self):
        from unittest import mock

        import hooks.install as install_mod

        book = self._book()
        self._old_binding(book, "claude-code")
        # Second config also old-bound; the write for .codex is INJECTED to fail.
        self._install(book, "codex")
        local_codex = (book / ".attic" / "hooks" / "dispatch.py").resolve()
        _old2, old2_posix = _make_old_package(self.tmp / "old2")
        _rewrite_owned(book, "codex", lambda t: t.replace(local_codex.as_posix(), old2_posix))

        claude_cfg = book / _CFG_REL["claude-code"]
        codex_cfg = book / _CFG_REL["codex"]
        claude_before = _sha_file(claude_cfg)
        codex_before = _sha_file(codex_cfg)

        real_atomic = install_mod.atomic_write_text

        def flaky(path, text, *a, **k):
            if Path(str(path)).parent.name == ".codex" and ".attic" not in str(path):
                raise OSError("injected write failure (test)")
            return real_atomic(path, text, *a, **k)

        with mock.patch.object(install_mod, "atomic_write_text", flaky):
            res = self._migrate(book, apply=True, client_config_dir=self.xdg)

        self.assertEqual(res.get("status"), "ROLLED_BACK", res)
        self.assertTrue(res.get("restored"), res)
        self.assertEqual(claude_before, _sha_file(claude_cfg))  # affected config restored
        self.assertEqual(codex_before, _sha_file(codex_cfg))    # failed config untouched

    def test_apply_idempotent_zero_records(self):
        book = self._book()
        self._old_binding(book)
        res1 = self._migrate(book, apply=True, client_config_dir=self.xdg)
        self.assertEqual(res1.get("status"), "OK", res1)
        self.assertGreater(res1.get("records_total", 0), 0, res1)
        codex_cfg = book / _CFG_REL["codex"]
        self.assertFalse(codex_cfg.exists())  # absent client NEVER installed by apply
        res2 = self._migrate(book, apply=True, client_config_dir=self.xdg)
        self.assertEqual(res2.get("status"), "OK", res2)
        self.assertEqual(res2.get("records_total", 1), 0, res2)  # zero records on re-migration
        self.assertEqual(res2.get("changed_configs"), [], res2)
        self.assertIsNone(res2.get("backup_dir"), res2)  # nothing changed -> nothing saved

    def test_apply_never_prints_whole_config(self):
        book = self._book()
        self._old_binding(book)
        marker = self._add_foreign(book)
        proc = self._cli(book, "--apply", "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(marker, proc.stdout)  # foreign config content NEVER printed
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("status"), "OK", data)
        self.assertNotIn("customSetting", json.dumps(data.get("survey") or {}), data)


# ---------------------------------------------------------------------------
# 4. Adapters — global OpenCode independence + the separate duplication mechanism
# ---------------------------------------------------------------------------

class TestMigrateHooksAdapters(_BookFixture):
    def test_local_apply_never_touches_global_plugin(self):
        from hooks.install import install_global_adapter

        book = self._book()
        self._old_binding(book)
        install_global_adapter("opencode", config_dir=self.xdg)
        global_plugin = self.xdg / "plugins" / "meta-pc-corp.js"
        self.assertTrue(global_plugin.is_file())
        global_before = _sha_file(global_plugin)
        res = self._migrate(book, apply=True, client_config_dir=self.xdg)
        self.assertEqual(res.get("status"), "OK", res)
        self.assertEqual(global_before, _sha_file(global_plugin))  # global stays book-independent
        survey = res.get("survey") or {}
        self.assertTrue((survey.get("global_opencode") or {}).get("present"), survey)

    def test_duplicate_adapters_point_to_the_separate_consent_mechanism(self):
        book = self._book()
        self._old_binding(book)
        self._install(book, "opencode")  # local client copy -> duplication with global
        from hooks.install import install_global_adapter

        install_global_adapter("opencode", config_dir=self.xdg)
        global_plugin = self.xdg / "plugins" / "meta-pc-corp.js"
        local_plugin = book / _CFG_REL["opencode"]
        global_before = _sha_file(global_plugin)
        local_before = _sha_file(local_plugin)
        res = self._migrate(book, apply=True, client_config_dir=self.xdg)
        survey = res.get("survey") or {}
        adapters = survey.get("adapters") or {}
        self.assertEqual(adapters.get("duplicate_verdict"), "DUPLICATE", adapters)
        # migrate-hooks NEVER runs the adapter migration under its own implicit
        # permission: both copies stay untouched; the report names the separate
        # consent-gated mechanism.
        self.assertEqual(global_before, _sha_file(global_plugin), res)
        self.assertEqual(local_before, _sha_file(local_plugin), res)
        next_step = str(res.get("next_step") or survey.get("next_step") or "")
        self.assertIn("--migrate-adapters", next_step, res)
        self.assertIn("update_attic", next_step, res)


# ---------------------------------------------------------------------------
# 5. Wiring — verify / check / inspect surface the migration report
# ---------------------------------------------------------------------------

class TestMigrateHooksWiring(_BookFixture):
    def test_verify_marks_needs_migration(self):
        from hooks.install import verify_harness

        book = self._book()
        self._old_binding(book)
        res = verify_harness(book, "claude-code")
        migration = res.get("migration")
        self.assertIsInstance(migration, dict, res)
        self.assertTrue(migration.get("needed"), migration)
        self.assertIn("migrate-hooks", str(migration.get("command") or ""), migration)

        canonical = self._book("canonical")
        self._install(canonical)
        res2 = verify_harness(canonical, "claude-code")
        migration2 = res2.get("migration")
        self.assertIsInstance(migration2, dict, res2)
        self.assertFalse(migration2.get("needed"), migration2)

    def test_check_update_surfaces_hooks_migration(self):
        from scripts.update_attic import check_update

        book = self._book()
        self._old_binding(book)
        res = check_update(book, PRODUCT)
        self.assertIn("hooks_migration", res, res)
        survey = res["hooks_migration"]
        self.assertEqual(
            (survey.get("harnesses") or {}).get("claude-code", {}).get("state"),
            "old_package_binding", survey,
        )

    def test_inspect_surfaces_hooks_migration(self):
        from scripts.inspect_attic import inspect_workspace

        book = self._book()
        self._old_binding(book)
        res = inspect_workspace(book)
        self.assertIn("hooks_migration", res, res)
        survey = res["hooks_migration"]
        self.assertEqual(
            (survey.get("harnesses") or {}).get("claude-code", {}).get("state"),
            "old_package_binding", survey,
        )


if __name__ == "__main__":
    unittest.main()