"""Win32 UI and local Credential Manager for meta-pc-corp bindings only."""
from __future__ import annotations

import ctypes as c
import re
import sys

from scripts._credential_io import Refusal, _validate

_DWORD = c.c_uint32
_PTR = c.c_void_p
_TEXT = c.c_wchar_p
_GENERIC = 1
_LOCAL_MACHINE = 2  # Current user's credentials on this computer, no roaming.
BLOB_LIMIT = 2560
_PREFIX = "meta-pc-corp:v1:"


class Credential(c.Structure):
    """CREDENTIALW, including the two DWORDs comprising FILETIME."""
    _fields_ = [
        ("Flags", _DWORD), ("Type", _DWORD), ("TargetName", _TEXT),
        ("Comment", _TEXT), ("LastWritten", _DWORD * 2),
        ("CredentialBlobSize", _DWORD), ("CredentialBlob", _PTR),
        ("Persist", _DWORD), ("AttributeCount", _DWORD), ("Attributes", _PTR),
        ("TargetAlias", _TEXT), ("UserName", _TEXT),
    ]


class _Info(c.Structure):
    _fields_ = [("size", _DWORD), ("parent", _PTR), ("message", _TEXT),
                ("caption", _TEXT), ("banner", _PTR)]


def _library(name):
    # LOAD_LIBRARY_SEARCH_SYSTEM32 keeps resolution out of the working directory.
    return c.WinDLL(name, winmode=0x800)


def available() -> bool:
    """A service or non-interactive window station cannot show a usable dialog."""
    if sys.platform != "win32":
        return False
    try:
        user = _library("user32.dll")
        station = user.GetProcessWindowStation
        station.argtypes, station.restype = [], _PTR
        info = user.GetUserObjectInformationW
        info.argtypes, info.restype = [_PTR, c.c_int, _PTR, _DWORD, _PTR], c.c_int
        flags = (_DWORD * 3)()
        needed = _DWORD()
        return bool(info(station(), 1, flags, c.sizeof(flags), c.byref(needed)) and flags[2] & 1)
    except (OSError, AttributeError):
        return False


def prompt(label: str) -> bytes:
    info = _Info(c.sizeof(_Info), None, label, "meta-pc-corp", None)
    # Generic credentials, always show, no automatic save, fixed application alias.
    flags = 0x40000 | 0x80 | 0x02 | 0x100000
    name = c.create_unicode_buffer("meta-pc-corp", 514)
    field = c.create_unicode_buffer(1281)
    try:
        ask = _library("credui.dll").CredUIPromptForCredentialsW
        ask.argtypes = [c.POINTER(_Info), _TEXT, _PTR, _DWORD, _TEXT, _DWORD,
                        _TEXT, _DWORD, c.POINTER(c.c_int), _DWORD]
        ask.restype = _DWORD
        result = ask(c.byref(info), "meta-pc-corp:input", None, 0,
                     name, len(name), field, len(field), None, flags)
        if result == 1223:
            raise Refusal("CANCELLED")
        if result:
            raise Refusal("DIALOG_UNAVAILABLE")
        return _validate(field.value.encode("utf-8"))
    finally:
        c.memset(field, 0, c.sizeof(field))
        c.memset(name, 0, c.sizeof(name))


def vault(action: str, key: str, data: bytes | None = None) -> bytes | None:
    if action not in ("store", "lookup", "clear") or not re.fullmatch("[0-9a-f]{64}", key):
        raise Refusal("INVALID_OPERATION")
    target = _PREFIX + key
    api = _library("advapi32.dll")
    if action == "clear":
        delete = api.CredDeleteW
        delete.argtypes, delete.restype = [_TEXT, _DWORD, _DWORD], c.c_int
        if not delete(target, _GENERIC, 0):
            raise Refusal("VAULT_OPERATION_FAILED")
        return None

    if action == "store":
        if not data or len(data) > BLOB_LIMIT:
            raise Refusal("INVALID_INPUT")
        blob = c.create_string_buffer(_validate(data))
        try:
            item = Credential(Type=_GENERIC, TargetName=target, Persist=_LOCAL_MACHINE,
                              UserName="meta-pc-corp", CredentialBlobSize=len(data),
                              CredentialBlob=c.addressof(blob))
            write = api.CredWriteW
            write.argtypes, write.restype = [c.POINTER(Credential), _DWORD], c.c_int
            if not write(c.byref(item), 0):
                raise Refusal("VAULT_OPERATION_FAILED")
        finally:
            c.memset(blob, 0, c.sizeof(blob))
        return None

    ptr = c.POINTER(Credential)()
    read, free = api.CredReadW, api.CredFree
    read.argtypes = [_TEXT, _DWORD, _DWORD, c.POINTER(c.POINTER(Credential))]
    read.restype = c.c_int
    free.argtypes, free.restype = [_PTR], None
    if not read(target, _GENERIC, 0, c.byref(ptr)) or not ptr:
        raise Refusal("VAULT_OPERATION_FAILED")
    try:
        item = ptr.contents
        size = item.CredentialBlobSize
        if (item.Type != _GENERIC or item.TargetName != target
                or not item.CredentialBlob or not 0 < size <= BLOB_LIMIT):
            raise Refusal("INVALID_VAULT_ENTRY")
        try:
            return _validate(c.string_at(item.CredentialBlob, size))
        finally:
            c.memset(item.CredentialBlob, 0, size)
    finally:
        free(ptr)
