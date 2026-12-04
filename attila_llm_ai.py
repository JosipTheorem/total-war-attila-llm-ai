"""Main launcher executable and sub-command dispatcher for ATTILA LLM AI."""

from __future__ import annotations

import multiprocessing
import sys

import app_paths


def main(argv: list[str] | None = None) -> None:
    multiprocessing.freeze_support()
    app_paths.ensure_runtime_sys_paths()
    args = list(sys.argv[1:] if argv is None else argv)

    if "--worker" in args:
        if hasattr(sys.stdout, "reconfigure"):
            try:
                sys.stdout.reconfigure(line_buffering=True)
            except Exception:
                pass
        from campaign_data.launcher.worker import main as worker_main

        worker_main()
        return

    if "--diplomatic-chat" in args:
        sys.argv = [sys.argv[0], *[arg for arg in args if arg != "--diplomatic-chat"]]
        from ai_agent.faction_ai.diplomatic_chat import main as chat_main

        raise SystemExit(chat_main())

    if "--uninstall" in args:
        from campaign_data.launcher.uninstall_app import main as uninstall_main

        raise SystemExit(uninstall_main([a for a in args if a != "--uninstall"]))

    from campaign_data.launcher.app import main as gui_main

    gui_main()


if __name__ == "__main__":
    main()
