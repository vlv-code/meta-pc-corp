#!/usr/bin/env python3
"""Read-only package verifier for meta-pc-corp (W1 #4 / W8 #2).

Verifies that a package root is a valid, self-contained meta-pc-corp product
package (not a Meta-Project wrapper root), checks Python 3.10+, manifests,
all 12 skills, templates, hooks, adapters, and space-safe CLI invocation —
without writing to the current working directory or initializing any attic.

Zero external dependencies: Python 3.10+ stdlib only.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from scripts._delivery import (
        EXPECTED_MANAGED_ADAPTERS,
        EXPECTED_MANAGED_HOOKS,
        EXPECTED_MANAGED_SCRIPTS,
        EXPECTED_MANAGED_SKILLS,
        PRODUCT_PACKAGE_NAME,
        SUPPORTED_ADAPTER_HARNESSES,
        build_delivery_manifest,
        detect_installed_adapters,
        is_product_package,
        read_package_metadata,
        verify_source_inventory,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts._delivery import (
        EXPECTED_MANAGED_ADAPTERS,
        EXPECTED_MANAGED_HOOKS,
        EXPECTED_MANAGED_SCRIPTS,
        EXPECTED_MANAGED_SKILLS,
        PRODUCT_PACKAGE_NAME,
        SUPPORTED_ADAPTER_HARNESSES,
        build_delivery_manifest,
        detect_installed_adapters,
        is_product_package,
        read_package_metadata,
        verify_source_inventory,
    )

REQUIRED_ROOT_FILES = (
    "plugin.json",
    "INSTALL.md",
    "README.md",
    "README.ru.md",
    "AGENTS.md",
    "gemini-extension.json",
    "hooks.json",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    ".cursor-plugin/plugin.json",
    ".cursor-plugin/marketplace.json",
)


def verify_package(
    package_root: Path,
    *,
    check_exec: bool = True,
    client_config_dir: Path | None = None,
) -> dict[str, Any]:
    """Verify a meta-pc-corp product package strictly read-only."""
    pkg = Path(package_root).resolve()
    errors: list[str] = []
    checks: dict[str, Any] = {}

    py_ok = sys.version_info >= (3, 10)
    checks["python_version"] = {
        "ok": py_ok,
        "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "minimum": "3.10.0",
    }
    if not py_ok:
        errors.append(f"Python 3.10+ required, found {checks['python_version']['version']}")

    if not pkg.is_dir():
        return {
            "status": "FAIL",
            "package_root": pkg.as_posix(),
            "version": None,
            "build_id": None,
            "skills_count": 0,
            "checks": checks,
            "errors": [f"package directory does not exist: {pkg.as_posix()}"],
            "rc": 1,
        }

    # Distinguish product root from Meta-Project wrapper root (W8 #2)
    is_pkg = is_product_package(pkg)
    meta = read_package_metadata(pkg)
    version = str(meta.get("version") or "") or None
    has_init = (pkg / "scripts" / "init_attic.py").is_file()
    hooks_inst = pkg / "hooks" / "install.py"
    hooks_owned = False
    if hooks_inst.is_file():
        try:
            hooks_text = hooks_inst.read_text(encoding="utf-8")
            hooks_owned = 'OWNER_MARKER = "meta-pc-corp"' in hooks_text and "--target" in hooks_text
        except (OSError, UnicodeDecodeError):
            hooks_owned = False

    identity_ok = is_pkg and has_init and hooks_owned
    checks["product_identity"] = {
        "ok": identity_ok,
        "plugin_json": is_pkg,
        "init_attic": has_init,
        "hooks_installer_is_meta_pc_corp": hooks_owned,
    }
    if not is_pkg:
        errors.append("plugin.json missing or name != 'meta-pc-corp' (not a product package root)")
    if not has_init:
        errors.append("scripts/init_attic.py missing (check if you are in a wrapper root instead of the product package)")
    if not hooks_owned:
        errors.append("hooks/install.py is missing or does not belong to meta-pc-corp")

    missing_root = [rel for rel in REQUIRED_ROOT_FILES if not (pkg / rel).is_file()]
    templates_ok = (pkg / "templates" / "AGENTS.md").is_file() and (
        pkg / "templates" / "policies" / "boundaries.md"
    ).is_file()
    checks["root_files"] = {"ok": not missing_root and templates_ok, "missing": missing_root, "templates_ok": templates_ok}
    if missing_root:
        errors.append("missing package root file(s): " + ", ".join(missing_root))
    if not templates_ok:
        errors.append("templates/ directory is incomplete (missing AGENTS.md or policies/boundaries.md)")

    inv = verify_source_inventory(pkg, require_hooks=True, require_adapters=True)
    inv_ok = all(not v for v in inv.values())
    checks["inventory"] = {
        "ok": inv_ok,
        "missing": inv,
        "expected_counts": {
            "scripts": len(EXPECTED_MANAGED_SCRIPTS),
            "skills": len(EXPECTED_MANAGED_SKILLS),
            "hooks": len(EXPECTED_MANAGED_HOOKS),
            "adapters": len(EXPECTED_MANAGED_ADAPTERS),
        },
    }
    for comp, missing in inv.items():
        if missing:
            errors.append(f"missing {comp}: {', '.join(missing)}")

    # Ensure wrapper service roles never leak into a product package
    leaked_agents = (pkg / ".agents").exists()
    checks["no_wrapper_roles"] = {"ok": not leaked_agents}
    if leaked_agents:
        errors.append("wrapper .agents/ directory found inside product package root")

    build_id: str | None = None
    if inv_ok and is_pkg:
        manifest = build_delivery_manifest(pkg)
        build_id = str(manifest.get("build_id"))

    if check_exec and has_init:
        try:
            proc = subprocess.run(
                [sys.executable, "-B", str(pkg / "scripts" / "init_attic.py"), "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            exec_ok = proc.returncode == 0 and "--target" in proc.stdout
            checks["cli_invocation"] = {
                "ok": exec_ok,
                "rc": proc.returncode,
                "path_has_spaces": " " in pkg.as_posix(),
            }
            if not exec_ok:
                errors.append(f"init_attic.py --help failed (rc={proc.returncode})")
        except (OSError, subprocess.SubprocessError) as exc:
            checks["cli_invocation"] = {"ok": False, "error": str(exc)}
            errors.append(f"cannot invoke init_attic.py: {exc}")
    else:
        checks["cli_invocation"] = {"ok": False if check_exec else True, "skipped": not check_exec}

    skills_present = sum(
        1 for s in EXPECTED_MANAGED_SKILLS if (pkg / "skills" / s / "SKILL.md").is_file()
    )
    product_version = str(meta.get("product_version") or "") or version
    adapter_api = meta.get("adapter_api_version")
    workspace_schema = meta.get("workspace_schema_version")
    build_ok = bool(build_id) and len(build_id) == 12 and all(
        c in "0123456789abcdef" for c in build_id
    )
    versioning = {
        "product_version": product_version,
        "version": version,
        "build_id": build_id,
        "adapter_api_version": adapter_api,
        "workspace_schema_version": workspace_schema,
        "consistent": bool(
            product_version
            and product_version == version
            and build_ok
            and adapter_api in (2,)
            and workspace_schema in (1,)
        ),
    }
    if (
        meta.get("product_version") is not None
        or adapter_api is not None
        or workspace_schema is not None
    ) and not versioning["consistent"]:
        errors.append(
            "[PACKAGE-VERSIONING] four-parameter versioning inconsistent or "
            "unsupported: product_version=%r build_id=%r adapter_api_version=%r "
            "workspace_schema_version=%r"
            % (product_version, build_id, adapter_api, workspace_schema)
        )

    ok = not errors
    out: dict[str, Any] = {
        "status": "OK" if ok else "FAIL",
        "package_name": PRODUCT_PACKAGE_NAME if is_pkg else meta.get("name"),
        "package_root": pkg.as_posix(),
        "version": version,
        "versioning": versioning,
        "build_id": build_id,
        "skills_count": skills_present,
        "supported_harnesses": list(SUPPORTED_ADAPTER_HARNESSES),
        "init_attic_available": (pkg / "skills" / "init-attic" / "SKILL.md").is_file() and has_init,
        "checks": checks,
        "errors": errors,
        "rc": 0 if ok else 1,
    }
    if client_config_dir is not None:
        out["detected_global_adapters"] = detect_installed_adapters(
            None, client_config_dir=client_config_dir
        )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_package",
        description="Read-only verification of an installed or extracted meta-pc-corp package.",
    )
    parser.add_argument(
        "--package",
        default=None,
        help="Path to the meta-pc-corp package root (default: this script's package root)",
    )
    parser.add_argument(
        "--client-config-dir",
        default=None,
        help="Optional client config dir (e.g. OpenCode) for read-only global adapter detection",
    )
    parser.add_argument("--no-exec", action="store_true", help="Skip subprocess --help invocation check")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    pkg = Path(args.package).resolve() if args.package else Path(__file__).resolve().parents[1]
    result = verify_package(
        pkg,
        check_exec=not args.no_exec,
        client_config_dir=Path(args.client_config_dir) if args.client_config_dir else None,
    )
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        tag = result["status"]
        print(
            f"[PACKAGE-{tag}] name={result['package_name']} version={result['version']} "
            f"build_id={result['build_id']} skills={result['skills_count']}/{len(EXPECTED_MANAGED_SKILLS)}"
        )
        for err in result["errors"]:
            sys.stderr.write(f"  - {err}\n")
    return int(result["rc"])


if __name__ == "__main__":
    sys.exit(main())
