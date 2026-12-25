"""Shared stdlib-only helpers for meta-pc-corp scripts."""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import socket
import stat
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ATTIC_DIR = ".attic"
SCHEMA_VERSION = 1

#: A24 auditor finding #6a (v1.4 HANDOFF.ru.md §6): ONE delivery composition
#: shared by init AND update — dev-side tooling that NEVER ships into a
#: deployed book (the dist branch already excludes it; a book must not carry
#: it either). A remnant in an older book is REPORTED by check_update
#: (``legacy_components``), never silently kept as up-to-date nor deleted.
ATTIC_DELIVERY_EXCLUDED_SCRIPTS = frozenset({"sync_dist_branch.py"})


def is_attic_delivery_excluded(name: str) -> bool:
    """True when a scripts/ file name is outside the delivery composition
    (dev-side tooling — init must not deploy it, update must not manage it)."""
    return name in ATTIC_DELIVERY_EXCLUDED_SCRIPTS

_INT_RE = re.compile(r"^-?\d+$")


def normalize_relpath(path: str | Path, root: Path) -> str:
    """Resolve ``path`` relative to ``root``, reject traversal, return POSIX path."""
    raw = str(path).replace("\\", "/")
    if "\x00" in raw:
        raise ValueError("path contains NUL byte")
    root_res = Path(root).resolve()
    p = Path(raw)
    target = p.resolve() if p.is_absolute() else (root_res / p).resolve()
    rel = target.relative_to(root_res)
    return rel.as_posix()


def find_attic_root(start: Path | None = None) -> Path | None:
    """Walk upward from ``start`` (or cwd) looking for an attic workspace root."""
    base = Path.cwd() if start is None else Path(start)
    cur = base.resolve()
    if cur.is_file():
        cur = cur.parent
    for candidate in (cur, *cur.parents):
        if (candidate / ATTIC_DIR / "attic.json").is_file():
            return candidate
        if (candidate / "policies" / "boundaries.md").is_file() and (
            candidate / ATTIC_DIR
        ).is_dir():
            return candidate
    return None


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 LF text to ``path`` via sibling temp file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(str(tmp_path), str(target))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _strip_inline_comment(value: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(value):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or value[idx - 1].isspace():
                return value[:idx].rstrip()
    return value.strip()


def _parse_scalar(raw: str) -> object:
    val = raw.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        inner = val[1:-1]
        return inner.replace("''", "'")
    lower = val.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "~"):
        return None
    if _INT_RE.match(val):
        return int(val)
    return val


def _parse_inline_list(raw: str) -> list[object]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    items: list[object] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif ch == "," and not in_single and not in_double:
            token = "".join(buf).strip()
            if token:
                items.append(_parse_scalar(token))
            buf.clear()
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(_parse_scalar(tail))
    return items


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse leading YAML-like ``---`` frontmatter block and return ``(meta, body)``."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text

    meta: dict[str, object] = {}
    fm_lines = lines[1:end_idx]
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, raw_rest = line.split(":", 1)
        key = key.strip()
        val_str = _strip_inline_comment(raw_rest.strip())
        if not val_str:
            collected: list[object] = []
            j = i + 1
            while j < len(fm_lines):
                nxt = fm_lines[j].strip()
                if not nxt or nxt.startswith("#"):
                    j += 1
                    continue
                if nxt.startswith("- "):
                    item_raw = _strip_inline_comment(nxt[2:].strip())
                    collected.append(_parse_scalar(item_raw))
                    j += 1
                elif nxt == "-":
                    collected.append(None)
                    j += 1
                else:
                    break
            if collected:
                meta[key] = collected
                i = j
                continue
            meta[key] = None
            i += 1
            continue

        if val_str.startswith("[") and val_str.endswith("]"):
            meta[key] = _parse_inline_list(val_str)
        else:
            meta[key] = _parse_scalar(val_str)
        i += 1

    body = "\n".join(lines[end_idx + 1 :])
    return meta, body


def today_iso() -> str:
    """Return current UTC date as YYYY-MM-DD."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utc_now_iso() -> str:
    """Return current UTC timestamp as YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Cross-process attic locking (review-backlog §3) --------------------------
#
# Read/write classification: every MUTATING library operation listed in the
# backlog (§3: record_exp, compact_memory, triage_incident, curate_inbox,
# build_index, tune_attic, update_attic) serializes its critical section with
# ``attic_lock`` / ``workspace_lock``. READ-ONLY paths (collect_book_state,
# render_index_markdown, scan_*, check_*, analyze_*, inspect_*, dry-run
# compaction, ``build_index(write=False)``) NEVER take the lock and never
# create lock state.

DEFAULT_LOCK_TIMEOUT = 30.0
DEFAULT_LOCK_STALE_TTL = 60.0
DEFAULT_LOCK_POLL = 0.05

_HELD = "held"
_STALE = "stale"
_CORRUPT = "corrupt"

# Per-THREAD reentrancy registry (v1.4 A14 C3(b)): resolved lock path ->
# (owning thread id, acquisition depth). Reentrancy is owner-thread-scoped —
# a foreign thread of the same process WAITS, mirroring the cross-process
# mutual exclusion the lockfile path already provides.
_LOCK_DEPTH: dict[str, tuple[int, int]] = {}
_LOCK_DEPTH_MUTEX = threading.Lock()


class AtticLockTimeout(OSError):
    """A lock could not be acquired within its timeout.

    Subclasses ``OSError`` so CLI mains fail closed with rc 2 through their
    existing ``(ValueError, OSError, UnicodeDecodeError)`` handlers.
    """


def _pid_alive(pid: object) -> bool:
    """Best-effort liveness check; unverifiable states fail closed (alive)."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32)
            kernel32.GetExitCodeProcess.restype = ctypes.c_bool
            kernel32.GetExitCodeProcess.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            )
            handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not handle:
                # ERROR_INVALID_PARAMETER (87): no such process. Anything else
                # (e.g. access denied) fails closed: assume alive.
                return ctypes.get_last_error() != 87
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return True  # fail closed
                # OpenProcess succeeding is NOT a liveness signal on Windows:
                # a terminated process keeps its PID object (pid still
                # openable) while any handle — including the parent Popen's —
                # remains open. The exit code is the reliable signal:
                # STILL_ACTIVE (259) means running.
                return exit_code.value == 259
            finally:
                kernel32.CloseHandle(handle)
        except (OSError, ValueError):
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # EPERM and friends: the process exists
    return True


def _parse_lock_payload(raw: str) -> dict[str, object] | None:
    """Parse lockfile JSON; return ``None`` for any malformed/unusable payload."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return None
    host = data.get("host")
    if not isinstance(host, str) or not host:
        return None
    if not isinstance(data.get("acquired_at"), str):
        return None
    return data


def _lock_age_seconds(path: Path, data: dict[str, object] | None) -> float:
    """Age of the lock in seconds: from ``acquired_at`` when parseable, else mtime."""
    stamp = data.get("acquired_at") if isinstance(data, dict) else None
    if isinstance(stamp, str):
        try:
            acquired = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            return max(0.0, (datetime.now(timezone.utc) - acquired).total_seconds())
        except ValueError:
            pass
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return float("inf")


def _inspect_lock_file(path: Path, stale_ttl: float) -> str:
    """Classify an existing lockfile as ``_HELD`` / ``_STALE`` / ``_CORRUPT``.

    Unparseable content gets a short grace re-read (the creator writes right
    after ``O_EXCL`` creation); if it stays unparseable the verdict is
    ``_CORRUPT`` (reclaimable — prevents permanent deadlock on damaged files).
    Foreign-host locks fall back to the TTL backstop (local PID liveness is
    meaningless across hosts).
    """
    data: dict[str, object] | None = None
    for attempt in range(4):
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            # v1.4 A12 §2 (the P4 clamp rides C3(a)): vanished between the
            # exists-check and the read, OR non-UTF8 content — both are
            # reclaimable stale states; the UnicodeDecodeError leg retires the
            # «clamps all CLI» crash class from a corrupt lockfile.
            return _STALE
        data = _parse_lock_payload(raw)
        if data is not None:
            break
        if attempt < 3:
            time.sleep(0.02 * (attempt + 1))
    if data is None:
        return _CORRUPT
    if data.get("host") != socket.gethostname():
        return _STALE if _lock_age_seconds(path, data) > stale_ttl else _HELD
    if not _pid_alive(data.get("pid")):
        return _STALE
    if _lock_age_seconds(path, data) > stale_ttl:
        return _STALE  # TTL backstop for PID reuse and wedged-but-live holders
    return _HELD


class AtticLock:
    """Reentrant cross-process lock for one attic workspace.

    Lockfile ``<root>/.attic/runtime/attic.lock`` is created atomically with
    ``O_CREAT | O_EXCL`` carrying ``{"pid", "host", "acquired_at"}``. The lock
    is exclusive across processes and reentrant for the OWNING THREAD within
    one process (a depth registry keyed by the resolved lock path; v1.4 A14
    C3(b) — a foreign thread of the same process waits). Acquisition blocks up to
    ``timeout`` seconds, polling every ``poll`` seconds, reclaiming stale
    locks (dead same-host PID, ``stale_ttl`` expiry, corrupt payload) between
    attempts; on exhaustion it raises ``AtticLockTimeout``.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        timeout: float = DEFAULT_LOCK_TIMEOUT,
        stale_ttl: float = DEFAULT_LOCK_STALE_TTL,
        poll: float = DEFAULT_LOCK_POLL,
        lock_path: str | Path | None = None,
    ) -> None:
        for name, value in (("timeout", timeout), ("stale_ttl", stale_ttl), ("poll", poll)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a number, got {value!r}")
        if timeout < 0:
            raise ValueError(f"timeout must be >= 0, got {timeout!r}")
        if stale_ttl <= 0:
            raise ValueError(f"stale_ttl must be > 0, got {stale_ttl!r}")
        if poll <= 0:
            raise ValueError(f"poll must be > 0, got {poll!r}")
        self._root = Path(root).resolve()
        self._lock_path = (
            Path(lock_path).resolve()
            if lock_path is not None
            else self._root / ATTIC_DIR / "runtime" / "attic.lock"
        )
        self._key = os.path.normcase(str(self._lock_path))
        self._timeout = float(timeout)
        self._stale_ttl = float(stale_ttl)
        self._poll = float(poll)
        self._held = False

    @property
    def lock_path(self) -> Path:
        return self._lock_path

    @property
    def held(self) -> bool:
        return self._held

    def acquire(self) -> None:
        """Acquire the lock (blocking); raise ``AtticLockTimeout`` on expiry."""
        tid = threading.get_ident()
        with _LOCK_DEPTH_MUTEX:
            entry = _LOCK_DEPTH.get(self._key)
            if entry is not None and entry[0] == tid:
                _LOCK_DEPTH[self._key] = (tid, entry[1] + 1)
                self._held = True
                return
        # v1.4 A14 C3(b): reentrancy is owner-thread — a FOREIGN thread of
        # this process waits for the owner's release, polling the registry
        # with the same busy-path idiom as the lockfile below. The owner's
        # lockfile carries OUR pid, so the O_EXCL path cannot see the
        # foreignness itself (_inspect_lock_file reports our own live pid as
        # _HELD — a waiting thread never unlinks the owner's lockfile).
        if entry is not None:
            deadline = time.monotonic() + self._timeout
            while True:
                with _LOCK_DEPTH_MUTEX:
                    entry = _LOCK_DEPTH.get(self._key)
                if entry is None:
                    break  # owner released — fall through to the lockfile path
                if time.monotonic() >= deadline:
                    raise AtticLockTimeout(
                        f"attic lock not acquired within {self._timeout}s: {self._lock_path}"
                    )
                time.sleep(self._poll)
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except (FileExistsError, PermissionError):
                # Windows: an existing lockfile held open by another process
                # surfaces as PermissionError (sharing violation), not
                # FileExistsError; both mean "busy" and take the same path.
                state = _inspect_lock_file(self._lock_path, self._stale_ttl)
                if state != _HELD:
                    try:
                        os.unlink(self._lock_path)
                    except OSError:
                        pass  # open handles block unlink on Windows; retry to deadline
                if time.monotonic() >= deadline:
                    raise AtticLockTimeout(
                        f"attic lock not acquired within {self._timeout}s: {self._lock_path}"
                    )
                time.sleep(self._poll)
                continue
            payload = json.dumps(
                {"pid": os.getpid(), "host": socket.gethostname(), "acquired_at": utc_now_iso()}
            )
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload + "\n")
            with _LOCK_DEPTH_MUTEX:
                _LOCK_DEPTH[self._key] = (tid, 1)
            self._held = True
            return

    def release(self) -> None:
        """Release one acquisition depth; unlink only at depth 0.

        Releasing a lock that is not held (or a double release) is a no-op.
        The unlink is skipped when the lockfile's recorded PID is not this
        process — after a TTL theft the new holder's lock must survive.
        """
        # v1.4 A12 §2 (C3(a)): the guard the docstring always promised — an
        # instance that never acquired (or already released) is a NO-OP. Without
        # it a FOREIGN instance on the same path decremented the holder's
        # process-global depth to 0 and unlinked the holder's lockfile (the
        # PID guard is same-process-blind). Barge-acquire was UNCHANGED by
        # that guard; v1.4 A14 C3(b) then scoped same-process reentrancy to
        # the OWNER THREAD (foreign threads wait in acquire) — release
        # mirrors the scoping: a non-owner thread's release is a NO-OP (the
        # registration survives for its owner).
        if not self._held:
            return
        tid = threading.get_ident()
        with _LOCK_DEPTH_MUTEX:
            entry = _LOCK_DEPTH.get(self._key)
            if entry is None or entry[0] != tid:
                return
            if entry[1] > 1:
                _LOCK_DEPTH[self._key] = (entry[0], entry[1] - 1)
                return
            del _LOCK_DEPTH[self._key]
            self._held = False
        try:
            raw = self._lock_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raw = ""
        data = _parse_lock_payload(raw) if raw else None
        if data is not None and data.get("pid") != os.getpid():
            return
        for _attempt in range(10):
            try:
                self._lock_path.unlink()
                return
            except FileNotFoundError:
                return
            except OSError:
                # Windows sharing violations are transient (a concurrent
                # reader/writer holds the file open); retry briefly.
                time.sleep(0.1)
        # Still blocked: waiters reclaim via the dead-PID/TTL path once this
        # process exits, so the lockfile cannot wedge the workspace long-term.

    def __enter__(self) -> "AtticLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.release()
        return False


def attic_lock(
    root: str | Path,
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT,
    stale_ttl: float = DEFAULT_LOCK_STALE_TTL,
    poll: float = DEFAULT_LOCK_POLL,
) -> AtticLock:
    """Return an (unacquired) reentrant cross-process lock for ``root``.

    Use as a context manager: ``with attic_lock(root): ...`` — acquire on
    enter (blocking up to ``timeout`` seconds, polling every ``poll``),
    release on exit including on exceptions.

    Semantics: exclusive across processes via an ``O_CREAT | O_EXCL``
    lockfile ``<root>/.attic/runtime/attic.lock`` carrying pid/host/
    acquired_at; reentrant for the OWNING THREAD within a single process
    (v1.4 A14 C3(b): a foreign thread of the same process waits). A lockfile is reclaimed
    when its recorded PID is dead (same host), when the lock is older than
    ``stale_ttl`` seconds (PID-reuse / foreign-host backstop), or when its
    payload is corrupt after a short mid-write grace re-read. Timeout raises
    ``AtticLockTimeout`` (an ``OSError`` → CLI mains fail closed with rc 2).
    """
    return AtticLock(root, timeout=timeout, stale_ttl=stale_ttl, poll=poll)


def _engagement_is_dir(path: Path) -> bool:
    """Fail-closed directory check for the ``workspace_lock`` engagement.

    v1.4 A13 W7 (adjudication h-893018268979): a CONFIRMED absence
    (FileNotFoundError / NotADirectoryError) returns False — the designed
    unlocked passthrough for bare/missing roots. Any other OSError (e.g. a
    transient Windows sharing violation) PROPAGATES as a contextual OSError
    instead of being swallowed: silent downgrade to unlocked execution on a
    stat we cannot verify is the W7 fail-open. Evidence status: the
    production transient was never observed (HYPOTHESIS-labeled); the
    hardening rides the fail-closed asymmetry. Mechanism note (probe D/E):
    py3.14 ``Path.is_dir()`` hides transient OSErrors (C-builtin stat
    swallow) — an explicit ``os.stat`` keeps the failure visible.
    """
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        raise OSError(
            exc.errno, f"workspace_lock: cannot verify {path}: {exc.strerror}"
        ) from exc


def workspace_lock(fn):
    """Decorator serializing ``fn``'s critical section under ``attic_lock``.

    ``fn``'s first positional argument (or the ``root``/``target`` keyword)
    is the attic workspace root. The lock engages only for an existing
    directory that already contains ``.attic/`` (an initialized attic); bare
    or missing roots pass through unlocked so the function's own validation
    and guards keep reporting errors and no state is scaffolded. Read-only
    functions must NOT carry this decorator.

    A13 W7: the engagement check fails CLOSED on transient stat failures
    (adjudication h-893018268979, conditions (a)–(d)) — a transient OSError
    propagates (CLI mains: rc=2) rather than downgrading to unlocked
    execution; the confirmed-absence passthrough contract is unchanged.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        root = args[0] if args else kwargs.get("root", kwargs.get("target"))
        if isinstance(root, (str, Path)):
            root_path = Path(root).resolve()
            if _engagement_is_dir(root_path) and _engagement_is_dir(root_path / ATTIC_DIR):
                with attic_lock(root_path):
                    return fn(*args, **kwargs)
        return fn(*args, **kwargs)

    return wrapper


def init_target_lock(
    root: str | Path,
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT,
    stale_ttl: float = DEFAULT_LOCK_STALE_TTL,
    poll: float = DEFAULT_LOCK_POLL,
) -> AtticLock:
    """External cross-process lock for first-time initialization of ``root``.

    Lives under OS temp rather than ``<root>/.attic/runtime/`` so locking a
    bare/empty target never creates files inside the target before validation
    passes (W2 #7: zero filesystem traces on refusal or dry-run).
    """
    resolved = Path(root).resolve()
    key = hashlib.sha256(os.path.normcase(resolved.as_posix()).encode("utf-8")).hexdigest()[:24]
    ext_path = Path(tempfile.gettempdir()) / "meta-pc-corp-init-locks" / f"{key}.lock"
    return AtticLock(resolved, timeout=timeout, stale_ttl=stale_ttl, poll=poll, lock_path=ext_path)


__all__ = [
    "ATTIC_DIR",
    "ATTIC_DELIVERY_EXCLUDED_SCRIPTS",
    "SCHEMA_VERSION",
    "AtticLock",
    "AtticLockTimeout",
    "DEFAULT_LOCK_POLL",
    "DEFAULT_LOCK_STALE_TTL",
    "DEFAULT_LOCK_TIMEOUT",
    "attic_lock",
    "atomic_write_text",
    "find_attic_root",
    "init_target_lock",
    "is_attic_delivery_excluded",
    "normalize_relpath",
    "parse_frontmatter",
    "today_iso",
    "utc_now_iso",
    "workspace_lock",
]
