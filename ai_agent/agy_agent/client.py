"""Simple official Antigravity (`agy`) CLI wrapper.

The game AI needs no project files or tools, so every agy process starts in an
empty temp folder (no workspace files, AGENTS.md or GEMINI.md to pick up), with
an isolated embedded server (`--no-server`), slash-command / skill expansion off,
and terminal commands sandboxed, where the installed CLI lists those flags.
Finished or timed-out game conversations are deleted automatically via
`agy conversations clean -y <id>` so temporary per-turn transcripts never pile up
in `~/.gemini/antigravity-cli` or auto-resume on a later `agy` server restart.
agy 1.5.20 has no flag or `--settings` key to remove tools or replace its system prompt.

config.AGY_GAME_AGENT (on by default, no launcher toggle): a custom `tw_game` agent file
with `tools: []` and a short game prompt is written into the temp folder and selected with
`--agent tw_game` when `agy --help` lists `--agent` (older agy falls back to the plain call).
This is agy's equivalent of the tool-less game mode the codex and claude wrappers always use. Optional (config.AGY_JSON_SCHEMA, off by default): `--json-schema`
with a generic object schema, preferring agy's `structured_output` when it is non-empty.
The last result's token usage is kept in `AgySession.last_usage` / `last_usage`.
"""

from __future__ import annotations

import argparse
import atexit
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
from pathlib import Path
from typing import Any, Iterable

_PROBE_POPEN = subprocess.Popen

GAME_AGENT_NAME = "tw_game"
GAME_SYSTEM_PROMPT = (
    "You are a strategy AI for a faction in the game Total War: ATTILA. "
    "Follow the user's instructions exactly. When asked for JSON, reply with only that JSON."
)
GENERIC_JSON_SCHEMA = '{"type":"object"}'
_USAGE_KEYS = ("input_tokens", "cache_read_tokens", "thinking_tokens", "output_tokens", "total_tokens")
# Extra grace seconds past `--print-timeout` so agy cancels its own turn cleanly before Python force-kills the tree.
_KILL_GRACE_S = 5.0
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# Token usage of the most recent agy result in this process (send_message or a session).
last_usage: dict[str, int] | None = None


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


def _read_cli_output(cmd: list[str], timeout: float = 20.0) -> str | None:
    """Run a quick read-only CLI probe (`--help`, `features list`) and return stdout+stderr.

    Uses the Popen captured at import so session code that mocks subprocess in tests
    never sees these probes. Returns None when the command fails or cannot run.
    """
    try:
        proc = _PROBE_POPEN(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            **_no_window_kwargs(),
        )
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc)
            return None
    except Exception:  # noqa: BLE001 - a failed probe only means "no optional flags"
        return None
    if proc.returncode != 0 and not (out or "").strip():
        return None
    return f"{out or ''}\n{err or ''}"


def find_agy() -> str:
    """Find the official agy CLI on PATH or common install locations."""
    found = shutil.which("agy")
    if found:
        return found

    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData/Local")))
    for path in (
        home / ".gemini" / "bin" / "agy.exe",
        home / ".gemini" / "bin" / "agy",
        local / "agy" / "bin" / "agy.exe",
        home / ".local" / "bin" / "agy",
        local / "Microsoft" / "WinGet" / "Links" / "agy.exe",
        *(local / "Microsoft" / "WinGet" / "Packages").glob("Google.AntigravityCLI_*/agy.exe"),
    ):
        if path.is_file():
            return str(path)

    raise FileNotFoundError("agy CLI not found on PATH or standard install locations.")


@positive_cache(maxsize=8)
def cli_help(executable: str) -> str:
    """Return `agy --help` text (cached on success), or "" when it cannot be read."""
    return _read_cli_output([executable, "--help"]) or ""


@positive_cache(maxsize=2)
def cli_version(executable: str) -> str:
    """Installed agy version, or "" when it cannot be read."""
    return (_read_cli_output([executable, "--version"]) or "").strip()[:40]


def _supports(help_text: str, flag: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_text or "") is not None


def _is_conversation_uuid(value: Any) -> bool:
    return isinstance(value, str) and _UUID_RE.match(value.strip()) is not None


def extract_conversation_ids(stdout: str | None) -> list[str]:
    """Extract unique UUID `conversation_id` values from agy `stream-json` NDJSON lines."""
    if not stdout:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or "conversation_id" not in line:
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(evt, dict):
            continue
        candidates: list[Any] = [evt.get("conversation_id")]
        for nested_key in ("init", "step_update", "result"):
            nested = evt.get(nested_key)
            if isinstance(nested, dict):
                candidates.append(nested.get("conversation_id"))
        for cand in candidates:
            if _is_conversation_uuid(cand):
                cid = cand.strip()
                if cid not in seen:
                    seen.add(cid)
                    found.append(cid)
    return found


_CLEANUP_QUEUE: queue.Queue[tuple[str, str] | None] = queue.Queue()
_CLEANUP_THREAD: threading.Thread | None = None
_CLEANUP_LOCK = threading.Lock()


def _cleanup_conversations_now(executable: str, conversation_ids: list[str], *, timeout: float = 30.0) -> None:
    """Run `agy conversations clean -y <id...>` once to delete finished game conversations from disk."""
    ids = [cid.strip() for cid in conversation_ids if _is_conversation_uuid(cid)]
    if not ids or not executable:
        return
    try:
        proc = _PROBE_POPEN(
            [executable, "conversations", "clean", "-y", *ids],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            **_no_window_kwargs(),
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc)
    except Exception:  # noqa: BLE001 - best-effort cleanup must never break gameplay
        pass


def _cleanup_worker() -> None:
    while True:
        item = _CLEANUP_QUEUE.get()
        if item is None:
            _CLEANUP_QUEUE.task_done()
            return
        exe, first_cid = item
        batch: list[str] = [first_cid]
        extra_tasks = 0
        # Coalesce any simultaneously queued IDs for the same executable into one CLI call.
        while len(batch) < 32:
            try:
                nxt = _CLEANUP_QUEUE.get_nowait()
            except queue.Empty:
                break
            if nxt is None:
                _CLEANUP_QUEUE.put(None)
                _CLEANUP_QUEUE.task_done()
                break
            n_exe, n_cid = nxt
            if n_exe == exe:
                if n_cid not in batch:
                    batch.append(n_cid)
                extra_tasks += 1
            else:
                _CLEANUP_QUEUE.put(nxt)
                _CLEANUP_QUEUE.task_done()
                break
        try:
            _cleanup_conversations_now(exe, batch)
        finally:
            _CLEANUP_QUEUE.task_done()
            for _ in range(extra_tasks):
                _CLEANUP_QUEUE.task_done()


def _flush_cleanup_queue(timeout: float = 5.0) -> None:
    """Wait briefly on interpreter shutdown so one-shot calls finish deleting temp conversations."""
    deadline = time.monotonic() + max(0.1, timeout)
    while _CLEANUP_QUEUE.unfinished_tasks > 0 and time.monotonic() < deadline:
        time.sleep(0.02)


atexit.register(_flush_cleanup_queue)


def _schedule_conversation_cleanup(
    executable: str | None,
    conversation_ids: Iterable[str],
    *,
    help_text: str | None = None,
) -> None:
    """Queue temporary game conversation IDs for serialized background deletion when supported."""
    global _CLEANUP_THREAD
    if not executable:
        return
    ids = [cid.strip() for cid in conversation_ids if _is_conversation_uuid(cid)]
    if not ids:
        return
    flags = cli_help(executable) if help_text is None else help_text
    if not _supports(flags, "conversations"):
        return
    with _CLEANUP_LOCK:
        if _CLEANUP_THREAD is None or not _CLEANUP_THREAD.is_alive():
            _CLEANUP_THREAD = threading.Thread(
                target=_cleanup_worker,
                name="tw-agy-conv-cleanup",
                daemon=True,
            )
            _CLEANUP_THREAD.start()
    for cid in ids:
        _CLEANUP_QUEUE.put((executable, cid))


def config_flag(name: str) -> bool:
    """Read an AGY_* switch from ai_agent.faction_ai.config (False when unavailable)."""
    try:
        from ai_agent.faction_ai import config
    except Exception:  # noqa: BLE001 - the client also runs standalone
        return False
    return bool(getattr(config, name, False))


def _atomic_write_text(path: Path, text: str) -> None:
    """Write `text` atomically only when missing or different (safe for Windows shared workdirs)."""
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(4):
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp_name, path)
            return
        except PermissionError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            try:
                if path.is_file() and path.read_text(encoding="utf-8") == text:
                    return
            except OSError:
                pass
            if attempt == 3:
                raise
            time.sleep(0.02 * (attempt + 1))
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def write_game_agent(folder: str | Path, *, system_prompt: str | None = None) -> Path:
    """Write the `tw_game` custom agent into `<folder>/.agents/agents/`."""
    agents_dir = Path(folder) / ".agents" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    path = agents_dir / f"{GAME_AGENT_NAME}.md"
    body = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else GAME_SYSTEM_PROMPT
    content = (
        "---\n"
        f"name: {GAME_AGENT_NAME}\n"
        "description: Total War ATTILA faction strategy AI (no tools)\n"
        "tools: []\n"
        "mainAgent: true\n"
        "subagent: false\n"
        "model: inherit\n"
        "---\n"
        f"{body}\n"
    )
    _atomic_write_text(path, content)
    return path


def result_usage(payload: dict[str, Any]) -> dict[str, int] | None:
    """Token counts from an agy result payload's `usage`, or None."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return None
    out = {k: int(usage[k]) for k in _USAGE_KEYS if isinstance(usage.get(k), (int, float))}
    return out or None


def build_command(
    executable: str,
    *,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 60.0,
    help_text: str | None = None,
    game_agent: bool = False,
    json_schema: bool = False,
) -> list[str]:
    """Build `agy` stream-json command args. Optional flags are only added when `agy --help` lists them."""
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    flags = cli_help(executable) if help_text is None else help_text

    cmd = [
        executable,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--print-timeout",
        f"{max(1, int(round(timeout)))}s",
    ]
    if model and model.strip():
        cmd.extend(["--model", model.strip()])
    if thinking and thinking.strip():
        cmd.extend(["--effort", thinking.strip()])
    if _supports(flags, "--no-server"):
        cmd.append("--no-server")
    if _supports(flags, "--disable-slash-commands"):
        cmd.append("--disable-slash-commands")
    if _supports(flags, "--sandbox"):
        cmd.append("--sandbox")
    if game_agent and _supports(flags, "--agent"):
        cmd.extend(["--agent", GAME_AGENT_NAME])
    if json_schema and _supports(flags, "--json-schema"):
        cmd.extend(["--json-schema", GENERIC_JSON_SCHEMA])
    return cmd


def _prepare_workdir(cmd: list[str], folder: str | Path, *, system_prompt: str | None = None) -> None:
    if "--agent" in cmd:
        write_game_agent(folder, system_prompt=system_prompt)


def _extract_result_text(payload: dict[str, Any]) -> str:
    global last_usage
    if payload.get("is_error") or payload.get("status") not in (None, "SUCCESS", "success", "ok"):
        raise RuntimeError(f"agy error: {payload}")
    last_usage = result_usage(payload)
    note_call(last_usage)
    structured = payload.get("structured_output")
    if isinstance(structured, (dict, list)) and structured:
        return json.dumps(structured, ensure_ascii=False)
    for key in ("response", "result", "text", "content", "message", "output"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    raise RuntimeError(f"agy result contained no text: {payload}")


def parse_response(stdout: str) -> str:
    """Extract reply text from agy `stream-json` (or plain text) stdout."""
    raw = (stdout or "").strip()
    if not raw:
        raise RuntimeError("agy returned an empty response")

    events: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(evt, dict):
            events.append(evt)

    result_payloads = [
        evt["result"]
        for evt in events
        if evt.get("event") == "result" and isinstance(evt.get("result"), dict)
    ]
    if not result_payloads and len(events) == 1:
        result_payloads = [events[0]]

    if result_payloads:
        return _extract_result_text(result_payloads[-1])
    return raw


class AgySession:
    """Persistent `agy` stream-json session keeping one conversation across intra-turn steps."""

    def __init__(
        self,
        *,
        model: str | None = None,
        thinking: str | None = None,
        timeout: float = 60.0,
        steps_budget: int = 3,
        session_timeout_s: float | None = None,
        system_prompt: str | None = None,
        workdir: str | Path | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if session_timeout_s is not None and session_timeout_s <= 0:
            raise ValueError("session_timeout_s must be positive")
        self.model = model
        self.thinking = thinking
        self.timeout = float(timeout)
        self.steps_budget = max(1, int(steps_budget))
        self.session_timeout_s = float(session_timeout_s) if session_timeout_s is not None else None
        self.system_prompt = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        self._external_workdir = str(workdir) if workdir is not None else None
        self._owns_workdir = False
        self._used_game_agent: bool | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr_chunks: list[str] = []
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._turns_completed: int = 0
        self._workdir: str | None = None
        self._executable: str | None = None
        self._conversation_ids: list[str] = []
        self._conv_lock = threading.Lock()
        self._closed: bool = False
        self.last_usage: dict[str, int] | None = None
        self.usage_log: list[dict[str, int]] = []
        self.app_build: str | None = None  # agy reports no exact model, only its own version

    @property
    def supports_custom_system_prompt(self) -> bool:
        if self._used_game_agent is not None:
            return self._used_game_agent
        if not config_flag("AGY_GAME_AGENT"):
            return False
        try:
            return _supports(cli_help(find_agy()), "--agent")
        except OSError:
            return False

    @property
    def is_alive(self) -> bool:
        return not self._closed and (self._proc is None or self._proc.poll() is None)

    def prestart(self) -> None:
        """Spawn the stream-json subprocess early so it idles silently on stdin with zero LLM call."""
        self._start()

    def _reset_proc(self) -> None:
        self.close(kill=True)
        self._closed = False
        self._lines = queue.Queue()
        self._stderr_chunks = []
        self._reader_thread = None
        self._stderr_thread = None

    def _start(self) -> None:
        if self._closed:
            raise RuntimeError("agy session is closed")
        if self._proc is not None:
            return
        self._lines = queue.Queue()
        self._stderr_chunks = []
        executable = find_agy()
        self._executable = executable
        stream_timeout = (
            self.session_timeout_s
            if self.session_timeout_s is not None
            else self.timeout * self.steps_budget
        )
        cmd = build_command(
            executable,
            model=self.model,
            thinking=self.thinking,
            timeout=stream_timeout,
            game_agent=config_flag("AGY_GAME_AGENT"),
            json_schema=config_flag("AGY_JSON_SCHEMA"),
        )
        if self._external_workdir:
            Path(self._external_workdir).mkdir(parents=True, exist_ok=True)
            self._workdir = self._external_workdir
            self._owns_workdir = False
        else:
            self._workdir = tempfile.mkdtemp(prefix="tw_agy_")
            self._owns_workdir = True
        _prepare_workdir(cmd, self._workdir, system_prompt=self.system_prompt)
        self._used_game_agent = "--agent" in cmd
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
            **_no_window_kwargs(),
        )

        proc_ref = self._proc
        lines_ref = self._lines
        stderr_ref = self._stderr_chunks
        conv_lock = self._conv_lock
        conv_ids_ref = self._conversation_ids

        def _read_stdout() -> None:
            assert proc_ref.stdout is not None
            try:
                for line in proc_ref.stdout:
                    if "conversation_id" in line:
                        for cid in extract_conversation_ids(line):
                            with conv_lock:
                                if cid not in conv_ids_ref:
                                    conv_ids_ref.append(cid)
                    lines_ref.put(line)
            finally:
                lines_ref.put(None)
                if hasattr(proc_ref.stdout, "close"):
                    proc_ref.stdout.close()

        def _read_version() -> None:
            self.app_build = cli_version(executable) or None

        def _read_stderr() -> None:
            assert proc_ref.stderr is not None
            try:
                for line in proc_ref.stderr:
                    stderr_ref.append(line)
            finally:
                if hasattr(proc_ref.stderr, "close"):
                    proc_ref.stderr.close()

        self._reader_thread = threading.Thread(target=_read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()
        if self.app_build is None:  # own thread: neither the turn nor the stderr reader waits for it
            threading.Thread(target=_read_version, daemon=True).start()

    def _ask_once(self, prompt: str) -> str:
        self._start()
        assert self._proc is not None and self._proc.stdin is not None
        if self._proc.poll() is not None:
            detail = "".join(self._stderr_chunks).strip()[-300:]
            raise RuntimeError(f"agy session exited unexpectedly (exit {self._proc.returncode}): {detail}")

        stdin_line = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        try:
            self._proc.stdin.write(stdin_line)
            self._proc.stdin.flush()
        except OSError as exc:
            try:
                self._proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
            out_errs: list[str] = []
            while not self._lines.empty():
                item = self._lines.get_nowait()
                if isinstance(item, str) and item.strip():
                    out_errs.append(item.strip())
            detail = "".join(self._stderr_chunks).strip()[-300:] or (" ".join(out_errs))[-300:]
            raise RuntimeError(f"agy session stdin write failed ({exc}): {detail}") from exc

        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close(kill=True)
                raise TimeoutError(f"agy session timed out after {self.timeout:.1f}s waiting for response")
            try:
                line = self._lines.get(timeout=min(0.25, remaining))
            except queue.Empty:
                proc = self._proc
                if proc is None or (proc.poll() is not None and self._lines.empty()):
                    detail = "".join(self._stderr_chunks).strip()[-300:]
                    rc = proc.returncode if proc is not None else None
                    raise RuntimeError(f"agy session ended without result (exit {rc}): {detail}")
                continue
            if line is None:
                detail = "".join(self._stderr_chunks).strip()[-300:]
                proc = self._proc
                rc = proc.poll() if proc is not None else None
                raise RuntimeError(f"agy stream closed before result (exit {rc}): {detail}")
            s = line.strip()
            if not s:
                continue
            try:
                evt = json.loads(s)
            except json.JSONDecodeError:
                continue
            if isinstance(evt, dict) and evt.get("event") == "result" and isinstance(evt.get("result"), dict):
                text = _extract_result_text(evt["result"])
                self.last_usage = result_usage(evt["result"])
                if self.last_usage:
                    self.usage_log.append(self.last_usage)
                return text

    def ask(self, prompt: str) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must not be empty")
        try:
            reply = self._ask_once(prompt)
            self._turns_completed += 1
            return reply
        except RuntimeError as exc:
            # A pre-warmed or freshly spawned agy process can occasionally exit before accepting
            # its first message (e.g. transient empty conversation id / broken pipe). Retry once
            # cleanly on a fresh process when no conversation context has been built yet.
            if not self._closed and self._turns_completed == 0 and any(
                tok in str(exc).lower()
                for tok in (
                    "exited unexpectedly",
                    "stdin write failed",
                    "stream closed before result",
                    "ended without result",
                    "empty conversation id",
                )
            ):
                self._reset_proc()
                reply = self._ask_once(prompt)
                self._turns_completed += 1
                return reply
            raise

    def close(self, *, kill: bool = False) -> None:
        self._closed = True
        proc, reader, workdir, owns_workdir, executable = (
            self._proc, self._reader_thread, self._workdir, self._owns_workdir, self._executable,
        )
        self._proc, self._reader_thread, self._workdir, self._owns_workdir = None, None, None, False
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
        if reader is not None and reader.is_alive() and reader is not threading.current_thread():
            reader.join(timeout=0.5)
        with self._conv_lock:
            conv_ids = list(self._conversation_ids)
            self._conversation_ids.clear()
        if conv_ids and executable:
            _schedule_conversation_cleanup(executable, conv_ids)
        if workdir and owns_workdir:
            # The folder may still be in use for a moment after a kill; never fail on it.
            shutil.rmtree(workdir, ignore_errors=True)

    def __enter__(self) -> AgySession:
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
    """Send a prompt to the local agy CLI and return the response text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must not be empty")

    executable = find_agy()
    cmd = build_command(
        executable,
        model=model,
        thinking=thinking,
        timeout=timeout,
        game_agent=config_flag("AGY_GAME_AGENT"),
        json_schema=config_flag("AGY_JSON_SCHEMA"),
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

    stdin_line = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
    hard_timeout = float(timeout) + _KILL_GRACE_S
    captured_stdout = ""
    try:
        if workdir is not None:
            wd_path = Path(workdir)
            wd_path.mkdir(parents=True, exist_ok=True)
            _prepare_workdir(cmd, wd_path, system_prompt=system_prompt)
            res = run_with_tree_timeout(
                cmd,
                input=stdin_line,
                timeout=hard_timeout,
                cwd=str(wd_path),
                orig_run=_ORIG_SUBPROCESS_RUN,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="tw_agy_", ignore_cleanup_errors=True) as tmp_workdir:
                _prepare_workdir(cmd, tmp_workdir, system_prompt=system_prompt)
                res = run_with_tree_timeout(
                    cmd,
                    input=stdin_line,
                    timeout=hard_timeout,
                    cwd=tmp_workdir,
                    orig_run=_ORIG_SUBPROCESS_RUN,
                )
        captured_stdout = res.stdout or ""
    except subprocess.TimeoutExpired as exc:
        out_val = exc.stdout if exc.stdout is not None else exc.output
        if isinstance(out_val, bytes):
            captured_stdout = out_val.decode("utf-8", errors="replace")
        elif isinstance(out_val, str):
            captured_stdout = out_val
        raise
    finally:
        if captured_stdout:
            _schedule_conversation_cleanup(executable, extract_conversation_ids(captured_stdout))

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()[-300:]
        raise RuntimeError(f"agy failed (exit {res.returncode}): {detail}")

    return parse_response(res.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a prompt through the local Antigravity (`agy`) CLI.")
    parser.add_argument("--prompt", required=True, help="Prompt text, or '-' to read from stdin.")
    parser.add_argument("--model", default=None, help="Model name (optional; see `agy models`).")
    parser.add_argument("--thinking", "--effort", dest="thinking", default=None, help="Thinking effort passed to `--effort`.")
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
