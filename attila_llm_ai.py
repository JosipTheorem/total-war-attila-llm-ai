"""Main launcher executable and sub-command dispatcher for ATTILA LLM AI."""

from __future__ import annotations

import ctypes
import multiprocessing
import os
import sys
import threading
import traceback

import app_paths


def _write_crash_log(formatted: str) -> object:
    log_path = app_paths.data_root() / "crash.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(formatted, encoding="utf-8")
    except OSError:
        pass
    return log_path


def _install_crash_hook() -> None:
    """Write unhandled GUI/thread crashes to crash.log so console=False builds never fail silently."""

    def _hook(exc_type: type[BaseException], exc_val: BaseException, exc_tb: object) -> None:
        formatted = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        log_path = _write_crash_log(formatted)
        if app_paths.is_frozen() and os.name == "nt":
            try:
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"ATTILA LLM AI encountered an unexpected error:\n\n{exc_val}\n\n"
                    f"Details were saved to:\n{log_path}",
                    "ATTILA LLM AI — Error",
                    0x10,
                )
            except Exception:  # noqa: BLE001
                pass
        else:
            sys.__excepthook__(exc_type, exc_val, exc_tb)

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        formatted = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        )
        _write_crash_log(f"[Thread: {getattr(args.thread, 'name', 'unknown')}]\n{formatted}")
        if not app_paths.is_frozen():
            sys.__excepthook__(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _hook
    threading.excepthook = _thread_hook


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
        _install_crash_hook()
        if sys.platform == "win32" and (sys.stdin is None or sys.stdout is None):
            try:
                import ctypes

                ctypes.windll.kernel32.AllocConsole()
                sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            except OSError:
                pass
        sys.argv = [sys.argv[0], *[arg for arg in args if arg != "--diplomatic-chat"]]
        from ai_agent.faction_ai.diplomatic_chat import main as chat_main

        raise SystemExit(chat_main())

    if "--uninstall" in args:
        from campaign_data.launcher.uninstall_app import main as uninstall_main

        raise SystemExit(uninstall_main([a for a in args if a != "--uninstall"]))

    _install_crash_hook()
    from campaign_data.launcher.web_app import main as gui_main

    gui_main()


if __name__ == "__main__":
    main()
