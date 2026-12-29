"""Optional OS credential I/O. No shell, plaintext file or agent-stdin fallback."""
from __future__ import annotations

import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote_to_bytes
import warnings


class Refusal(Exception):
    """Only fixed, non-sensitive reason codes belong here."""


_SECRET_TOOL = "/usr/bin/secret-tool"
_LINUX = ("pinentry-qt", "pinentry-qt5", "zenity", "kdialog", "pinentry-gtk",
          "pinentry-gtk-2", "pinentry-gnome3")
DIALOGS = (*_LINUX, "wincred")


def _executable(path: str) -> bool:
    return Path(path).is_file() and os.access(path, os.X_OK)


def _dialogs() -> list[str]:
    if sys.platform == "win32":
        from scripts import _credential_windows
        return ["wincred"] if _credential_windows.available() else []
    if not sys.platform.startswith("linux") or not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        return []
    # Some GTK builds fall back to curses if DISPLAY is absent.
    return [name for name in _LINUX
            if (not name.startswith("pinentry-gtk") or os.getenv("DISPLAY"))
            and _executable("/usr/bin/" + name)]


def _tty() -> bool:
    return bool(sys.stdin and sys.stdin.isatty() and sys.stderr and sys.stderr.isatty())


def capabilities() -> dict:
    """Candidate transports only. Never open a dialog or query the keyring here."""
    choices = _dialogs()
    storage = None
    if sys.platform == "win32":
        storage = "windows-credential-manager"
    elif sys.platform.startswith("linux") and _executable(_SECRET_TOOL):
        storage = "secret-service"
    return {
        "dialog_candidate": choices[0] if choices else None,
        "dialog_candidates": choices,
        "operator_terminal": _tty(),
        "storage_candidate": storage,
        "storage_probed": False,
        "default_mode": "once",
    }


def _helper_env() -> dict[str, str]:
    keys = ("HOME", "USER", "LANG", "LC_CTYPE", "DISPLAY", "WAYLAND_DISPLAY",
            "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS")
    return {"PATH": "/usr/bin:/bin", **{k: os.environ[k] for k in keys if k in os.environ}}


def _validate(data: bytes) -> bytes:
    if not data or len(data) > 4096 or any(x in data for x in (b"\x00", b"\n", b"\r")):
        raise Refusal("INVALID_INPUT")
    return data


def parse_pin(response: bytes) -> bytes:
    """Assuan greeting, three setup acknowledgements, then a completed GETPIN."""
    lines = iter(response.split(b"\n"))
    for _ in range(4):
        if next(lines, b"").split(b" ", 1)[0] != b"OK":
            raise Refusal("DIALOG_UNAVAILABLE")
    parts = []
    for line in lines:
        if line.startswith(b"D "):
            parts.append(unquote_to_bytes(line[2:]))
        elif line == b"OK" or line.startswith(b"OK "):
            return _validate(b"".join(parts))
        elif line.startswith(b"ERR "):
            # GPG_ERR_CANCELED = 99, with the source in the high byte.
            code = line.split(b" ", 2)[1]
            if code.isdigit() and len(code) <= 10 and (int(code) & 0xFFFF) == 99:
                raise Refusal("CANCELLED")
            break
        elif not line.startswith(b"S "):
            break
    raise Refusal("CANCELLED_OR_DIALOG_FAILED")


def ask(label: str, *, terminal: bool, dialog: str | None = None) -> bytes:
    if terminal:
        if not _tty():
            raise Refusal("OPERATOR_TERMINAL_REQUIRED")
        # getpass normally falls back to echoing input if tcsetattr fails.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return _validate(getpass.getpass(label + " > ").encode("utf-8"))
            except (getpass.GetPassWarning, EOFError):
                raise Refusal("TERMINAL_UNAVAILABLE") from None
    choices = _dialogs()
    if dialog and dialog not in choices:
        raise Refusal("DIALOG_UNAVAILABLE")
    if not choices:
        raise Refusal("OPERATOR_TERMINAL_REQUIRED")
    selected = dialog or choices[0]
    if selected == "wincred":
        from scripts import _credential_windows
        return _credential_windows.prompt(label)
    # Choose once. Never open another helper after cancellation or failure.
    argv = ["/usr/bin/" + selected]
    request = b""
    if selected == "zenity":
        argv += ["--password", "--title=meta-pc-corp / " + label]
    elif selected == "kdialog":
        argv += ["--title", "meta-pc-corp", "--password", label]
    else:
        desc = label.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        request = ("SETTITLE meta-pc-corp\nSETDESC " + desc +
                   "\nSETPROMPT Password\nGETPIN\nBYE\n").encode("utf-8")
    try:
        result = subprocess.run(argv, input=request, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=_helper_env(), timeout=120)
    except subprocess.TimeoutExpired:
        raise Refusal("DIALOG_TIMEOUT") from None
    except OSError:
        raise Refusal("DIALOG_UNAVAILABLE") from None
    if result.returncode:
        raise Refusal("CANCELLED" if result.returncode == 1 else "DIALOG_UNAVAILABLE")
    if selected in ("zenity", "kdialog"):
        return _validate(result.stdout.removesuffix(b"\n"))
    return parse_pin(result.stdout)


def secret_service(action: str, key: str, data: bytes | None = None) -> bytes | None:
    if action not in ("store", "lookup", "clear") or not re.fullmatch("[0-9a-f]{64}", key):
        raise Refusal("INVALID_OPERATION")
    argv = [_SECRET_TOOL, action]
    if action == "store":
        argv.append("--label=meta-pc-corp " + key[:12])
    argv.extend(["application", "meta-pc-corp", "binding", key])
    # Passing bytes through an anonymous pipe preserves spaces and avoids argv.
    result = subprocess.run(argv, input=_validate(data) if action == "store" else b"",
                            stdout=subprocess.PIPE if action == "lookup" else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=_helper_env(), timeout=45)
    if result.returncode:
        raise Refusal("VAULT_OPERATION_FAILED")
    if action == "lookup":
        return _validate(result.stdout)
    return None


def validate_for_store(data: bytes) -> None:
    _validate(data)
    if sys.platform == "win32":
        from scripts._credential_windows import BLOB_LIMIT
        if len(data) > BLOB_LIMIT:
            raise Refusal("INVALID_INPUT")


def vault(action: str, key: str, data: bytes | None = None) -> bytes | None:
    if sys.platform == "win32":
        from scripts import _credential_windows
        return _credential_windows.vault(action, key, data)
    if not capabilities()["storage_candidate"]:
        raise Refusal("NO_OS_STORE")
    return secret_service(action, key, data)
