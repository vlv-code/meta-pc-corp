#!/usr/bin/env python3
"""Parallel stdlib unittest runner for meta-pc-corp."""
from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent


def _discover_modules() -> list[str]:
    modules: list[str] = []
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        modules.append(f"tests.{path.stem}")
    return modules


def _run_module(module: str) -> tuple[str, int, str, str, float]:
    start = time.monotonic()
    # Isolate user-profile trust registry per test subprocess so running the
    # battery never pollutes ~/.config/meta-pc-corp/trusted-attics.json with
    # ephemeral TemporaryDirectory paths (weak_spots hygiene fix).
    with tempfile.TemporaryDirectory(prefix="mpc-test-reg-") as reg_dir:
        env = dict(os.environ)
        env.setdefault(
            "META_PC_CORP_TRUST_REGISTRY",
            str(Path(reg_dir) / "trusted-attics.json"),
        )
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", module, "-v"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    elapsed = time.monotonic() - start
    return module, proc.returncode, proc.stdout, proc.stderr, elapsed


def main() -> int:
    modules = _discover_modules()
    if not modules:
        sys.stderr.write("No test_*.py modules discovered in tests/.\n")
        return 2

    max_workers = min(len(modules), max(1, os.cpu_count() or 2))
    started = time.monotonic()
    results: list[tuple[str, int, str, str, float]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(_run_module, mod): mod for mod in modules}
        for future in concurrent.futures.as_completed(future_map):
            results.append(future.result())

    results.sort(key=lambda item: item[0])
    failed = 0
    for module, rc, stdout, stderr, elapsed in results:
        status = "PASS" if rc == 0 else "FAIL"
        print(f"[{status}] {module} ({elapsed:.2f}s)")
        if rc != 0:
            failed += 1
            if stdout.strip():
                print(stdout.rstrip())
            if stderr.strip():
                print(stderr.rstrip(), file=sys.stderr)

    total_elapsed = time.monotonic() - started
    print(f"Summary: {len(results) - failed}/{len(results)} modules passed in {total_elapsed:.2f}s")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
