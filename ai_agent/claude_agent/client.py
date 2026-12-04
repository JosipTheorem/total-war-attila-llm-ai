"""Simple official Claude Code (`claude`) CLI wrapper.

Runs the locally installed Claude Code CLI in print mode, signed in with the
user's own Claude subscription. Turns are sent over `--input-format stream-json`
so one process keeps a conversation across intra-turn steps, like AgySession.

The game AI does not need tools, project files, MCP servers or the coding system
prompt, so every process starts in an empty temp folder with tools switched off
and a short system prompt (where the installed CLI supports those flags). User,
project and local settings, CLAUDE.md, skills, slash commands, plugins, hooks and
MCP servers are not loaded either, and non-essential background traffic is off.
`--bare` is not used: it ignores the subscription (OAuth) login.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

SYSTEM_PROMPT = (
    "You are a strategy AI for a faction in the game Total War: ATTILA. "
    "Follow the user's instructions exactly. When asked for JSON, reply with only that JSON."
)

# Fallback when the installed CLI has no `--effort` flag: cap extended thinking tokens instead.
_THINKING_TOKENS = {"low": "4000", "medium": "10000", "high": "31999", "xhigh": "48000", "max": "63999"}

# By default a stray ANTHROPIC_API_KEY would switch Claude Code to per-token API billing.
# The project prefers the user's existing subscription login, so the key is not passed on
# unless TW_CLAUDE_ALLOW_API_KEY=1 is set.
_API_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

# Documented Claude Code env switches. Verified with Claude Code 2.1.332: the subscription
# login still works, and non-essential traffic off saved ~30 input tokens and ~1 s per call.
_QUIET_ENV = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",  # no autoupdater, telemetry, error reports
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
}


def _no_window_kwargs() -> dict[str, Any]:
    """Prevent Windows console windows from flashing and stealing fullscreen focus."""
    if os.name != "nt":
        return {}
    kwargs: dict[str, Any] = {}
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if create_no_window:
        kwargs["creationflags"] = create_no_window
    startupinfo_cls = getattr(subprocess, "STARTUPINFO", None)
    if startupinfo_cls is not None:
        si = startupinfo_cls()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = si
    return kwargs


def find_claude() -> str:
    """Find the official claude CLI on PATH or common install locations."""
    found = shutil.which("claude")
    if found:
        return found

    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", str(home / "AppData/Roaming")))
    for path in (
        home / ".local" / "bin" / "claude.exe",
        home / ".local" / "bin" / "claude",
        home / ".claude" / "local" / "claude.exe",
        home / ".claude" / "local" / "claude.cmd",
        home / ".claude" / "local" / "claude",
        appdata / "npm" / "claude.cmd",
    ):
        if path.is_file():
            return str(path)

    raise FileNotFoundError("claude CLI not found on PATH or standard install locations.")


@functools.lru_cache(maxsize=8)
def cli_help(executable: str) -> str:
    """Return `claude --help` text (cached), or "" when it cannot be read."""
    try:
        res = subprocess.run(
            [executable, "--help"],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=20,
            shell=False,
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return f"{res.stdout or ''}\n{res.stderr or ''}"


def _supports(help_text: str, flag: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_text or "") is not None


def build_command(
    executable: str,
    *,
    model: str | None = None,
    thinking: str | None = None,
    streaming: bool = True,
    help_text: str | None = None,
) -> list[str]:
    """Build `claude -p` args. Optional flags are only added when the installed CLI lists them."""
    flags = cli_help(executable) if help_text is None else help_text
    cmd = [executable, "-p"]
    if streaming:
        cmd.extend(["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"])
    else:
        cmd.extend(["--output-format", "json"])
    if model and model.strip():
        cmd.extend(["--model", model.strip()])
    if thinking and thinking.strip() and _supports(flags, "--effort"):
        cmd.extend(["--effort", thinking.strip()])
    if _supports(flags, "--system-prompt"):
        cmd.extend(["--system-prompt", SYSTEM_PROMPT])
    if _supports(flags, "--tools"):
        cmd.extend(["--tools", ""])
    if _supports(flags, "--strict-mcp-config"):
        cmd.append("--strict-mcp-config")
    if _supports(flags, "--no-session-persistence"):
        cmd.append("--no-session-persistence")
    if _supports(flags, "--setting-sources"):
        cmd.extend(["--setting-sources", ""])  # no user/project/local settings, hooks or plugins
    if _supports(flags, "--safe-mode"):
        cmd.append("--safe-mode")  # no CLAUDE.md, skills, plugins, hooks, custom commands or agents
    if _supports(flags, "--disable-slash-commands"):
        cmd.append("--disable-slash-commands")
    if _supports(flags, "--permission-prompts"):
        cmd.extend(["--permission-prompts", "none"])  # nothing can wait on a permission prompt
    return cmd


def build_env(thinking: str | None, help_text: str) -> dict[str, str]:
    env = dict(os.environ)
    for key, value in _QUIET_ENV.items():
        env.setdefault(key, value)  # an explicit user value wins
    if env.get("TW_CLAUDE_ALLOW_API_KEY") != "1":
        for var in _API_KEY_VARS:
            env.pop(var, None)
    effort = (thinking or "").strip()
    if effort and not _supports(help_text, "--effort") and effort in _THINKING_TOKENS:
        env["MAX_THINKING_TOKENS"] = _THINKING_TOKENS[effort]
    return env


def _extract_result_text(payload: dict[str, Any]) -> str:
    if payload.get("is_error") or payload.get("subtype") not in (None, "success"):
        detail = payload.get("result") or payload.get("subtype") or payload
        raise RuntimeError(f"claude error: {detail}")
    val = payload.get("result")
    if isinstance(val, str) and val.strip():
        return val.strip()
    raise RuntimeError(f"claude result contained no text: {payload}")


def parse_response(stdout: str) -> str:
    """Extract reply text from claude `json` / `stream-json` (or plain text) stdout."""
    raw = (stdout or "").strip()
    if not raw:
        raise RuntimeError("claude returned an empty response")
    results: list[dict[str, Any]] = []
    for line in raw.splitlines():
        try:
            evt = json.loads(line.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(evt, dict) and evt.get("type") == "result":
            results.append(evt)
    if not results:
        try:
            whole = json.loads(raw)
        except json.JSONDecodeError:
            return raw
        if isinstance(whole, list):
            results = [e for e in whole if isinstance(e, dict) and e.get("type") == "result"]
        elif isinstance(whole, dict):
            results = [whole]
    if results:
        return _extract_result_text(results[-1])
    return raw


def _user_line(prompt: str) -> str:
    return json.dumps(
        {"type": "user", "message": {"role": "user", "content": prompt}},
        ensure_ascii=False,
    ) + "\n"


class ClaudeSession:
    """Persistent `claude -p` stream-json session keeping one conversation across intra-turn steps."""

    def __init__(
        self,
        *,
        model: str | None = None,
        thinking: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.model = model
        self.thinking = thinking
        self.timeout = float(timeout)
        self.session_id: str | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._workdir: str | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr_chunks: deque[str] = deque(maxlen=200)
        self._turns_completed = 0

    @property
    def is_alive(self) -> bool:
        return self._proc is None or self._proc.poll() is None

    def prestart(self) -> None:
        """Spawn the CLI early so it idles on stdin; no model call happens until ask()."""
        self._start()

    def _start(self) -> None:
        if self._proc is not None:
            return
        executable = find_claude()
        help_text = cli_help(executable)
        cmd = build_command(executable, model=self.model, thinking=self.thinking, help_text=help_text)
        self._workdir = tempfile.mkdtemp(prefix="tw_claude_")
        self._lines = queue.Queue()
        self._stderr_chunks = deque(maxlen=200)
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            shell=False,
            cwd=self._workdir,
            env=build_env(self.thinking, help_text),
            **_no_window_kwargs(),
        )
        proc_ref, lines_ref, stderr_ref = self._proc, self._lines, self._stderr_chunks

        def _read_stdout() -> None:
            assert proc_ref.stdout is not None
            try:
                for line in proc_ref.stdout:
                    lines_ref.put(line)
            finally:
                lines_ref.put(None)

        def _read_stderr() -> None:
            assert proc_ref.stderr is not None
            for line in proc_ref.stderr:
                stderr_ref.append(line)

        threading.Thread(target=_read_stdout, daemon=True).start()
        threading.Thread(target=_read_stderr, daemon=True).start()

    def _detail(self) -> str:
        return "".join(self._stderr_chunks).strip()[-300:]

    def _ask_once(self, prompt: str) -> str:
        self._start()
        assert self._proc is not None and self._proc.stdin is not None
        if self._proc.poll() is not None:
            raise RuntimeError(f"claude session exited unexpectedly (exit {self._proc.returncode}): {self._detail()}")
        try:
            self._proc.stdin.write(_user_line(prompt))
            self._proc.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"claude session stdin write failed ({exc}): {self._detail()}") from exc

        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close(kill=True)
                raise TimeoutError(f"claude session timed out after {self.timeout:.1f}s waiting for response")
            try:
                line = self._lines.get(timeout=min(0.25, remaining))
            except queue.Empty:
                if self._proc.poll() is not None and self._lines.empty():
                    raise RuntimeError(f"claude session ended without result (exit {self._proc.returncode}): {self._detail()}")
                continue
            if line is None:
                raise RuntimeError(f"claude stream closed before result (exit {self._proc.poll()}): {self._detail()}")
            try:
                evt = json.loads(line.strip())
            except json.JSONDecodeError:
                continue
            if not isinstance(evt, dict):
                continue
            if isinstance(evt.get("session_id"), str) and evt["session_id"]:
                self.session_id = evt["session_id"]
            if evt.get("type") == "result":
                return _extract_result_text(evt)

    def ask(self, prompt: str) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must not be empty")
        try:
            reply = self._ask_once(prompt)
        except RuntimeError as exc:
            # A freshly spawned process can exit before accepting its first message.
            # Retry once on a fresh process when no conversation context exists yet.
            if self._turns_completed != 0 or str(exc).startswith("claude error:"):
                raise
            self.close(kill=True)
            reply = self._ask_once(prompt)
        self._turns_completed += 1
        return reply

    def close(self, *, kill: bool = False) -> None:
        proc, workdir = self._proc, self._workdir
        self._proc, self._workdir = None, None
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if not kill:
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    kill = True
            if kill and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)

    def __enter__(self) -> ClaudeSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def send_message(
    prompt: str,
    *,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 60.0,
    dry_run: bool = False,
) -> str | dict[str, Any]:
    """Send one prompt to the local claude CLI and return the response text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must not be empty")
    if timeout <= 0:
        raise ValueError("timeout must be positive")

    executable = find_claude()
    help_text = cli_help(executable)
    cmd = build_command(executable, model=model, thinking=thinking, streaming=False, help_text=help_text)
    if dry_run:
        return {
            "executable": executable,
            "arguments": cmd,
            "prompt": prompt,
            "model": model,
            "thinking": thinking,
            "timeout": timeout,
        }

    with tempfile.TemporaryDirectory(prefix="tw_claude_") as workdir:
        res = subprocess.run(
            cmd,
            input=prompt,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=timeout,
            shell=False,
            cwd=workdir,
            env=build_env(thinking, help_text),
            **_no_window_kwargs(),
        )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()[-300:]
        raise RuntimeError(f"claude failed (exit {res.returncode}): {detail}")
    return parse_response(res.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a prompt through the local Claude Code (`claude`) CLI.")
    parser.add_argument("--prompt", required=True, help="Prompt text, or '-' to read from stdin.")
    parser.add_argument("--model", default=None, help="Model alias or name (optional, e.g. sonnet or opus).")
    parser.add_argument("--thinking", "--effort", dest="thinking", default=None, help="Thinking effort.")
    parser.add_argument("--timeout", type=float, default=60.0, help="Timeout in seconds.")
    parser.add_argument("--dry-run", action="store_true", help="Print command details without running.")
    args = parser.parse_args(argv)

    prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
    try:
        out = send_message(
            prompt,
            model=args.model,
            thinking=args.thinking,
            timeout=args.timeout,
            dry_run=args.dry_run,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(out, indent=2, ensure_ascii=False) if isinstance(out, dict) else out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
