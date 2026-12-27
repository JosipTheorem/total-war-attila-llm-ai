"""Windows-safe subprocess helpers: process-tree kill and timeout-safe execution."""

from __future__ import annotations

import functools
import os
import subprocess
import threading
from typing import Any, Callable, TypeVar

_T = TypeVar("_T")
_TRUE_SUBPROCESS_RUN = subprocess.run
_call_info = threading.local()


def note_call(usage: dict[str, int] | None, build: str | None = None) -> None:
    """Remember what the AI app reported about the call this thread just made."""
    _call_info.last = {k: v for k, v in (("usage", usage), ("ai_build", build)) if v}


def take_call_info() -> dict[str, Any]:
    """`usage` / `ai_build` of this thread's latest call (empty when not reported), then forget it."""
    info, _call_info.last = getattr(_call_info, "last", None) or {}, None
    return info


def positive_cache(maxsize: int = 8) -> Callable[[Callable[..., _T]], Callable[..., _T]]:
    """Like lru_cache, but never caches empty/falsy failure results (and preserves __wrapped__ + cache_clear)."""
    def decorator(fn: Callable[..., _T]) -> Callable[..., _T]:
        cache: dict[tuple[Any, ...], _T] = {}
        lock = threading.Lock()

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> _T:
            key = args if not kwargs else (args, tuple(sorted(kwargs.items())))
            with lock:
                if key in cache:
                    return cache[key]
            val = fn(*args, **kwargs)
            if val:
                with lock:
                    if len(cache) >= maxsize and key not in cache:
                        cache.pop(next(iter(cache)), None)
                    cache[key] = val
            return val

        def cache_clear() -> None:
            with lock:
                cache.clear()

        wrapper.cache_clear = cache_clear  # type: ignore[attr-defined]
        return wrapper

    return decorator


def no_window_kwargs() -> dict[str, Any]:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def kill_process_tree(proc: subprocess.Popen[Any] | None, *, wait_s: float = 2.0) -> None:
    """Terminate `proc` and (on Windows) all child/grandchild processes (e.g. cmd.exe -> node.exe)."""
    if proc is None:
        return
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and isinstance(pid, int) and pid > 0 and proc.poll() is None:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=5.0,
                shell=False,
                **no_window_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=wait_s)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_with_tree_timeout(
    cmd: list[str],
    *,
    input: str | None = None,  # noqa: A002
    timeout: float | None = None,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    orig_run: Any = None,
) -> subprocess.CompletedProcess[str]:
    """Run a CLI command with UTF-8 `errors='replace'` and process-tree kill on Windows timeout.

    When `subprocess.run` has been monkey-patched by unit tests (`subprocess.run is not orig_run`),
    delegates to `subprocess.run` so existing mocks stay intact.
    """
    if subprocess.run is not _TRUE_SUBPROCESS_RUN or (orig_run is not None and subprocess.run is not orig_run):
        return subprocess.run(
            cmd,
            input=input,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            shell=False,
            cwd=cwd,
            env=env,
            **no_window_kwargs(),
        )

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        cwd=cwd,
        env=env,
        **no_window_kwargs(),
    )
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        # The whole command line holds the system prompt (18 KB); errors only need the program name.
        exc.cmd = os.path.basename(str(cmd[0] if isinstance(cmd, (list, tuple)) and cmd else cmd))
        kill_process_tree(proc)
        try:
            rem_out, rem_err = proc.communicate(timeout=1.0)
            if exc.output is None and rem_out:
                exc.output = rem_out
            if exc.stderr is None and rem_err:
                exc.stderr = rem_err
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        try:
            proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise exc
    return subprocess.CompletedProcess(cmd, proc.returncode, out or "", err or "")
