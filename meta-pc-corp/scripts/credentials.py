#!/usr/bin/env python3
"""Use a scoped credential with one reviewed, read-only tool. No export API."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import _credential_io as native
from scripts._common import attic_lock, atomic_write_text, find_attic_root
from scripts._credential_io import Refusal
from scripts._delivery import trust_registry_path, trust_status
from scripts._toolcards import canonical_sha256_text, load_valid_card
from scripts._workpolicy import authorize_write

_PROFILE = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_TOOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.py")


def _hash(*fields: str) -> str:
    return hashlib.sha256("\0".join(fields).encode()).hexdigest()


def _location(root: Path, profile: str) -> Path:
    trust = trust_status(root)
    marker = root / ".attic/attic.json"
    if (not trust["registered"] or not trust["trusted_at"]
            or not marker.is_file() or marker.resolve() != marker):
        raise Refusal("UNTRUSTED_ATTIC")
    created = json.loads(marker.read_text(encoding="utf-8")).get("created_at")
    if not isinstance(created, str) or not created:
        raise Refusal("UNTRUSTED_ATTIC")
    # Keep even the non-secret binding outside the book, its Git tree and Hive.
    directory = trust_registry_path().parent / "credential-bindings"
    if directory.is_symlink() or directory.resolve().is_relative_to(root):
        raise Refusal("INVALID_REGISTRY")
    identity = _hash(os.path.normcase(str(root)), trust["trusted_at"], created, profile)
    path = directory / (identity + ".json")
    if path.is_symlink():
        raise Refusal("INVALID_REGISTRY")
    return path


def _load(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if (not isinstance(record, dict) or set(record) != {"tool", "sha256", "state"}
            or not _TOOL.fullmatch(str(record["tool"]))
            or not re.fullmatch("[0-9a-f]{64}", str(record["sha256"]))
            or record["state"] not in ("pending", "ready")):
        raise Refusal("INVALID_BINDING")
    return record


def _checked(root: Path, tool: str, expected: str | None = None) -> tuple[str, str]:
    if not _TOOL.fullmatch(tool):
        raise Refusal("INVALID_TOOL")
    path = root / "tools/scripts" / tool
    card_path = path.with_suffix(".meta.json")
    for p in (path, card_path):
        if p.is_symlink() or p.resolve() != p or not p.is_file():
            raise Refusal("TOOL_NOT_VERIFIED")
    card, _ = load_valid_card(card_path)
    if not card or card.get("status") != "verified" or card.get("safety") != "read-only":
        raise Refusal("TOOL_NOT_VERIFIED")
    source = path.read_text(encoding="utf-8")
    digest = canonical_sha256_text(source)
    if digest != card.get("sha256") or (expected and digest != expected):
        raise Refusal("TOOL_CHANGED")
    compile(source, "<reviewed-tool>", "exec")
    return source, digest


def _consume(source: str, data: bytes) -> str:
    # Execute the checked snapshot. Do not reopen a workspace path after approval.
    # Only the public source is copied. The value reaches the child via stdin alone.
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory(prefix="attic-tool-") as folder:
        path = Path(folder) / "tool.py"
        path.write_text(source, encoding="utf-8", newline="\n")
        result = subprocess.run([sys.executable, "-I", "-S", "-B", str(path)],
                                cwd=folder, env=env, input=data, timeout=90,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {0: "OK", 10: "TOOL_NO_DATA", 11: "TOOL_UNAVAILABLE",
            12: "TOOL_DENIED"}.get(result.returncode, "TOOL_FAILED")


def _operate(args, root: Path, path: Path) -> dict:
    record = _load(path)
    if args.action == "status":
        if not record:
            return {"status": "NOT_CONFIGURED"}
        _checked(root, record["tool"], record["sha256"])
        return {"status": "BOUND" if record["state"] == "ready" else "INCOMPLETE",
                "tool": record["tool"], "storage_probed": False}

    fresh = args.action == "request"
    change = args.action in ("rotate", "forget") or args.remember
    if change:
        auth = authorize_write(root, confirm=args.confirm_write)
        if not args.confirm_write or not auth["active"] or auth["policy_error"] or not auth["allowed"]:
            raise Refusal("WRITE_NOT_AUTHORIZED")
    if fresh and args.remember and record:
        raise Refusal("ALREADY_BOUND")
    if not fresh and not record:
        raise Refusal("NOT_CONFIGURED")

    if fresh:
        source, digest = _checked(root, args.tool)
        record = {"tool": args.tool, "sha256": digest, "state": "pending"}
    # Bind the vault lookup itself to the original tool and workspace. Editing
    # a registry entry or re-promoting a changed tool cannot redirect a lookup.
    key = _hash("meta-pc-corp/v1", path.stem, record["tool"], record["sha256"])
    if args.action == "forget":
        native.vault("clear", key)
        path.unlink()
        return {"status": "FORGOTTEN", "authorization": "flag"}

    if not fresh:
        source, digest = _checked(root, record["tool"], record["sha256"])
    if (change or not fresh) and not native.capabilities()["storage_candidate"]:
        raise Refusal("NO_OS_STORE")
    if args.action == "run":
        if record["state"] != "ready":
            raise Refusal("INCOMPLETE")
        data = native.vault("lookup", key)
    else:
        mode = "Save in OS keyring" if change else "Use once"
        name = re.sub(r"[^\w.-]", "_", root.name)[:48]
        label = (f"{mode} / {name} / {args.profile} / {record['tool']}"
                 f" / sha256 {digest[:16]} / attic {path.stem[:12]}")
        data = native.ask(label, terminal=args.terminal, dialog=args.dialog)
    if not data:
        raise Refusal("INVALID_INPUT")
    result = {}
    if change:
        native.validate_for_store(data)
        # A failed or interrupted store is not a usable binding. Retain the
        # exact locator so rotate can retry and forget can still clear it.
        record["state"] = "pending"
        atomic_write_text(path, json.dumps(record) + "\n")
        native.vault("store", key, data)
        record["state"] = "ready"
        atomic_write_text(path, json.dumps(record) + "\n")
        result.update(authorization="flag", stored=True)
        if args.action == "rotate":
            return {**result, "status": "ROTATED"}
    try:
        return {**result, "status": _consume(source, data)}
    except subprocess.TimeoutExpired:
        return {**result, "status": "TOOL_TIMEOUT"}
    except OSError:
        return {**result, "status": "TOOL_FAILED"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Even unknown arguments might contain pasted sensitive data.
        raise ValueError("USAGE")


def _parse(argv):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    actions = {
        "doctor": "Detect optional helpers without contacting them",
        "test-input": "Type the public phrase attic-test in a disposable dialog",
        "status": "Check the local binding without contacting the keyring",
        "request": "Prompt and use once, optionally bind on first use",
        "run": "Reuse the pinned tool and stored value",
        "rotate": "Replace the local value only",
        "forget": "Remove the OS entry and its binding",
    }
    for action, help_text in actions.items():
        p = sub.add_parser(action, allow_abbrev=False, help=help_text)
        p.add_argument("--root", type=Path)
        p.add_argument("--json", action="store_true", help="JSON is always enabled")
        if action not in ("doctor", "test-input"):
            p.add_argument("--profile", required=True, help="Local non-sensitive alias")
        if action == "request":
            p.add_argument("--tool", required=True, help="Verified filename in tools/scripts")
            p.add_argument("--remember", action="store_true", help="Also save to OS keyring")
        if action in ("test-input", "request", "rotate"):
            ui = p.add_mutually_exclusive_group()
            ui.add_argument("--terminal", action="store_true", help="Operator's own terminal only")
            ui.add_argument("--dialog", choices=native.DIALOGS, help="One specific OS helper")
        if action in ("request", "rotate", "forget"):
            p.add_argument("--confirm-write", action="store_true")
    parser.set_defaults(remember=False, confirm_write=False)
    args = parser.parse_args(argv)
    if args.action not in ("doctor", "test-input") and not _PROFILE.fullmatch(args.profile):
        raise ValueError("INVALID_PROFILE")
    return args


def _dispatch(args) -> dict:
    if args.action == "doctor":
        return {"status": "OK", **native.capabilities()}
    here = find_attic_root()
    root = args.root.resolve() if args.root else here
    if here and root != here:
        raise Refusal("ATTIC_MISMATCH")
    if not root:
        raise Refusal("NO_ATTIC")
    if args.action == "test-input":
        _location(root, "input-test")
        message = "Test only. Type attic-test here. Do not enter a password."
        if native.ask(message, terminal=args.terminal, dialog=args.dialog) != b"attic-test":
            raise Refusal("TEST_INPUT_MISMATCH")
        return {"status": "INPUT_VERIFIED"}
    path = _location(root, args.profile)
    if args.action == "status" or (args.action == "request" and not args.remember):
        return _operate(args, root, path)
    with attic_lock(root):
        return _operate(args, root, path)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse(argv)
    except ValueError:
        print(json.dumps({"status": "USAGE"}))
        return 2
    try:
        response = _dispatch(args)
        code = int(response["status"].startswith("TOOL_") or response["status"] == "INCOMPLETE")
    except Refusal as exc:
        response, code = {"status": str(exc)}, 1
    except KeyboardInterrupt:
        response, code = {"status": "CANCELLED"}, 1
    except Exception:
        # No tracebacks, child diagnostics, paths or arbitrary exception text.
        response, code = {"status": "CREDENTIAL_IO_ERROR"}, 2
    print(json.dumps(response, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
