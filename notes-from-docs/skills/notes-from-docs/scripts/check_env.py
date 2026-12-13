#!/usr/bin/env python3
"""
Check runtime environment, optional dependencies, and capabilities for notes-from-docs.

Usage:
    python3 check_env.py [--json]

Security note:
    Only boolean presence of OSS_* environment variables is inspected and reported.
    Secret values, prefixes, hashes, and lengths are never read or printed.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import platform
import shutil
import sys

_PACKAGES = (
    ("oss2", "oss2", "oss2"),
    ("fitz", "PyMuPDF", "PyMuPDF"),
    ("docx", "python-docx", "python-docx"),
    ("bs4", "beautifulsoup4", "beautifulsoup4"),
    ("PIL", "Pillow", "Pillow"),
    ("ocrmac", "ocrmac", "ocrmac"),
)

_OSS_ENV_KEYS = (
    "OSS_ACCESS_KEY_ID",
    "OSS_ACCESS_KEY_SECRET",
    "OSS_BUCKET_NAME",
    "OSS_ENDPOINT",
    "OSS_PATH_PREFIX",
    "OSS_CUSTOM_DOMAIN",
)


def _check_package(module_name: str, dist_name: str, pip_name: str) -> dict:
    spec = importlib.util.find_spec(module_name)
    installed = spec is not None
    version = None
    if installed:
        try:
            version = importlib.metadata.version(dist_name)
        except importlib.metadata.PackageNotFoundError:
            version = None
    return {
        "module": module_name,
        "pip_name": pip_name,
        "installed": installed,
        "version": version,
    }


def collect_env_report() -> dict:
    py_ok = sys.version_info >= (3, 9)
    packages = {
        mod: _check_package(mod, dist, pip_name)
        for mod, dist, pip_name in _PACKAGES
    }
    external_tools = {
        "soffice": bool(shutil.which("soffice") or shutil.which("libreoffice")),
        "textutil": bool(shutil.which("textutil")),
        "pdftoppm": bool(shutil.which("pdftoppm")),
    }
    # Strictly boolean presence check; never copy or expose credential strings.
    oss_env = {key: bool(os.environ.get(key, "").strip()) for key in _OSS_ENV_KEYS}

    sys_name = platform.system()
    capabilities = {
        "docx_extract": packages["docx"]["installed"],
        "doc_convert": packages["docx"]["installed"] and (
            external_tools["soffice"] or external_tools["textutil"]
        ),
        "pdf_extract": packages["fitz"]["installed"],
        "html_extract": packages["bs4"]["installed"],
        "mhtml_extract": True,
        "image_resize": packages["PIL"]["installed"],
        "macos_ocr": packages["ocrmac"]["installed"] and sys_name == "Darwin",
        "local_images": True,
        "oss_upload": (
            packages["oss2"]["installed"]
            and oss_env["OSS_ACCESS_KEY_ID"]
            and oss_env["OSS_ACCESS_KEY_SECRET"]
        ),
    }

    return {
        "ok": py_ok,
        "python": {
            "version": platform.python_version(),
            "major": sys.version_info.major,
            "minor": sys.version_info.minor,
            "micro": sys.version_info.micro,
            "executable": sys.executable,
            "ok": py_ok,
        },
        "platform": {
            "system": sys_name,
            "machine": platform.machine(),
        },
        "packages": packages,
        "external_tools": external_tools,
        "oss_env": oss_env,
        "capabilities": capabilities,
    }


def _print_text(report: dict) -> None:
    py = report["python"]
    print(f"Python: {py['version']} ({'OK >=3.9' if py['ok'] else 'FAIL <3.9'}) [{py['executable']}]")
    print(f"Platform: {report['platform']['system']} {report['platform']['machine']}")
    print("\nOptional Python packages:")
    missing_pip = []
    for mod, info in report["packages"].items():
        status = f"installed ({info['version'] or 'unknown'})" if info["installed"] else "missing"
        print(f"  - {mod:8s} ({info['pip_name']}): {status}")
        if not info["installed"]:
            missing_pip.append(info["pip_name"])

    print("\nExternal tools:")
    for name, present in report["external_tools"].items():
        print(f"  - {name:10s}: {'available' if present else 'not found'}")

    print("\nOSS environment variables (presence only):")
    for key, present in report["oss_env"].items():
        print(f"  - {key:22s}: {'set' if present else 'unset'}")

    print("\nCapabilities:")
    for cap, supported in report["capabilities"].items():
        print(f"  - {cap:14s}: {'yes' if supported else 'no'}")

    if missing_pip:
        print("\nSuggested install for missing packages:")
        print(f"  pip install {' '.join(missing_pip)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Check environment capabilities for notes-from-docs")
    ap.add_argument("--json", action="store_true", help="Output structured JSON report")
    args = ap.parse_args()

    report = collect_env_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_text(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
