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
# Safe cap below Windows CreateProcessW's 32,767-char command-line limit (checked after list2cmdline escaping).
MAX_WIN_CMDLINE_CHARS = 28_000
MAX_WIN_SYSTEM_PROMPT_CHARS = 24_000  # retained alias for callers/tests

# Token usage of the most recent claude result in this process.
last_usage: dict[str, int] | None = None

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
    # A faction turn re-reads its prompt within ~99 s; the 1 h subscription default costs 2x input to write, 5m 1.25x.
    "CLAUDE_CODE_PROMPT_CACHE_TTL": "5m",  # needs CLI 2.1.242+
}


from ai_agent.proc_utils import kill_process_tree, note_call, positive_cache, run_with_tree_timeout

_ORIG_SUBPROCESS_RUN = subprocess.run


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
    winget = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData/Local"))) / "Microsoft" / "WinGet"
    for path in (
        home / ".local" / "bin" / "claude.exe",
        home / ".local" / "bin" / "claude",
        home / ".claude" / "local" / "claude.exe",
        home / ".claude" / "local" / "claude.cmd",
        home / ".claude" / "local" / "claude",
        appdata / "npm" / "claude.cmd",
        winget / "Links" / "claude.exe",
        *(winget / "Packages").glob("Anthropic.ClaudeCode_*/claude.exe"),
    ):
        if path.is_file():
            return str(path)

    raise FileNotFoundError("claude CLI not found on PATH or standard install locations.")


@positive_cache(maxsize=8)
def cli_help(executable: str) -> str:
    """Return `claude --help` text (cached on success), or "" when it cannot be read."""
    try:
        res = run_with_tree_timeout(
            [executable, "--help"],
            timeout=20.0,
            orig_run=_ORIG_SUBPROCESS_RUN,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    text = f"{res.stdout or ''}\n{res.stderr or ''}"
    return text if text.strip() else ""


def _supports(help_text: str, flag: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_text or "") is not None


def _is_windows_batch(executable: str | None) -> bool:
    if os.name != "nt" or not executable:
        return False
    return Path(executable).suffix.lower() in (".cmd", ".bat")


def _fits_system_prompt_arg(text: str, *, executable: str | None = None) -> bool:
    if os.name != "nt":
        return True
    if _is_windows_batch(executable):
        return False  # cmd.exe has an 8,191-char limit and breaks on newlines / metacharacters
    if len(text) > MAX_WIN_SYSTEM_PROMPT_CHARS:
        return False
    # Check escaped command-line length with headroom for remaining CLI flags.
    return len(subprocess.list2cmdline(["--system-prompt", text])) <= MAX_WIN_CMDLINE_CHARS - 2048


def result_usage(payload: dict[str, Any]) -> dict[str, int] | None:
    """Normalize token usage from a Claude CLI result payload, or None."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return None
    out: dict[str, int] = {}
    in_tok = usage.get("input_tokens")
    cache_read = usage.get("cache_read_input_tokens")
    cache_create = usage.get("cache_creation_input_tokens")
    out_tok = usage.get("output_tokens")
    details = usage.get("output_tokens_details")
    think_tok = details.get("thinking_tokens") if isinstance(details, dict) else None
    if isinstance(in_tok, (int, float)):
        out["input_tokens"] = int(in_tok)
    if isinstance(cache_read, (int, float)):
        out["cache_read_tokens"] = int(cache_read)
    if isinstance(cache_create, (int, float)):
        out["cache_creation_tokens"] = int(cache_create)
    by_lifetime = usage.get("cache_creation")
    five_min = by_lifetime.get("ephemeral_5m_input_tokens") if isinstance(by_lifetime, dict) else None
    if isinstance(five_min, (int, float)) and five_min:
        out["cache_5m_tokens"] = int(five_min)  # part of cache_creation_tokens; the rest was written for 1 h
    if isinstance(think_tok, (int, float)):
        out["thinking_tokens"] = int(think_tok)
    if isinstance(out_tok, (int, float)):
        out["output_tokens"] = int(out_tok)
    if out:
        out["total_tokens"] = (
            out.get("input_tokens", 0)
            + out.get("cache_read_tokens", 0)
            + out.get("cache_creation_tokens", 0)
            + out.get("output_tokens", 0)
        )
    return out or None


def result_model(payload: dict[str, Any]) -> str | None:
    """Exact model ID that wrote the reply (`sonnet` changes meaning between CLI versions)."""
    models = payload.get("modelUsage")
    if not isinstance(models, dict) or not models:
        return None
    return str(max(models, key=lambda m: (models[m] or {}).get("outputTokens") or 0 if isinstance(models[m], dict) else 0))


def build_command(
    executable: str,
    *,
    model: str | None = None,
    thinking: str | None = None,
    streaming: bool = True,
    help_text: str | None = None,
    system_prompt: str | None = None,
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
        custom = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        chosen_system = custom if (custom and _fits_system_prompt_arg(custom, executable=executable)) else SYSTEM_PROMPT
        cmd.extend(["--system-prompt", chosen_system])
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
    global last_usage
    if payload.get("is_error") or payload.get("subtype") not in (None, "success"):
        detail = payload.get("result") or payload.get("subtype") or payload
        raise RuntimeError(f"claude error: {detail}")
    last_usage = result_usage(payload)
    note_call(last_usage, result_model(payload))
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
        system_prompt: str | None = None,
        workdir: str | Path | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.model = model
        self.thinking = thinking
        self.timeout = float(timeout)
        self.system_prompt = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        self._external_workdir = str(workdir) if workdir is not None else None
        self._owns_workdir = False
        self._used_custom_system_prompt: bool | None = None
        self.session_id: str | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._workdir: str | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr_chunks: deque[str] = deque(maxlen=200)
        self._turns_completed = 0
        self._closed = False
        self.last_usage: dict[str, int] | None = None
        self.usage_log: list[dict[str, int]] = []
        self.app_build: str | None = None  # "<exact model> <CLI version>"
        self._cli_version = ""

    @property
    def supports_custom_system_prompt(self) -> bool:
        if self._used_custom_system_prompt is not None:
            return self._used_custom_system_prompt
        try:
            exe = find_claude()
            if not _supports(cli_help(exe), "--system-prompt"):
                return False
        except OSError:
            return False
        if self.system_prompt and not _fits_system_prompt_arg(self.system_prompt, executable=exe):
            return False
        return not _is_windows_batch(exe)

    @property
    def is_alive(self) -> bool:
        return not self._closed and (self._proc is None or self._proc.poll() is None)

    def prestart(self) -> None:
        """Spawn the CLI early so it idles on stdin; no model call happens until ask()."""
        self._start()

    def _start(self) -> None:
        if self._closed:
            raise RuntimeError("claude session is closed")
        if self._proc is not None:
            return
        executable = find_claude()
        help_text = cli_help(executable)
        cmd = build_command(
            executable,
            model=self.model,
            thinking=self.thinking,
            help_text=help_text,
            system_prompt=self.system_prompt,
        )
        if self._external_workdir:
            Path(self._external_workdir).mkdir(parents=True, exist_ok=True)
            self._workdir = self._external_workdir
            self._owns_workdir = False
        else:
            self._workdir = tempfile.mkdtemp(prefix="tw_claude_")
            self._owns_workdir = True
        if self.system_prompt:
            self._used_custom_system_prompt = (
                "--system-prompt" in cmd
                and cmd[cmd.index("--system-prompt") + 1] == self.system_prompt
            )
        else:
            self._used_custom_system_prompt = "--system-prompt" in cmd and not _is_windows_batch(executable)
        self._lines = queue.Queue()
        self._stderr_chunks = deque(maxlen=200)
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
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
                if hasattr(proc_ref.stdout, "close"):
                    proc_ref.stdout.close()

        def _read_stderr() -> None:
            assert proc_ref.stderr is not None
            try:
                for line in proc_ref.stderr:
                    stderr_ref.append(line)
            finally:
                if hasattr(proc_ref.stderr, "close"):
                    proc_ref.stderr.close()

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
            if isinstance(evt.get("claude_code_version"), str):
                self._cli_version = evt["claude_code_version"]
            if evt.get("type") == "result":
                text = _extract_result_text(evt)
                self.app_build = f"{result_model(evt) or ''} {self._cli_version}".strip() or None
                self.last_usage = result_usage(evt)
                if self.last_usage:
                    self.usage_log.append(self.last_usage)
                return text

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
            self._closed = False
            reply = self._ask_once(prompt)
        self._turns_completed += 1
        return reply

    def close(self, *, kill: bool = False) -> None:
        self._closed = True
        proc, workdir, owns_workdir = self._proc, self._workdir, self._owns_workdir
        self._proc, self._workdir, self._owns_workdir = None, None, False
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
                kill_process_tree(proc, wait_s=2.0)
        if workdir and owns_workdir:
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
    system_prompt: str | None = None,
    workdir: str | Path | None = None,
) -> str | dict[str, Any]:
    """Send one prompt to the local claude CLI and return the response text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must not be empty")
    if timeout <= 0:
        raise ValueError("timeout must be positive")

    executable = find_claude()
    help_text = cli_help(executable)
    cmd = build_command(
        executable,
        model=model,
        thinking=thinking,
        streaming=False,
        help_text=help_text,
        system_prompt=system_prompt,
    )
    if dry_run:
        return {
            "executable": executable,
            "arguments": cmd,
            "prompt": prompt,
            "model": model,
            "thinking": thinking,
            "timeout": timeout,
        }

    if workdir is not None:
        wd_path = Path(workdir)
        wd_path.mkdir(parents=True, exist_ok=True)
        res = run_with_tree_timeout(
            cmd,
            input=prompt,
            timeout=timeout,
            cwd=str(wd_path),
            env=build_env(thinking, help_text),
            orig_run=_ORIG_SUBPROCESS_RUN,
        )
    else:
        with tempfile.TemporaryDirectory(prefix="tw_claude_", ignore_cleanup_errors=True) as tmp_workdir:
            res = run_with_tree_timeout(
                cmd,
                input=prompt,
                timeout=timeout,
                cwd=tmp_workdir,
                env=build_env(thinking, help_text),
                orig_run=_ORIG_SUBPROCESS_RUN,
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
