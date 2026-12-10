"""Standalone GUI entry point for Uninstall.exe."""

from __future__ import annotations

import multiprocessing
import sys

import app_paths


def main() -> int:
    multiprocessing.freeze_support()
    app_paths.ensure_runtime_sys_paths()
    from campaign_data.launcher.uninstall_app import main as uninstall_main

    return uninstall_main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
