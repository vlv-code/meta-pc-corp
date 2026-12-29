"""A45-W2 Maintenance Mode configuration pins (packet h-3e5ed3fe0135, report §3).

RED-first contract suite for the `Maintenance Mode:` directive — built on the
A44 W1 foundations (_write_routes.py mode consumer, work.md layer table).

W2 exit criterion (report §7): «Протестированы manual, automatic, старый
формат, отсутствующий файл, ошибки, повторный init и откат настройки» —
manual / automatic / old format / absent file / error shapes / re-init /
tune-switch rollback are ALL pinned here. The automatic option is OPENED to
users only after W3 readiness (mechanism built in W2, enforcement exposed in
W3) — these pins cover the MECHANISM: parse, init question (flag form),
inspect display, tune-only switching with pre-validation, route consumption.

Discipline mirrored from the Write Policy block (report §3):
- valid values: manual | automatic; ABSENT -> manual (also install without an
  explicitly chosen mode);
- EMPTY / REPEATED / CONTRADICTORY / UNKNOWN -> mode_error set, automatic
  authority BLOCKED, effective mode fails closed to manual (a policy error is
  NEVER consent);
- examples in fenced code blocks and prose comments never activate (the
  purpose-built HTML directive-carrier form does — mirroring the write-policy
  carrier);
- work.md ABSENT -> legacy inactive Write-Policy semantics, NO automatic
  authority;
- existing books are NEVER rewritten at update/re-init; switching rides the
  tune-attic plan machinery (validated BEFORE apply, preview + rollback);
- mode never changes the access profile and never grants direct edits.

Init question FORM decision (disclosed): FLAG --maintenance-mode (the
--red-policy non-interactive JSON-contract precedent); the verbatim operator
question lives in the init-attic skill text (the agent asks, the flag carries
the answer).

A42 registry self-sandboxing (H18 INFO-1): this module calls init_workspace
and wires tests/_registry_sandbox.py FROM BIRTH (the pin module auto-catches
unwired registrants).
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


def setUpModule() -> None:
    _reg_install()  # A42: FIRST line of the body (merge rule — never a second def)
    global _PREV_ATTIC_ALLOW_WRITE
    _PREV_ATTIC_ALLOW_WRITE = os.environ.get("ATTIC_ALLOW_WRITE")
    # Hermetic UNAUTHORIZED module: every sanctioned mutation below rides the
    # per-call confirm parameter (never the env override).
    os.environ["ATTIC_ALLOW_WRITE"] = ""
    os.environ.pop("ATTIC_ALLOW_RED_ZONE", None)


def tearDownModule() -> None:
    if _PREV_ATTIC_ALLOW_WRITE is None:
        os.environ.pop("ATTIC_ALLOW_WRITE", None)
    else:
        os.environ["ATTIC_ALLOW_WRITE"] = _PREV_ATTIC_ALLOW_WRITE
    _reg_restore()  # A42: LAST line of the body (merge rule)


WORK_MD = PRODUCT / "templates" / "policies" / "work.md"


def _init_book(root: Path, **kwargs) -> dict:
    from scripts.init_attic import init_workspace

    kwargs.setdefault("harness", "codex")
    res = init_workspace(root, **kwargs)
    if res.get("status") not in ("OK", "PARTIAL"):
        raise AssertionError(f"init_workspace failed: {res}")
    return res


def _book_mode_line(text: str, mode: str) -> str:
    """Insert/replace the live Maintenance Mode directive (fixture-stable
    before AND after the template ships the line)."""
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    done = False
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith("maintenance mode:"):
            if not done:
                out.append(f"Maintenance Mode: {mode}")
                done = True
            continue  # drop any additional (contradictory) occurrence
        out.append(line)
        if not done and stripped.lower().startswith("write policy:"):
            out.append(f"Maintenance Mode: {mode}")
            done = True
    if not done:
        out.append(f"Maintenance Mode: {mode}")
    return "\n".join(out)


def _raw_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestMaintenanceModeParse(unittest.TestCase):
    """Directive parsing (§3): values, legacy default, absent file, error
    shapes, fence/comment discipline."""

    def _spec(self, text: str):
        from scripts._workpolicy import parse_work_policy

        with tempfile.TemporaryDirectory(prefix="w2-parse-") as tmp:
            p = Path(tmp) / "work.md"
            p.write_text(text, encoding="utf-8")
            return parse_work_policy(p)

    def test_parse_valid_modes(self):
        from scripts._workpolicy import resolve_maintenance_mode

        spec = self._spec("# Policy\n\nWrite Policy: deny\nMaintenance Mode: automatic\n")
        self.assertIsNone(spec.policy_error, spec)
        self.assertEqual(spec.write_policy, "deny")
        self.assertEqual(spec.maintenance_mode, "automatic")
        self.assertIsNone(spec.mode_error)
        self.assertEqual(resolve_maintenance_mode(spec), "automatic")

        spec2 = self._spec("# Policy\n\nWrite Policy: deny\nMaintenance Mode: manual\n")
        self.assertEqual(spec2.maintenance_mode, "manual")
        self.assertEqual(resolve_maintenance_mode(spec2), "manual")

    def test_parse_old_format_and_absent_mode_default_manual(self):
        from scripts._workpolicy import resolve_maintenance_mode

        # Old format: Write Policy only — mode absent -> manual, no error.
        spec = self._spec("# Policy\n\nWrite Policy: deny\n")
        self.assertEqual(spec.write_policy, "deny")
        self.assertIsNone(spec.policy_error)
        self.assertIsNone(spec.maintenance_mode)
        self.assertIsNone(spec.mode_error)
        self.assertEqual(resolve_maintenance_mode(spec), "manual")

    def test_parse_missing_file_inactive_no_auto_authority(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        spec = parse_work_policy(Path(tempfile.gettempdir()) / "definitely-absent-work.md")
        self.assertIsNone(spec.policy_error)
        self.assertIsNone(spec.write_policy)
        self.assertEqual(
            resolve_maintenance_mode(spec), "manual",
            "absent work.md -> legacy inactive semantics, NO automatic authority",
        )

    def test_parse_error_shapes_fail_closed_to_manual(self):
        from scripts._workpolicy import resolve_maintenance_mode

        variants = {
            "empty": "Write Policy: deny\nMaintenance Mode:\n",
            "repeated": "Write Policy: deny\nMaintenance Mode: manual\nMaintenance Mode: manual\n",
            "contradictory": "Write Policy: deny\nMaintenance Mode: manual\nMaintenance Mode: automatic\n",
            "unknown": "Write Policy: deny\nMaintenance Mode: turbo\n",
        }
        for name, text in variants.items():
            with self.subTest(shape=name):
                spec = self._spec(text)
                self.assertIsNotNone(spec.mode_error, f"{name}: mode_error must be set")
                self.assertEqual(
                    resolve_maintenance_mode(spec), "manual",
                    f"{name}: automatic authority BLOCKED on a policy error",
                )
                # The Write Policy directive parses INDEPENDENTLY of mode errors.
                self.assertEqual(spec.write_policy, "deny", spec)
                self.assertIsNone(spec.policy_error, spec)

    def test_parse_fenced_and_prose_comment_examples_never_activate(self):
        from scripts._workpolicy import resolve_maintenance_mode

        fenced = (
            "Write Policy: deny\n"
            "Example format:\n"
            "```markdown\n"
            "Maintenance Mode: automatic\n"
            "```\n"
        )
        spec = self._spec(fenced)
        self.assertIsNone(spec.maintenance_mode, "fenced example must never activate")
        self.assertIsNone(spec.mode_error)
        self.assertEqual(resolve_maintenance_mode(spec), "manual")

        prose = (
            "Write Policy: deny\n"
            "<!-- example only: Maintenance Mode: automatic -->\n"
            "<!-- maintenance mode: automatic -->\n"
        )
        spec2 = self._spec(prose)
        self.assertIsNone(spec2.maintenance_mode, "prose comments must never activate")
        self.assertEqual(resolve_maintenance_mode(spec2), "manual")

    def test_parse_html_directive_carrier_mirrors_write_policy(self):
        from scripts._workpolicy import resolve_maintenance_mode

        carrier = "Write Policy: deny\n<!-- maintenance-mode: automatic -->\n"
        spec = self._spec(carrier)
        self.assertEqual(
            spec.maintenance_mode, "automatic",
            "the purpose-built HTML carrier form activates (write-policy mirror)",
        )
        self.assertEqual(resolve_maintenance_mode(spec), "automatic")


class TestMaintenanceModeInit(unittest.TestCase):
    """Init question (flag form): explicit choice deployed on FRESH init;
    re-init NEVER rewrites an existing book; invalid choice fails closed."""

    def _tmp_root(self) -> tuple[tempfile.TemporaryDirectory, Path]:
        tmp = tempfile.TemporaryDirectory(prefix="w2-init-")
        self.addCleanup(tmp.cleanup)
        return tmp, Path(tmp.name) / "attic"

    def test_init_fresh_explicit_automatic_deployed(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        _, root = self._tmp_root()
        res = _init_book(root, maintenance_mode="automatic")
        self.assertTrue(res.get("maintenance_mode_applied"), res)
        work = root / "policies" / "work.md"
        self.assertTrue(work.is_file())
        text = work.read_text(encoding="utf-8")
        self.assertIn("Maintenance Mode: automatic", text)
        spec = parse_work_policy(work)
        self.assertEqual(resolve_maintenance_mode(spec), "automatic")

    def test_init_fresh_default_and_explicit_manual(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        _, root = self._tmp_root()
        _init_book(root)  # no explicit mode -> template default manual
        work = root / "policies" / "work.md"
        self.assertEqual(resolve_maintenance_mode(parse_work_policy(work)), "manual")

        _, root2 = self._tmp_root()
        res2 = _init_book(root2, maintenance_mode="manual")
        self.assertTrue(res2.get("maintenance_mode_applied"), res2)
        self.assertEqual(
            resolve_maintenance_mode(parse_work_policy(root2 / "policies" / "work.md")),
            "manual",
        )

    def test_init_reinit_never_rewrites_existing_book(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        _, root = self._tmp_root()
        _init_book(root)
        work = root / "policies" / "work.md"
        original = work.read_text(encoding="utf-8")
        tuned = original + "\n<!-- TUNED-BOOK-MARKER: local explanation survives -->\n"
        work.write_text(tuned, encoding="utf-8")

        res = _init_book(root, maintenance_mode="automatic", write_confirm=True)
        after = work.read_text(encoding="utf-8")
        self.assertEqual(after, tuned, "re-init must NEVER rewrite an existing book")
        self.assertEqual(resolve_maintenance_mode(parse_work_policy(work)), "manual")
        self.assertFalse(res.get("maintenance_mode_applied"), res)
        note = str(res.get("maintenance_mode_note") or "")
        self.assertTrue(note, "the skipped choice must be disclosed honestly, not silently")

    def test_init_invalid_mode_fails_closed(self):
        from scripts.init_attic import init_workspace

        # House style at the init_workspace boundary: unknown hooks_mode /
        # access profile fail closed with an ERROR dict BEFORE any write —
        # the mode choice follows the same convention (the CLI argparse
        # choices guard the flag surface separately).
        tmp = tempfile.mkdtemp(prefix="w2-invalid-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        res = init_workspace(root, harness="codex", maintenance_mode="turbo")
        self.assertEqual(res.get("status"), "ERROR", res)
        self.assertEqual(res.get("rc"), 2, res)
        self.assertIn("maintenance", str(res.get("error", "")).lower(), res)

    def test_init_cli_flag_surface(self):
        tmp = tempfile.mkdtemp(prefix="w2-cli-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        proc = subprocess.run(
            [
                sys.executable, str(PRODUCT / "scripts" / "init_attic.py"),
                "--target", str(root), "--maintenance-mode", "automatic", "--json",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        work = root / "policies" / "work.md"
        self.assertTrue(work.is_file())
        self.assertIn("Maintenance Mode: automatic", work.read_text(encoding="utf-8"))


class TestMaintenanceModeInspect(unittest.TestCase):
    """Inspect shows policy_active and the effective mode SEPARATELY; absent
    work.md -> legacy inactive semantics with no automatic authority."""

    def _inspect(self, root: Path) -> dict:
        # The write-policy probe lives in the structural-drift inventory
        # (existing pin convention: test_inspect_and_init's _inventory).
        from scripts.inspect_attic import structural_drift_inventory

        return structural_drift_inventory(root)

    def _book(self, work_text: str | None) -> Path:
        tmp = tempfile.mkdtemp(prefix="w2-inspect-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root)
        work = root / "policies" / "work.md"
        if work_text is None:
            work.unlink()
        else:
            work.write_text(work_text, encoding="utf-8")
        return root

    def test_inspect_mode_shown_separately_from_policy(self):
        root = self._book(
            "Write Policy: deny\nMaintenance Mode: automatic\n"
        )
        info = self._inspect(root).get("write_policy") or {}
        self.assertEqual(info.get("state"), "deny", info)
        self.assertEqual(info.get("maintenance_mode"), "automatic", info)
        self.assertIsNone(info.get("maintenance_mode_error"), info)

    def test_inspect_absent_workmd_inactive_no_auto_authority(self):
        root = self._book(None)
        info = self._inspect(root).get("write_policy") or {}
        self.assertEqual(info.get("state"), "inactive", info)
        self.assertEqual(info.get("maintenance_mode"), "manual", info)
        self.assertIsNone(info.get("maintenance_mode_error"), info)

    def test_inspect_malformed_mode_surfaces_error_separately(self):
        root = self._book("Write Policy: deny\nMaintenance Mode: turbo\n")
        info = self._inspect(root).get("write_policy") or {}
        self.assertEqual(info.get("state"), "deny", info)
        self.assertEqual(info.get("maintenance_mode"), "manual", info)
        self.assertTrue(
            info.get("maintenance_mode_error"),
            "the malformed directive must surface as its own diagnostic",
        )


class TestMaintenanceModeTune(unittest.TestCase):
    """Tune-ONLY switching: the plan machinery validates the directive BEFORE
    apply (malformed/repeated refused with zero mutations) and the switch is
    reversible (rollback restores the old book)."""

    def _book(self) -> tuple[Path, tempfile.TemporaryDirectory]:
        tmp = tempfile.TemporaryDirectory(prefix="w2-tune-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "attic"
        _init_book(root)
        return root, tmp

    def _plan_file(self, tmp: tempfile.TemporaryDirectory, root: Path, new_text: str, plan_id: str = "tune-w2") -> Path:
        plan = {
            "plan_id": plan_id,
            "edits": [{"path": "policies/work.md", "content": new_text}],
        }
        p = Path(tmp.name) / f"{plan_id}.json"
        p.write_text(json.dumps(plan), encoding="utf-8")
        return p

    def _apply(self, root: Path, plan_file: Path) -> dict:
        from scripts.tune_attic import apply_tune_plan

        return apply_tune_plan(root, plan_file, confirm_sha256=_raw_sha256(plan_file), confirm=True)

    def test_tune_mode_switch_apply_and_rollback(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        root, tmp = self._book()
        work = root / "policies" / "work.md"
        original = work.read_text(encoding="utf-8")
        switched = _book_mode_line(original, "automatic")

        plan_file = self._plan_file(tmp, root, switched)
        applied = self._apply(root, plan_file)
        self.assertEqual(applied.get("status"), "APPLIED", applied)
        self.assertEqual(
            resolve_maintenance_mode(parse_work_policy(work)), "automatic",
        )

        from scripts.tune_attic import restore_tune_plan

        # confirm=True: this module runs hermetic-UNAUTHORIZED (the deny
        # book's Write-Policy gate applies to the rollback like any mutation;
        # the per-call confirm is the applicable authorization).
        restored = restore_tune_plan(root, plan_file, confirm=True)
        self.assertEqual(restored.get("status"), "RESTORED", restored)
        self.assertEqual(work.read_text(encoding="utf-8"), original)
        self.assertEqual(resolve_maintenance_mode(parse_work_policy(work)), "manual")

    def test_tune_rejects_malformed_mode_before_apply(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        root, tmp = self._book()
        work = root / "policies" / "work.md"
        before = work.read_text(encoding="utf-8")
        broken = _book_mode_line(before, "manual") + "\nMaintenance Mode: turbo\n"

        plan_file = self._plan_file(tmp, root, broken)
        res = self._apply(root, plan_file)
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertIn("maintenance", json.dumps(res).lower(), res)
        self.assertEqual(work.read_text(encoding="utf-8"), before, "zero mutations on refusal")
        self.assertEqual(resolve_maintenance_mode(parse_work_policy(work)), "manual")

    def test_tune_rejects_repeated_or_contradictory_mode(self):
        root, tmp = self._book()
        work = root / "policies" / "work.md"
        before = work.read_text(encoding="utf-8")
        doubled = _book_mode_line(before, "automatic") + "\nMaintenance Mode: manual\n"

        plan_file = self._plan_file(tmp, root, doubled)
        res = self._apply(root, plan_file)
        self.assertNotEqual(res.get("status"), "APPLIED", res)
        self.assertEqual(work.read_text(encoding="utf-8"), before, "zero mutations on refusal")


class TestMaintenanceModeRoutes(unittest.TestCase):
    """_write_routes.py becomes the mode-resolving consumer: route output
    mode = the effective mode; still NOT a grant."""

    def _book(self, mode: str | None) -> Path:
        tmp = tempfile.mkdtemp(prefix="w2-route-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root)
        work = root / "policies" / "work.md"
        text = work.read_text(encoding="utf-8")
        if mode is None:
            text = "\n".join(
                ln for ln in text.split("\n")
                if not ln.strip().lower().startswith("maintenance mode:")
            )
        else:
            text = _book_mode_line(text, mode)
        work.write_text(text, encoding="utf-8")
        return root

    def _route(self, root: Path) -> dict:
        from scripts._write_routes import decide_write_route

        return decide_write_route(root, action="write", paths=["knowledge/x.md"])

    def test_route_mode_resolves_effective_mode_not_a_grant(self):
        r_auto = self._route(self._book("automatic"))
        self.assertEqual(r_auto["mode"], "automatic", r_auto)
        self.assertEqual(
            r_auto["decision"], "plan_required",
            "mode resolution never changes the route decision (W3 owns enforcement)",
        )
        self.assertFalse(r_auto["direct_write"], r_auto)

        r_manual = self._route(self._book("manual"))
        self.assertEqual(r_manual["mode"], "manual", r_manual)

    def test_route_mode_error_falls_manual_with_diagnostic(self):
        tmp = tempfile.mkdtemp(prefix="w2-route-err-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp) / "attic"
        _init_book(root)
        work = root / "policies" / "work.md"
        work.write_text(
            work.read_text(encoding="utf-8") + "\nMaintenance Mode: turbo\n",
            encoding="utf-8",
        )
        r = self._route(root)
        self.assertEqual(r["mode"], "manual", r)
        self.assertTrue(
            any("maintenance" in d.lower() for d in r.get("diagnostics", [])),
            f"the blocked-automatic diagnostic must surface: {r}",
        )


class TestMaintenanceTemplate(unittest.TestCase):
    """The canonical template ships valid directives + documentation; the W1
    layer table survives."""

    def test_template_directives_valid_and_documented(self):
        from scripts._workpolicy import parse_work_policy, resolve_maintenance_mode

        text = WORK_MD.read_text(encoding="utf-8")
        spec = parse_work_policy(WORK_MD)
        self.assertIsNone(spec.policy_error, spec)
        self.assertEqual(spec.write_policy, "deny")
        self.assertEqual(spec.maintenance_mode, "manual")
        self.assertIsNone(spec.mode_error)
        self.assertEqual(resolve_maintenance_mode(spec), "manual")
        # Documentation: the mode section + the W1 layer table both present.
        self.assertIn("Maintenance Mode", text)
        self.assertIn("Layers and owners", text)
        # Directive discipline documented: the comment block names the mode values.
        self.assertIn("automatic", text.lower())


if __name__ == "__main__":
    unittest.main()