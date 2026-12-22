"""Contract tests for cross-process attic locking (scripts/_common.py attic_lock).

Covers: lockfile location/content, reentrancy (nested + mutator-internal),
live-PID blocking/timeout, stale reclaim (dead PID, TTL expiry, corrupted
content, foreign host), ownership-safe release, parameter validation,
read-only paths never locking, mutator integration, and the mandatory
6-process concurrent-writer stress test with zero-lost-update assertions.

Windows-compatible: subprocess-based stress (no fork), ctypes PID liveness.
"""
import contextlib
import datetime
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

# A13 W7 family: the real callables, captured before any injection (probe E).
_PATH_IS_DIR = Path.is_dir
_OS_STAT = os.stat

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts._common import (  # noqa: E402  (RED: names do not exist yet)
    AtticLock,
    AtticLockTimeout,
    attic_lock,
    workspace_lock,
)
from scripts.compact_memory import compact_experience  # noqa: E402
from scripts.record_exp import record_entry  # noqa: E402

LOCK_RELPATH = Path(".attic") / "runtime" / "attic.lock"


def _lock_path(root: Path) -> Path:
    return root / LOCK_RELPATH


def _write_lock_file(root: Path, pid: int, host: str | None = None, acquired_at: str | None = None) -> None:
    lock_dir = _lock_path(root).parent
    lock_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "pid": pid,
        "host": host if host is not None else socket.gethostname(),
        "acquired_at": acquired_at if acquired_at is not None else _now_iso(),
    }
    _lock_path(root).write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hours_ago_iso(hours: float) -> str:
    moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_lock_payload(root: Path) -> dict:
    return json.loads(_lock_path(root).read_text(encoding="utf-8"))


def _spawn_sleeper(seconds: int = 30) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"])


_SOLUTIONS_HEADER = (
    "# Verified Solutions\n\n"
    "Record repeatable, verified fixes via `.attic/scripts/record_exp.py --kind solution`.\n\n"
    "| Date | Category | Target | Problem | Verified Solution |\n"
    "| --- | --- | --- | --- | --- |\n"
)

_STRESS_CHILD = r"""
import sys
from pathlib import Path

root = Path(sys.argv[1])
worker = int(sys.argv[2])
sys.path.insert(0, sys.argv[3])

from scripts.record_exp import record_entry
from scripts.compact_memory import compact_experience

for j in range(4):
    record_entry(
        root,
        kind="solution",
        category="stress",
        target="tools/scripts/w{0}.py".format(worker),
        summary="stress sum w{0}e{1}".format(worker, j),
        outcome="stress out w{0}e{1}".format(worker, j),
        date_str="2026-12-18",
    )
if worker < 3:
    compact_experience(root, max_rows=10, keep_rows=5, dry_run=False, month_stamp="202612")
print("WORKER-{0}-OK".format(worker))
"""


class TestAtticLockUnit(unittest.TestCase):
    def test_lockfile_location_and_content_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            with attic_lock(root):
                self.assertTrue(_lock_path(root).is_file())
                payload = _read_lock_payload(root)
                self.assertEqual(payload["pid"], os.getpid())
                self.assertEqual(payload["host"], socket.gethostname())
                datetime.datetime.strptime(payload["acquired_at"], "%Y-%m-%dT%H:%M:%SZ")
            self.assertFalse(_lock_path(root).exists())

    def test_nested_acquire_is_reentrant_and_release_is_depth_ordered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            outer = attic_lock(root)
            outer.acquire()
            self.assertTrue(_lock_path(root).is_file())
            started = time.monotonic()
            inner = attic_lock(root)
            inner.acquire()  # must not block: same process is reentrant
            self.assertLess(time.monotonic() - started, 2.0)
            inner.release()
            self.assertTrue(_lock_path(root).is_file(), "inner release dropped the outer holder's lock")
            outer.release()
            self.assertFalse(_lock_path(root).exists())

    def test_live_foreign_pid_blocks_until_timeout_then_reclaims_when_dead(self):
        sleeper = _spawn_sleeper()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / ".attic").mkdir()
                _write_lock_file(root, sleeper.pid)
                started = time.monotonic()
                with self.assertRaises(AtticLockTimeout) as ctx:
                    with attic_lock(root, timeout=0.3, poll=0.05):
                        pass
                elapsed = time.monotonic() - started
                self.assertGreaterEqual(elapsed, 0.25)
                self.assertLess(elapsed, 10.0)
                self.assertIn("attic lock", str(ctx.exception))
                self.assertTrue(_lock_path(root).is_file(), "timeout must not steal a live holder's lock")
                sleeper.terminate()
                sleeper.wait(timeout=10)
                with attic_lock(root, timeout=2.0, poll=0.05):
                    pass  # dead-PID reclaim
                self.assertFalse(_lock_path(root).exists())
        finally:
            if sleeper.poll() is None:
                sleeper.terminate()
                sleeper.wait(timeout=10)

    def test_dead_pid_lock_is_reclaimed_immediately(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=10)
        dead_pid = proc.pid
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            _write_lock_file(root, dead_pid)
            with attic_lock(root, timeout=1.0, poll=0.05):
                payload = _read_lock_payload(root)
                self.assertEqual(payload["pid"], os.getpid())

    def test_ttl_expiry_reclaims_even_with_live_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            old_stamp = _hours_ago_iso(2.0)
            _write_lock_file(root, os.getpid(), acquired_at=old_stamp)
            with attic_lock(root, timeout=1.0, stale_ttl=60, poll=0.05):
                payload = _read_lock_payload(root)
                self.assertEqual(payload["pid"], os.getpid())
                self.assertNotEqual(payload["acquired_at"], old_stamp)

    def test_corrupted_and_empty_and_bad_schema_locks_are_reclaimed(self):
        variants = (
            "not json {{{",
            "",
            json.dumps({"pid": "abc", "host": "H", "acquired_at": "nope"}),
            json.dumps({"pid": 0, "host": "H", "acquired_at": _now_iso()}),
        )
        for idx, content in enumerate(variants):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / ".attic").mkdir()
                _lock_path(root).parent.mkdir(parents=True, exist_ok=True)
                _lock_path(root).write_text(content, encoding="utf-8")
                with self.subTest(variant=idx):
                    with attic_lock(root, timeout=2.0, poll=0.05):
                        self.assertEqual(_read_lock_payload(root)["pid"], os.getpid())
                    self.assertFalse(_lock_path(root).exists())

    def test_c3a_foreign_release_is_noop_holder_intact(self):
        """v1.4 A12 §2 (C3(a), release h-83a61288a7ba): a FOREIGN AtticLock
        instance on the same path that NEVER acquired must NOT decrement the
        holder's depth or unlink the lockfile — the A11 P3 probe showed the
        holder's lock destroyed while holder.held=True (the PID guard is
        same-process-blind). Post-fix the foreign release is a NO-OP and the
        holder's own release still works exactly once."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            holder = attic_lock(root)
            holder.acquire()
            self.assertTrue(_lock_path(root).is_file())
            foreign = attic_lock(root)
            foreign.release()  # never acquired — must be a NO-OP
            self.assertTrue(holder.held, "foreign release cleared the holder")
            self.assertTrue(
                _lock_path(root).is_file(),
                "foreign release destroyed the holder's lockfile",
            )
            holder.release()
            self.assertFalse(_lock_path(root).exists())

    def test_c3a_corrupt_non_utf8_lockfile_does_not_crash(self):
        """v1.4 A12 §2 (the P4 clamp RIDES C3(a)): a non-UTF8 lockfile must
        NOT raise UnicodeDecodeError out of _inspect_lock_file (the A11 P4
        probe: «clamps all CLI»); the corrupt file is reclaimed like any
        other stale state and the acquisition proceeds."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            _lock_path(root).parent.mkdir(parents=True, exist_ok=True)
            _lock_path(root).write_bytes(b"\xff\xfe\x00not-utf8\x00")
            with attic_lock(root, timeout=2.0, poll=0.05):
                self.assertEqual(_read_lock_payload(root)["pid"], os.getpid())
            self.assertFalse(_lock_path(root).exists())

    def test_foreign_host_lock_waits_until_ttl_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            _write_lock_file(root, os.getpid(), host="OTHER-HOST")
            with self.assertRaises(AtticLockTimeout):
                with attic_lock(root, timeout=0.2, stale_ttl=60, poll=0.05):
                    pass
            _write_lock_file(root, os.getpid(), host="OTHER-HOST", acquired_at=_hours_ago_iso(2.0))
            with attic_lock(root, timeout=1.0, stale_ttl=60, poll=0.05):
                self.assertEqual(_read_lock_payload(root)["host"], socket.gethostname())

    def test_release_never_steals_a_hijacked_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            lock = attic_lock(root)
            lock.acquire()
            _write_lock_file(root, 424242)  # simulate TTL-theft by another holder
            lock.release()
            self.assertTrue(_lock_path(root).is_file(), "release deleted a lock it no longer owns")
            _lock_path(root).unlink()

    def test_release_without_acquire_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            AtticLock(root).release()  # must not raise, must not touch anything
            self.assertFalse(_lock_path(root).exists())

    def test_parameter_validation_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for kwargs in ({"timeout": -1}, {"stale_ttl": 0}, {"poll": 0}, {"poll": -0.5}):
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(ValueError):
                        attic_lock(root, **kwargs)

    def test_timeout_is_an_oserror_for_cli_fail_closed_flow(self):
        self.assertTrue(issubclass(AtticLockTimeout, OSError))

    def test_two_workspaces_lock_independently_no_cross_deadlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root_a = Path(tmp) / "a"
            root_b = Path(tmp) / "b"
            for r in (root_a, root_b):
                (r / ".attic").mkdir(parents=True)
            with attic_lock(root_a), attic_lock(root_b):
                self.assertTrue(_lock_path(root_a).is_file())
                self.assertTrue(_lock_path(root_b).is_file())
            self.assertFalse(_lock_path(root_a).exists())
            self.assertFalse(_lock_path(root_b).exists())

    def test_workspace_lock_decorator_pass_through_and_lock_branches(self):
        @workspace_lock
        def mutate(root):
            return "done"

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            self.assertEqual(mutate(missing), "done")
            self.assertFalse(missing.exists(), "pass-through must not create the root")

            bare = Path(tmp) / "bare"
            bare.mkdir()
            self.assertEqual(mutate(bare), "done")
            self.assertFalse((bare / ".attic").exists(), "bare root must not be locked or scaffolded")

            ws = Path(tmp) / "ws"
            (ws / ".attic").mkdir(parents=True)
            self.assertEqual(mutate(ws), "done")
            self.assertFalse(_lock_path(ws).exists(), "lock must be released after the call")


class TestReadOnlyPathsDoNotLock(unittest.TestCase):
    def test_read_only_calls_never_create_lock_state(self):
        from scripts.build_index import build_index, collect_book_state
        from scripts.curate_inbox import scan_inbox_and_drafts
        from scripts.triage_incident import check_tasks

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "experience").mkdir()
            (root / "inbox").mkdir()

            collect_book_state(root)
            scan_inbox_and_drafts(root)
            check_tasks(root)
            build_index(root, write=False)

            self.assertFalse(_lock_path(root).exists(), "read-only path took the lock")
            self.assertFalse((_lock_path(root).parent).exists(), "read-only path created lock state")


class TestMutatorIntegration(unittest.TestCase):
    def test_record_entry_locks_and_releases_on_attic_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            result = record_entry(
                root,
                kind="solution",
                category="unit",
                target="tools/scripts/x.py",
                summary="unit summary",
                outcome="unit outcome",
                date_str="2026-12-18",
            )
            self.assertEqual(result["status"], "OK")
            self.assertFalse(_lock_path(root).exists(), "lock leaked after record_entry")
            self.assertTrue((root / "experience" / "solutions.md").is_file())
            self.assertTrue((root / ".attic" / "index.md").is_file(), "index refresh should run under the lock")

    def test_compact_dry_run_never_locks_and_apply_leaves_no_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            (root / "experience").mkdir()
            rows = "".join(
                f"| 2026-12-1{i % 9 + 1} | [unit] | t{i}.py | summary {i} | outcome {i} |\n"
                for i in range(12)
            )
            (root / "experience" / "solutions.md").write_text(_SOLUTIONS_HEADER + rows, encoding="utf-8")

            dry = compact_experience(root, max_rows=10, keep_rows=5, dry_run=True, month_stamp="202612")
            self.assertEqual(dry["status"], "DRY_RUN")
            self.assertFalse(_lock_path(root).exists(), "dry run took the lock")

            applied = compact_experience(root, max_rows=10, keep_rows=5, dry_run=False, month_stamp="202612")
            self.assertEqual(applied["status"], "COMPACTED")
            self.assertEqual(applied["total_rotated"], 7)
            self.assertFalse(_lock_path(root).exists(), "lock leaked after compact apply")
            self.assertTrue((root / "archive" / "experience" / "solutions_202612.md").is_file())


class TestStressConcurrentWriters(unittest.TestCase):
    """Mandatory backlog §3 stress test: 6 OS processes, zero lost updates.

    Each worker appends 4 uniquely marked experience rows through the locked
    record_entry path; workers 0-2 additionally run a locked compaction pass
    (rotate-to-archive) while the others keep appending. Serialization under
    attic_lock must guarantee every marker exists exactly once across
    experience/solutions.md + archive/experience/solutions_202612.md.
    """

    def test_six_processes_concurrent_writers_zero_lost_updates(self):
        workers = 6
        per_worker = 4
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()

            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", _STRESS_CHILD, str(root), str(i), str(REPO_ROOT)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                for i in range(workers)
            ]
            outputs = []
            for i, proc in enumerate(procs):
                stdout, stderr = proc.communicate(timeout=180)
                outputs.append((i, proc.returncode, stdout, stderr))

            for i, rc, stdout, stderr in outputs:
                self.assertEqual(rc, 0, f"worker {i} failed:\n{stdout}\n{stderr}")
                self.assertIn(f"WORKER-{i}-OK", stdout)

            solutions_path = root / "experience" / "solutions.md"
            archive_path = root / "archive" / "experience" / "solutions_202612.md"
            self.assertTrue(solutions_path.is_file())
            combined = solutions_path.read_text(encoding="utf-8")
            if archive_path.is_file():
                combined += "\n" + archive_path.read_text(encoding="utf-8")

            lost_update_count = 0
            for w in range(workers):
                for j in range(per_worker):
                    for prefix in ("stress sum", "stress out"):
                        marker = f"{prefix} w{w}e{j}"
                        if combined.count(marker) != 1:
                            lost_update_count += 1
            self.assertEqual(
                lost_update_count,
                0,
                f"lost or duplicated updates: {lost_update_count} marker(s) not present exactly once",
            )


class TestWorkspaceLockW7FailClosed(unittest.TestCase):
    """v1.4 A13 §2 W7 (adjudication h-893018268979, conditions (a)–(e)):
    the ``workspace_lock`` engagement check must FAIL CLOSED on a transient
    stat failure — unlocked execution on a stat we cannot verify is the W7
    fail-open — while the designed passthrough for confirmed absence
    (FileNotFoundError / NotADirectoryError → unlocked pass on uninitialized
    roots) is PRESERVED (condition (a)).

    Evidence status (condition (e)): the production transient itself was
    never observed (probe B3: 0/6000 forced stat failures) — W7 stays
    HYPOTHESIS-labeled; the hardening rides the fail-closed/fail-open
    asymmetry plus code-shape consistency, NOT demonstrated causality.

    Injection mechanism (probe D + probe E, OS-temp a13-probe-d/e-*): on
    py3.14 ``Path.is_dir()`` routes through ``os.path.isdir`` but the stat
    underneath is a C builtin invisible to ``os.stat`` patches (probe D), so
    a single-level injection cannot reach the pre-fix read point. The
    transient is therefore injected at BOTH read points: ``Path.is_dir`` →
    False for the target (simulates the C-builtin swallow = the pre-fix
    fail-open shape) and ``os.stat`` → raise for the target (drives the
    post-fix explicit-stat read point). ``Path.resolve()`` survives
    os.stat injection (probe E (d)), so root-targeted injection is faithful
    too. Scope: no other lock-core changes this wave (condition (d)).
    """

    def _make_root(self, tmp: str, initialized: bool = True) -> Path:
        root = Path(tmp) / "ws"
        if initialized:
            (root / ".attic").mkdir(parents=True)
        else:
            root.mkdir()
        return root

    @contextlib.contextmanager
    def _transient_stat_failure(self, root: Path, exc: OSError, on: str = "attic"):
        """Dual-level transient-stat injection (see class docstring).

        ``on="attic"`` targets ``<resolved-root>/.attic``; ``on="root"``
        targets the resolved root itself. Both read points see the same
        target: is_dir → False (pre-fix swallow simulation), os.stat → raise
        (post-fix fail-closed driver).
        """
        resolved = Path(root).resolve()
        target = str(resolved if on == "root" else resolved / ".attic").lower()

        def fake_isdir(self):
            if str(self).lower() == target:
                return False
            return _PATH_IS_DIR(self)

        def fake_stat(path, *args, **kwargs):
            if str(path).lower() == target:
                raise exc
            return _OS_STAT(path, *args, **kwargs)

        with mock.patch.object(Path, "is_dir", fake_isdir), \
                mock.patch("os.stat", side_effect=fake_stat):
            yield

    def test_w7_transient_attic_stat_failure_fails_closed(self):
        """Transient OSError on the ``.attic`` engagement stat → fail-closed
        raise; ``fn`` must NOT execute unlocked (RED pre-fix: the swallow
        downgrades to passthrough and fn runs)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            ran = []

            @workspace_lock
            def mutate(r):
                ran.append(r)
                return "done"

            with self._transient_stat_failure(root, PermissionError(13, "transient sharing violation")):
                with self.assertRaises(OSError):
                    mutate(root)
            self.assertEqual(ran, [], "unlocked execution proceeded under a transient stat failure")

    def test_w7_transient_root_stat_failure_fails_closed(self):
        """Same fail-closed contract when the transient hits the ROOT stat."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            ran = []

            @workspace_lock
            def mutate(r):
                ran.append(r)
                return "done"

            with self._transient_stat_failure(root, PermissionError(13, "transient sharing violation"), on="root"):
                with self.assertRaises(OSError):
                    mutate(root)
            self.assertEqual(ran, [], "unlocked execution proceeded under a transient root stat failure")

    def test_w7_file_not_found_keeps_unlocked_passthrough(self):
        """Condition (a): confirmed absence → the DESIGNED unlocked passthrough
        (no raise, fn runs) — uninitialized-root validation stays the fn's job."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            calls = []

            @workspace_lock
            def mutate(r):
                calls.append(r)
                return "done"

            with self._transient_stat_failure(root, FileNotFoundError(2, "confirmed absence")):
                self.assertEqual(mutate(root), "done")
            self.assertEqual(len(calls), 1, "passthrough contract broken on FileNotFoundError")

    def test_w7_not_a_directory_keeps_unlocked_passthrough(self):
        """Condition (a): NotADirectoryError on the engagement stat → same
        designed passthrough class as FileNotFoundError."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            calls = []

            @workspace_lock
            def mutate(r):
                calls.append(r)
                return "done"

            with self._transient_stat_failure(root, NotADirectoryError(20, "not a directory")):
                self.assertEqual(mutate(root), "done")
            self.assertEqual(len(calls), 1, "passthrough contract broken on NotADirectoryError")

    def test_w7_initialized_root_still_locks_without_injection(self):
        """Control (no injection): engagement preserved — fn observes the
        lockfile inside the critical section; the hardening must not
        over-block the normal locked path."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            observed = []

            @workspace_lock
            def mutate(r):
                observed.append(_lock_path(r).is_file())
                return "done"

            self.assertEqual(mutate(root), "done")
            self.assertEqual(observed, [True], "engagement check broke the locked branch")
            self.assertFalse(_lock_path(root).exists(), "lock leaked after the call")

    def test_w7_bare_root_passes_through_without_injection(self):
        """Control (no injection): bare root → passthrough, nothing
        scaffolded, no lock state created."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp, initialized=False)
            calls = []

            @workspace_lock
            def mutate(r):
                calls.append(r)
                return "done"

            self.assertEqual(mutate(root), "done")
            self.assertEqual(len(calls), 1)
            self.assertFalse((root / ".attic").exists(), "passthrough scaffolded .attic")


class TestAtticLockCrossThreadExclusion(unittest.TestCase):
    """v1.4 A14 §2 (C3(b), audit L33 «проверено»): reentrancy is OWNER-THREAD,
    not process-wide. Probe a14-probe-c3b (OS-temp) confirmed the residual:
    pre-fix, thread B entered the critical section in 0.0s while thread A
    held (_LOCK_DEPTH was a path-keyed int depth — process-wide reentrancy).
    The audit's other C3 half (release() without a _held check) is ALREADY
    covered by the A12 C3(a) guard + its pins. Inter-process exclusion — the
    production concurrency model (the CLIs are single-threaded; the only
    threading use in scripts/ is the depth-dict mutex) — and same-thread
    reentrancy are UNCHANGED by this fix."""

    def _spawn_holder(self, root: Path, hold_s: float, events: dict) -> threading.Thread:
        def _hold():
            with attic_lock(root, timeout=5.0):
                events["entered"] = time.monotonic()
                time.sleep(hold_s)
                events["released"] = time.monotonic()

        t = threading.Thread(target=_hold, daemon=True)
        t.start()
        return t

    def _wait_for_owner(self, events: dict) -> None:
        deadline = time.monotonic() + 5.0
        while "entered" not in events and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertIn("entered", events, "owner thread never entered")

    def test_c3b_foreign_thread_waits_for_owner_release(self):
        """A FOREIGN thread of the same process must NOT enter while the
        owner thread holds — it enters only after the owner releases.
        RED pre-fix: instant reentry (elapsed ~0.0s, the probe shape)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            events: dict = {}
            holder = self._spawn_holder(root, hold_s=0.6, events=events)
            self._wait_for_owner(events)
            self.assertTrue(holder.is_alive(), "owner exited too early")

            started = time.monotonic()
            with attic_lock(root, timeout=5.0, poll=0.02):
                entered_at = time.monotonic() - started
            holder.join(timeout=5)
            self.assertGreaterEqual(
                entered_at,
                0.3,
                f"foreign thread entered after only {entered_at:.3f}s — the "
                "owner thread still held (C3(b) residual: process-wide "
                "reentrancy)",
            )

    def test_c3b_foreign_thread_times_out_while_owner_holds(self):
        """Bounded wait: the foreign thread raises AtticLockTimeout when the
        owner holds past its timeout; the owner's lock stays intact and the
        workspace is not wedged afterwards (fresh acquisition succeeds).
        RED pre-fix: instant reentry — no timeout ever raised."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".attic").mkdir()
            events: dict = {}
            holder = self._spawn_holder(root, hold_s=1.2, events=events)
            self._wait_for_owner(events)

            with self.assertRaises(AtticLockTimeout):
                with attic_lock(root, timeout=0.3, poll=0.02):
                    pass
            holder.join(timeout=5)
            self.assertFalse(_lock_path(root).exists(), "owner's lock vanished during the wait")
            # Not wedged: a fresh acquisition succeeds after the owner exits.
            with attic_lock(root, timeout=5.0, poll=0.02):
                self.assertTrue(_lock_path(root).is_file())
            self.assertFalse(_lock_path(root).exists())


if __name__ == "__main__":
    unittest.main()