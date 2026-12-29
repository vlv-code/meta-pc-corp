"""A42: per-module trust-registry sandbox helper (tests/_registry_sandbox.py).

Contract (H18 INFO-1 provenance — guardian deep security review, A41
closeout; packet h-99dd0bb66cb4): run_parallel.py sandboxes
META_PC_CORP_TRUST_REGISTRY per module subprocess, but a DIRECT invocation
(``python -m unittest tests.test_X``) with no env names the SHARED
user-profile registry (``~/.config/meta-pc-corp/trusted-attics.json``) and
can pollute it with orphan attic keys — H18 evidenced 21 orphans from a
direct test_acceptance_e2e run (cleaned backup-first by the dispatcher).
This helper gives EVERY registering module the same defense-in-depth:

  install()  — mkdtemp(prefix="mpc-mod-reg-"); save the current env value
               (may be None); override META_PC_CORP_TRUST_REGISTRY to
               <dir>/trusted-attics.json. A second install while active
               RAISES (fail closed — a re-save would lose the original).
  restore()  — pop-or-restore the env value EXACTLY (None-origin pops,
               never leaves an empty string); rmtree the temp dir
               (ignore_errors=True); reset module globals. No-op when
               nothing was installed.

Call once per process: install() on the FIRST line of setUpModule,
restore() on the LAST line of tearDownModule (unittest module scope).
The four modules with pre-existing setUpModule/tearDownModule MERGE into
those bodies — a second def would silently shadow the original.

Stdlib only (os, shutil, tempfile); no product imports; writes only inside
the temp dir and the single env key.
"""
from __future__ import annotations

import os
import shutil
import tempfile

# Naming note: NOT "*_KEY" — the privacy gate's _S1 CREDENTIAL heuristic
# (scripts/_privacy.py L128-134) matches identifier+_KEY followed by a
# string literal; TRUST_REGISTRY_ENV aligns with scripts/_delivery.py.
TRUST_REGISTRY_ENV = "META_PC_CORP_TRUST_REGISTRY"

_SAVED: str | None = None
_DIR: str | None = None
_ACTIVE = False


def install() -> None:
    """Point this process at a fresh temp trust registry (see module docstring)."""
    global _SAVED, _DIR, _ACTIVE
    if _ACTIVE:
        raise RuntimeError(
            "registry sandbox already installed in this process — one "
            "install() per setUpModule; a second call would lose the saved original"
        )
    _SAVED = os.environ.get(TRUST_REGISTRY_ENV)
    _DIR = tempfile.mkdtemp(prefix="mpc-mod-reg-")
    os.environ[TRUST_REGISTRY_ENV] = os.path.join(_DIR, "trusted-attics.json")
    _ACTIVE = True


def restore() -> None:
    """Restore the env exactly, remove the temp dir, reset globals (no-op if idle)."""
    global _SAVED, _DIR, _ACTIVE
    if not _ACTIVE:
        return
    if _SAVED is None:
        os.environ.pop(TRUST_REGISTRY_ENV, None)
    else:
        os.environ[TRUST_REGISTRY_ENV] = _SAVED
    if _DIR is not None:
        shutil.rmtree(_DIR, ignore_errors=True)
    _SAVED = None
    _DIR = None
    _ACTIVE = False