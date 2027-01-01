"""Simple official Codex CLI wrapper.

The game AI needs no coding tools, project files, MCP servers, plugins or the
coding system prompt. Every codex process therefore runs in an empty temp folder,
with a short game instruction instead of the Codex coding prompt and with tools,
plugins, MCP servers, hooks and the user's `notify` program switched off through
per-run `-c` overrides (nothing is written to ~/.codex/config.toml).

Feature switches are only passed when `codex features list` names them. The config
keys were checked with `codex debug prompt-input` on codex-cli 0.171.0-alpha.13.2.

The gpt-6 models also get JavaScript code-mode tools, multi-agent tools and apply_patch
from the model catalog itself, which no config key removes. Each run therefore points
`model_catalog_json` at a copy of the installed catalog (`codex debug models`) with only
those tool fields removed, written into the run's temp folder. Models, reasoning levels
and everything else in the catalog stay as they are.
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
from pathlib import Path

_ORIG_SUBPROCESS_RUN = subprocess.run
_ORIG_SUBPROCESS_POPEN = subprocess.Popen
_PROBE_POPEN = subprocess.Popen

GAME_INSTRUCTIONS = (
    "You are a strategy AI for a faction in the game Total War: ATTILA. "
    "Follow the user's instructions exactly. When asked for JSON, reply with only that JSON."
)

# Per-run config overrides that drop coding context the game AI never uses.
_BASE_OVERRIDES = (
    'web_search="disabled"',
    "notify=[]",  # do not launch the user's turn-ended notify program for game turns
    "include_permissions_instructions=false",
    "include_environment_context=false",
    "skills.include_instructions=false",
)

# Tool / integration features switched off when the installed CLI lists them.
_DISABLED_FEATURES = (
    "apps",
    "browser_use",
    "code_mode_host",
    "computer_use",
    "goals",
    "hooks",
    "image_generation",
    "in_app_browser",
    "memories",
    "multi_agent",
    "plugins",
    "recommended_plugins",
    "shell_snapshot",
    "shell_tool",
    "skill_search",
    "sleep_tool",
    "tool_suggest",
    "unified_exec",
    "view_image",
)

_CONFIG_NAME = re.compile(r"^[A-Za-z0-9_-]+$")

# Model-catalog fields that add tools a game turn never uses (code mode, sub-agents, apply_patch).
_CATALOG_TOOL_KEYS = ("tool_mode", "multi_agent_version", "apply_patch_tool_type")
CATALOG_FILE_NAME = "model_catalog.json"
# Safe cap for Windows CreateProcessW when using `codex exec` fallback (`app-server` uses JSON-RPC stdin with no cap).
MAX_WIN_EXEC_CMDLINE_CHARS = 28_000
MAX_WIN_EXEC_INSTRUCTIONS_CHARS = 20_000

# Token usage of the most recent codex app-server turn in this process.
last_usage: dict[str, int] | None = None


def _normalize_token_usage(raw: object) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    bucket = raw.get("last") if isinstance(raw.get("last"), dict) else raw
    if not isinstance(bucket, dict):
        return None
    out: dict[str, int] = {}
    for src, dst in (
        ("inputTokens", "input_tokens"),
        ("cachedInputTokens", "cache_read_tokens"),
        ("reasoningOutputTokens", "thinking_tokens"),
        ("outputTokens", "output_tokens"),
        ("totalTokens", "total_tokens"),
    ):
        val = bucket.get(src)
        if isinstance(val, (int, float)):
            out[dst] = int(val)
    return out or None


def _is_windows_batch(executable: str | None) -> bool:
    if os.name != "nt" or not executable:
        return False
    return Path(executable).suffix.lower() in (".cmd", ".bat")


def _fits_exec_instructions_arg(text: str, *, executable: str | None = None) -> bool:
    if os.name != "nt":
        return True
    if _is_windows_batch(executable):
        return False  # cmd.exe has an 8,191-char limit and breaks on newlines / metacharacters
    if len(text) > MAX_WIN_EXEC_INSTRUCTIONS_CHARS:
        return False
    encoded = f"instructions={json.dumps(text)}"
    return len(subprocess.list2cmdline(["-c", encoded])) <= MAX_WIN_EXEC_CMDLINE_CHARS - 3072


from ai_agent.proc_utils import kill_process_tree, note_call, positive_cache, run_with_tree_timeout


def _no_window_kwargs() -> dict[str, object]:
    """Prevent Windows console windows from flashing and stealing fullscreen focus."""
    if os.name != "nt":
        return {}
    kwargs: dict[str, object] = {}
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


def _read_cli_output(cmd: list[str], timeout: float = 20.0, *, include_stderr: bool = True) -> str | None:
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
    if not include_stderr:
        return (out or "") if proc.returncode == 0 else None
    return f"{out or ''}\n{err or ''}"


_STORE_PACKAGES_KEY = (
    r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
)
_store_powershell_hit: Path | None = None


def _store_codex_from_registry() -> list[Path]:
    """codex.exe inside the Microsoft Store Codex app, newest version first (its folder is never on PATH)."""
    if os.name != "nt":
        return []
    import winreg

    found: list[tuple[list[int], Path]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _STORE_PACKAGES_KEY) as packages:
            for index in range(winreg.QueryInfoKey(packages)[0]):
                name = winreg.EnumKey(packages, index)
                if not name.startswith("OpenAI.Codex_"):
                    continue
                try:
                    with winreg.OpenKey(packages, name) as package:
                        root = str(winreg.QueryValueEx(package, "PackageRootFolder")[0])
                except OSError:
                    continue
                version = [int(part) for part in re.findall(r"\d+", name.split("_")[1])]
                found.append((version, Path(root) / "app" / "resources" / "codex.exe"))
    except OSError:
        return []
    return [path for _, path in sorted(found, reverse=True)]


def _store_codex_from_powershell() -> Path | None:
    """Ask Windows itself for the Store app folder. Slow, so it is the last resort and a hit is remembered."""
    global _store_powershell_hit
    if os.name != "nt":
        return None
    if _store_powershell_hit is not None and _store_powershell_hit.is_file():
        return _store_powershell_hit
    _store_powershell_hit = None
    try:
        result = _ORIG_SUBPROCESS_RUN(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in (result.stdout or "").splitlines():
        path = Path(line.strip()) / "app" / "resources" / "codex.exe"
        if line.strip() and path.is_file():
            _store_powershell_hit = path
            return path
    return None


def find_codex() -> str:
    """Find the official codex CLI on PATH or common Windows locations."""
    found = shutil.which("codex")
    if found:
        return found

    home = Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME") or (home / ".codex"))
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData/Local")))
    # The standalone installer, the Microsoft Store app, then the desktop app's copies (newest first).
    candidates = [
        local / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe",
        codex_home / "packages" / "standalone" / "current" / "bin" / "codex.exe",
        *_store_codex_from_registry(),
    ]
    desktop = local / "OpenAI" / "Codex" / "bin"
    candidates += sorted(
        [desktop / "codex.exe", *desktop.glob("*/codex.exe")],
        key=lambda path: path.stat().st_mtime if path.is_file() else 0.0,
        reverse=True,
    )
    candidates += sorted(
        (home / ".vscode" / "extensions").glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe"),
        reverse=True,
    )
    candidates += [
        home / ".codex" / ".sandbox-bin" / "codex.exe",
        Path(os.environ.get("APPDATA", str(home / "AppData/Roaming"))) / "npm" / "codex.cmd",
        local / "Microsoft" / "WinGet" / "Links" / "codex.exe",
        home / ".local" / "bin" / "codex",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)

    store = _store_codex_from_powershell()
    if store is not None:
        return str(store)

    raise FileNotFoundError("codex CLI not found on PATH or standard install locations.")


@positive_cache(maxsize=8)
def cli_features(executable: str) -> frozenset[str]:
    """Feature names `codex features list` reports (cached on success; empty when it cannot be read)."""
    text = _read_cli_output([executable, "features", "list"])
    names: set[str] = set()
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and _CONFIG_NAME.match(parts[0]) and "removed" not in parts[1:-1]:
            names.add(parts[0])
    return frozenset(names)


def user_mcp_servers() -> tuple[str, ...]:
    """Enabled MCP server names from the user's Codex config.toml (plugin servers go with `plugins`)."""
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    try:
        import tomllib

        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    except (ImportError, OSError, ValueError):
        return ()
    servers = data.get("mcp_servers")
    if not isinstance(servers, dict):
        return ()
    return tuple(
        name
        for name, cfg in servers.items()
        if _CONFIG_NAME.match(name) and not (isinstance(cfg, dict) and cfg.get("enabled") is False)
    )


def isolation_overrides(
    executable: str,
    *,
    features: frozenset[str] | None = None,
    mcp_servers: tuple[str, ...] | None = None,
) -> list[str]:
    """`-c key=value` overrides that strip tools and coding context from a game-AI run."""
    known = cli_features(executable) if features is None else features
    servers = user_mcp_servers() if mcp_servers is None else mcp_servers
    out = list(_BASE_OVERRIDES)
    out += [f"features.{name}=false" for name in _DISABLED_FEATURES if name in known]
    # Only servers that really exist: an override for an unknown name is a codex config error.
    out += [f"mcp_servers.{name}.enabled=false" for name in servers]
    return out


def lean_catalog_text(raw: str) -> str | None:
    """Return the catalog JSON with the tool fields removed, or None if it is not a model catalog."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list) or not models:
        return None
    if not all(isinstance(m, dict) and isinstance(m.get("slug"), str) for m in models):
        return None
    for model in models:
        for key in _CATALOG_TOOL_KEYS:
            model.pop(key, None)
        if "experimental_supported_tools" in model:
            model["experimental_supported_tools"] = []
    return json.dumps(data, ensure_ascii=False)


@positive_cache(maxsize=8)
def lean_model_catalog(executable: str) -> str | None:
    """The installed model catalog (`codex debug models`) without tool fields; cached on success, None on failure."""
    raw = _read_cli_output([executable, "debug", "models"], include_stderr=False)
    return lean_catalog_text(raw) if raw else None


def catalog_overrides(executable: str, folder: str | Path) -> list[str]:
    """Write the lean catalog into `folder` atomically if changed and return the `-c` override (or [])."""
    text = lean_model_catalog(executable)
    if not text:
        return []
    path = Path(folder) / CATALOG_FILE_NAME
    try:
        if not (path.is_file() and path.read_text(encoding="utf-8") == text):
            path.parent.mkdir(parents=True, exist_ok=True)
            for attempt in range(4):
                fd, tmp_name = tempfile.mkstemp(prefix=f".{CATALOG_FILE_NAME}.", dir=str(path.parent))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(text)
                    os.replace(tmp_name, path)
                    break
                except PermissionError:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                    try:
                        if path.is_file() and path.read_text(encoding="utf-8") == text:
                            break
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
    except OSError:
        return []
    return [f"model_catalog_json={json.dumps(str(path))}"]


def _config_args(overrides: list[str] | None) -> list[str]:
    args: list[str] = []
    for item in overrides or ():
        args.extend(["-c", item])
    return args


def build_command(
    executable: str,
    last_message_path: Path,
    *,
    model: str | None = None,
    reasoning_effort: str | None = None,
    ephemeral: bool = True,
    json_output: bool = False,
    resume_thread_id: str | None = None,
    overrides: list[str] | None = None,
    system_prompt: str | None = None,
) -> list[str]:
    """Build `codex exec` or `codex exec resume` command args.

    `overrides` are extra `-c key=value` items (see `isolation_overrides`); when given,
    the game instruction replaces the coding prompt and new runs use the read-only sandbox.
    """
    cmd = [executable, "exec"]
    if resume_thread_id:
        cmd.append("resume")
    if ephemeral and not resume_thread_id:
        cmd.append("--ephemeral")
    cmd.extend(["--skip-git-repo-check"])
    if overrides is not None:
        if not resume_thread_id:  # `exec resume` has no --sandbox flag
            cmd.extend(["--sandbox", "read-only"])
        custom = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        eff_inst = custom if (custom and _fits_exec_instructions_arg(custom, executable=executable)) else GAME_INSTRUCTIONS
        cmd.extend(_config_args([f"instructions={json.dumps(eff_inst)}", *overrides]))
    if json_output:
        cmd.append("--json")
    cmd.extend(["--output-last-message", str(last_message_path)])
    if model and model.strip():
        cmd.extend(["--model", model.strip()])
    if reasoning_effort and reasoning_effort.strip():
        cmd.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort.strip())}"])
    if resume_thread_id:
        cmd.append(resume_thread_id)
    cmd.append("-")
    return cmd


def _extract_thread_id(stdout: str) -> str | None:
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(evt, dict) and isinstance(evt.get("thread_id"), str) and evt["thread_id"]:
            return evt["thread_id"]
    return None


class CodexAppServerSession:
    """Persistent `codex app-server --listen stdio://` session reusing one warm thread."""

    def __init__(
        self,
        *,
        model: str | None = None,
        reasoning_effort: str | None = None,
        timeout: float = 60.0,
        system_prompt: str | None = None,
        workdir: str | Path | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.timeout = float(timeout)
        self.system_prompt = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        self._external_workdir = str(workdir) if workdir is not None else None
        self._owns_workdir = False
        self._proc: subprocess.Popen[str] | None = None
        self._events: queue.Queue[dict[str, object] | None] = queue.Queue()
        self._stderr_chunks: list[str] = []
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._req_id = 0
        self._thread_id: str | None = None
        self._workdir: str | None = None
        self._closed: bool = False
        self.last_usage: dict[str, int] | None = None
        self.app_build: str | None = None  # "<exact model> <CLI version>"
        self.usage_log: list[dict[str, int]] = []

    @property
    def thread_id(self) -> str | None:
        return self._thread_id

    @property
    def is_alive(self) -> bool:
        return not self._closed and (self._proc is None or self._proc.poll() is None)

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _send_rpc(self, payload: dict[str, object]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        self._proc.stdin.write(line)
        self._proc.stdin.flush()

    def _wait_rpc_result(self, req_id: int, timeout_s: float) -> dict[str, object]:
        deadline = time.monotonic() + timeout_s
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"codex app-server RPC id={req_id} timed out")
            try:
                msg = self._events.get(timeout=min(0.1, rem))
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None and self._events.empty():
                    detail = "".join(self._stderr_chunks).strip()[-300:]
                    raise RuntimeError(f"codex app-server exited unexpectedly ({self._proc.returncode}): {detail}")
                continue
            if msg is None:
                detail = "".join(self._stderr_chunks).strip()[-300:]
                raise RuntimeError(f"codex app-server closed stdout unexpectedly: {detail}")
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"codex app-server error: {msg['error']}")
                res = msg.get("result")
                return res if isinstance(res, dict) else {}

    def prestart(self) -> None:
        """Spawn app-server, complete initialize/initialized handshake, and start an ephemeral thread."""
        if self._thread_id is not None and self._proc is not None and self._proc.poll() is None:
            return
        self._ensure_process()
        self._start_thread()

    def list_models(self) -> list[dict[str, object]]:
        """Return the raw `model/list` entries the signed-in Codex account can use (no model call)."""
        self._ensure_process()
        entries: list[dict[str, object]] = []
        cursor: object = None
        for _page in range(20):
            req_id = self._next_id()
            params: dict[str, object] = {}
            if cursor:
                params["cursor"] = cursor
            self._send_rpc({"jsonrpc": "2.0", "id": req_id, "method": "model/list", "params": params})
            res = self._wait_rpc_result(req_id, min(20.0, self.timeout))
            page = next((res[k] for k in ("data", "models", "items") if isinstance(res.get(k), list)), [])
            entries.extend(item for item in page if isinstance(item, dict))
            cursor = res.get("nextCursor") or res.get("next_cursor")
            if not cursor:
                break
        return entries

    def _ensure_process(self) -> None:
        if self._closed:
            raise RuntimeError("codex app-server session is closed")
        if self._proc is not None and self._proc.poll() is not None:
            self.close(kill=True)
            self._closed = False
        if self._proc is None:
            executable = find_codex()
            if self._external_workdir:
                Path(self._external_workdir).mkdir(parents=True, exist_ok=True)
                self._workdir = self._external_workdir
                self._owns_workdir = False
            else:
                self._workdir = tempfile.mkdtemp(prefix="tw_codex_")
                self._owns_workdir = True
            overrides = isolation_overrides(executable) + catalog_overrides(executable, self._workdir)
            cmd = [executable, "app-server", "--listen", "stdio://", *_config_args(overrides)]
            self._events = queue.Queue()
            self._stderr_chunks = []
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
            events_ref = self._events
            stderr_ref = self._stderr_chunks

            def _read_stdout() -> None:
                assert proc_ref.stdout is not None
                try:
                    for raw in proc_ref.stdout:
                        s = raw.strip()
                        if not s:
                            continue
                        try:
                            evt = json.loads(s)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(evt, dict):
                            events_ref.put(evt)
                except OSError:
                    pass
                finally:
                    events_ref.put(None)

            def _read_stderr() -> None:
                assert proc_ref.stderr is not None
                try:
                    for raw in proc_ref.stderr:
                        stderr_ref.append(raw)
                except OSError:
                    pass

            self._reader_thread = threading.Thread(target=_read_stdout, daemon=True)
            self._stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
            self._reader_thread.start()
            self._stderr_thread.start()

            init_id = self._next_id()
            self._send_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": init_id,
                    "method": "initialize",
                    "params": {"clientInfo": {"name": "total_war_attila_llm_ai", "version": "1.0"}},
                }
            )
            self._wait_rpc_result(init_id, min(15.0, self.timeout))
            self._send_rpc({"jsonrpc": "2.0", "method": "initialized", "params": {}})

    def _start_thread(self) -> None:
        if self._thread_id is None:
            t_id = self._next_id()
            params: dict[str, object] = {
                "ephemeral": True,
                "approvalPolicy": "never",
                "sandbox": "read-only",
                "baseInstructions": self.system_prompt or GAME_INSTRUCTIONS,
            }
            if self._workdir:
                params["cwd"] = self._workdir
            if self.model and self.model.strip():
                params["model"] = self.model.strip()
            self._send_rpc({"jsonrpc": "2.0", "id": t_id, "method": "thread/start", "params": params})
            res = self._wait_rpc_result(t_id, min(15.0, self.timeout))
            thread_obj = res.get("thread")
            tid = thread_obj.get("id") if isinstance(thread_obj, dict) else res.get("threadId")
            if not isinstance(tid, str) or not tid:
                raise RuntimeError(f"codex app-server thread/start did not return thread id: {res}")
            self._thread_id = tid
            version = thread_obj.get("cliVersion") if isinstance(thread_obj, dict) else None
            self.app_build = f"{res.get('model') or ''} {version or ''}".strip() or None

    def ask(self, prompt: str) -> str:
        if self._closed:
            raise RuntimeError("codex session is closed")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must not be empty")
        self.last_usage = None
        self.prestart()
        assert self._thread_id is not None
        req_id = self._next_id()
        params: dict[str, object] = {
            "threadId": self._thread_id,
            "input": [{"type": "text", "text": prompt}],
        }
        if self.reasoning_effort and self.reasoning_effort.strip():
            params["effort"] = self.reasoning_effort.strip()
        self._send_rpc({"jsonrpc": "2.0", "id": req_id, "method": "turn/start", "params": params})

        deadline = time.monotonic() + self.timeout
        turn_id: str | None = None
        agent_texts: list[str] = []
        delta_chunks: list[str] = []
        last_event, last_event_at, last_error = "none", time.monotonic(), ""
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                self.close(kill=True)
                silent = time.monotonic() - last_event_at
                raise TimeoutError(f"codex app-server timed out after {self.timeout:.1f}s "
                                   f"(last event: {last_event}, {silent:.0f}s earlier{last_error})")
            try:
                msg = self._events.get(timeout=min(0.1, rem))
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None and self._events.empty():
                    detail = "".join(self._stderr_chunks).strip()[-300:]
                    raise RuntimeError(f"codex app-server exited mid-turn ({self._proc.returncode}): {detail}")
                continue
            if msg is None:
                detail = "".join(self._stderr_chunks).strip()[-300:]
                raise RuntimeError(f"codex app-server ended stream unexpectedly: {detail}")
            last_event, last_event_at = str(msg.get("method") or "reply"), time.monotonic()
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"codex turn/start error: {msg['error']}")
                res = msg.get("result")
                if isinstance(res, dict) and isinstance(res.get("turn"), dict):
                    turn_id = str(res["turn"].get("id") or "") or None
                continue
            method = msg.get("method")
            m_params = msg.get("params")
            if not isinstance(m_params, dict):
                continue
            if method == "error":
                last_error = f"; error: {str(m_params.get('error'))[:300]}"
            elif method == "item/agentMessage/delta":
                d = m_params.get("delta")
                if isinstance(d, str):
                    delta_chunks.append(d)
            elif method == "item/completed":
                item = m_params.get("item")
                if isinstance(item, dict) and item.get("type") == "agentMessage":
                    t = item.get("text")
                    if isinstance(t, str) and t.strip():
                        agent_texts.append(t.strip())
            elif method == "thread/tokenUsage/updated":
                norm = _normalize_token_usage(m_params.get("tokenUsage"))
                if norm:
                    self.last_usage = norm
            elif method == "turn/completed":
                global last_usage
                turn_obj = m_params.get("turn")
                if isinstance(turn_obj, dict):
                    if turn_id and turn_obj.get("id") and str(turn_obj.get("id")) != turn_id:
                        continue
                    status = turn_obj.get("status")
                    if status == "failed":
                        raise RuntimeError(f"codex turn failed: {turn_obj.get('error')}")
                text = agent_texts[-1] if agent_texts else "".join(delta_chunks).strip()
                if not text:
                    raise RuntimeError("codex app-server returned an empty agentMessage")
                note_call(self.last_usage, self.app_build)
                if self.last_usage:
                    last_usage = dict(self.last_usage)
                    self.usage_log.append(dict(self.last_usage))
                return text

    def close(self, *, kill: bool = False) -> None:
        self._closed = True
        proc, workdir, owns_workdir = self._proc, self._workdir, self._owns_workdir
        self._proc, self._workdir, self._owns_workdir = None, None, False
        self._thread_id = None
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                if not kill:
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        kill = True
                if kill:
                    kill_process_tree(proc, wait_s=1.5)
            for stream in (proc.stdout, proc.stderr):
                close_fn = getattr(stream, "close", None)
                if callable(close_fn):
                    try:
                        if not getattr(stream, "closed", False):
                            close_fn()
                    except OSError:
                        pass
        if workdir and owns_workdir:
            shutil.rmtree(workdir, ignore_errors=True)

    def __enter__(self) -> CodexAppServerSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


class CodexSession:
    """Multi-step Codex session preferring persistent `codex app-server` when unmocked."""

    def __init__(
        self,
        *,
        model: str | None = None,
        reasoning_effort: str | None = None,
        timeout: float = 60.0,
        system_prompt: str | None = None,
        workdir: str | Path | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.timeout = float(timeout)
        self.system_prompt = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        self._external_workdir = str(workdir) if workdir is not None else None
        self._owns_workdir = False
        self.thread_id: str | None = None
        self._used_exec_fallback = False
        self._closed = False
        self._step = 0
        self._app: CodexAppServerSession | None = None
        # One empty folder for the whole session so `exec resume` runs where the thread began.
        self._workdir: str | None = None
        self._catalog: list[str] = []
        self.last_usage: dict[str, int] | None = None
        self.app_build: str | None = None  # "<exact model> <CLI version>"
        self._use_app_server = (
            subprocess.run is _ORIG_SUBPROCESS_RUN
            and subprocess.Popen is _ORIG_SUBPROCESS_POPEN
        )

    @property
    def supports_custom_system_prompt(self) -> bool:
        if self._use_app_server and subprocess.run is _ORIG_SUBPROCESS_RUN and subprocess.Popen is _ORIG_SUBPROCESS_POPEN:
            return True
        try:
            exe = find_codex()
        except OSError:
            exe = None
        return _fits_exec_instructions_arg(self.system_prompt or "", executable=exe)

    @property
    def is_alive(self) -> bool:
        if self._closed:
            return False
        if self._app is not None:
            return self._app.is_alive
        return True

    def prestart(self) -> None:
        if not self._use_app_server:
            return
        if self._app is None:
            self._app = CodexAppServerSession(
                model=self.model,
                reasoning_effort=self.reasoning_effort,
                timeout=self.timeout,
                system_prompt=self.system_prompt,
                workdir=self._external_workdir,
            )
        try:
            self._app.prestart()
            self.thread_id = self._app.thread_id
        except Exception:  # noqa: BLE001
            self._app.close(kill=True)
            self._app = None
            self._use_app_server = False

    def ask(self, prompt: str) -> str:
        if self._closed:
            raise RuntimeError("codex session is closed")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must not be empty")
        self.last_usage = None
        if self._use_app_server and subprocess.run is _ORIG_SUBPROCESS_RUN and subprocess.Popen is _ORIG_SUBPROCESS_POPEN:
            try:
                self.prestart()
                if self._app is not None:
                    reply = self._app.ask(prompt)
                    self._step += 1
                    self.thread_id = self._app.thread_id
                    self.last_usage = dict(self._app.last_usage) if self._app.last_usage else None
                    self.app_build = self._app.app_build
                    return reply
            except TimeoutError:
                if self._app is not None:
                    self._app.close(kill=True)
                    self._app = None
                self._use_app_server = False
                raise
            except (OSError, RuntimeError) as exc:
                if self._app is not None:
                    self._app.close(kill=True)
                    self._app = None
                self._use_app_server = False
                msg = str(exc)
                from ai_agent.usage_limits import is_usage_limit

                if (
                    self._step > 0
                    or self._closed
                    or msg.startswith(("codex turn failed:", "codex turn/start error:"))
                    or is_usage_limit(msg)
                ):
                    raise
                self.thread_id = None  # the app-server's thread is gone with it: `codex exec` starts a new one
        executable = find_codex()
        self._step += 1
        if self._workdir is None:
            if self._external_workdir:
                Path(self._external_workdir).mkdir(parents=True, exist_ok=True)
                self._workdir = self._external_workdir
                self._owns_workdir = False
            else:
                self._workdir = tempfile.mkdtemp(prefix="tw_codex_")
                self._owns_workdir = True
            self._catalog = catalog_overrides(executable, self._workdir)
        # If app-server fell back to `codex exec` on Step 1 and the custom system_prompt cannot fit CLI args
        # (e.g. Windows .cmd wrapper or >28k escaped cmdline), prepend it to stdin so instructions are never lost.
        exec_prompt = prompt
        if (
            self._step == 1
            and self.system_prompt
            and not _fits_exec_instructions_arg(self.system_prompt, executable=executable)
        ):
            exec_prompt = f"{self.system_prompt}\n\n{prompt}"
        with tempfile.TemporaryDirectory(prefix=f"codex_s{self._step}_", ignore_cleanup_errors=True) as tmp:
            out_file = Path(tmp) / "last-message.txt"
            cmd = build_command(
                executable,
                out_file,
                model=self.model,
                reasoning_effort=self.reasoning_effort,
                ephemeral=False,
                json_output=True,
                resume_thread_id=self.thread_id,
                overrides=isolation_overrides(executable) + self._catalog,
                system_prompt=self.system_prompt,
            )
            try:
                res = run_with_tree_timeout(
                    cmd,
                    input=exec_prompt,
                    timeout=self.timeout,
                    cwd=self._workdir,
                    orig_run=_ORIG_SUBPROCESS_RUN,
                )
            except subprocess.TimeoutExpired as exc:
                raw_out = exc.stdout if exc.stdout is not None else exc.output
                if isinstance(raw_out, bytes):
                    raw_out = raw_out.decode("utf-8", errors="replace")
                tid = _extract_thread_id(raw_out or "")
                if tid:
                    self.thread_id = tid
                    self._used_exec_fallback = True
                raise
            tid = _extract_thread_id(res.stdout)
            if tid:
                self.thread_id = tid
                self._used_exec_fallback = True
            if res.returncode != 0:
                detail = (res.stderr or res.stdout or "").strip()[-300:]
                raise RuntimeError(f"codex failed (exit {res.returncode}): {detail}")
            text = out_file.read_text(encoding="utf-8").strip() if out_file.is_file() else ""
            if not text:
                raise RuntimeError("codex returned an empty response")
            return text

    def close(self) -> None:
        self._closed = True
        if self._app is not None:
            self._app.close()
            self._app = None
        if self._used_exec_fallback and self.thread_id:
            _cleanup_exec_rollout(self.thread_id)
        self._used_exec_fallback = False
        self.thread_id = None
        if self._workdir and self._owns_workdir:
            shutil.rmtree(self._workdir, ignore_errors=True)
        self._workdir = None
        self._owns_workdir = False

    def __enter__(self) -> CodexSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _cleanup_exec_rollout(thread_id: str) -> None:
    """Best-effort delete of the temporary rollout JSONL left by `codex exec` fallback (`ephemeral=False`)."""
    tid = (thread_id or "").strip()
    if not tid or not re.match(r"^[A-Za-z0-9_-]{8,}$", tid):
        return
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    sessions_dir = home / "sessions"
    if not sessions_dir.is_dir():
        return
    try:
        for path in sessions_dir.rglob(f"*{tid}.jsonl"):
            path.unlink(missing_ok=True)
    except OSError:
        pass


def send_message(
    prompt: str,
    *,
    model: str | None = None,
    reasoning_effort: str | None = None,
    timeout: float = 60.0,
    dry_run: bool = False,
    system_prompt: str | None = None,
    workdir: str | Path | None = None,
) -> str | dict[str, object]:
    """Send a prompt to the local codex CLI and return the response text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must not be empty")
    if timeout <= 0:
        raise ValueError("timeout must be positive")

    executable = find_codex()
    note_call(None)  # `codex exec` reports no usage; do not leave an earlier call's numbers behind
    if dry_run:
        return {
            "executable": executable,
            "arguments": build_command(
                executable,
                Path("<temp>/last-message.txt"),
                model=model,
                reasoning_effort=reasoning_effort,
                overrides=isolation_overrides(executable),
                system_prompt=system_prompt,
            ),
            "prompt": prompt,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "timeout": timeout,
        }

    with tempfile.TemporaryDirectory(prefix="codex_", ignore_cleanup_errors=True) as tmp:
        out_file = Path(tmp) / "last-message.txt"
        if workdir is not None:
            wd_path = Path(workdir)
            wd_path.mkdir(parents=True, exist_ok=True)
            overrides = isolation_overrides(executable) + catalog_overrides(executable, wd_path)
            cmd = build_command(
                executable,
                out_file,
                model=model,
                reasoning_effort=reasoning_effort,
                overrides=overrides,
                system_prompt=system_prompt,
            )
            res = run_with_tree_timeout(
                cmd,
                input=prompt,
                timeout=timeout,
                cwd=str(wd_path),
                orig_run=_ORIG_SUBPROCESS_RUN,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="tw_codex_", ignore_cleanup_errors=True) as tmp_workdir:
                overrides = isolation_overrides(executable) + catalog_overrides(executable, tmp_workdir)
                cmd = build_command(
                    executable,
                    out_file,
                    model=model,
                    reasoning_effort=reasoning_effort,
                    overrides=overrides,
                    system_prompt=system_prompt,
                )
                res = run_with_tree_timeout(
                    cmd,
                    input=prompt,
                    timeout=timeout,
                    cwd=tmp_workdir,
                    orig_run=_ORIG_SUBPROCESS_RUN,
                )
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()[-300:]
            raise RuntimeError(f"codex failed (exit {res.returncode}): {detail}")

        text = out_file.read_text(encoding="utf-8").strip() if out_file.is_file() else ""
        if not text:
            text = (res.stdout or "").strip()
        if not text:
            raise RuntimeError("codex returned an empty response")
        return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a prompt through the local Codex CLI.")
    parser.add_argument("--prompt", required=True, help="Prompt text, or '-' to read from stdin.")
    parser.add_argument("--model", default=None, help="Model name (optional).")
    parser.add_argument("--reasoning-effort", default=None, help="Thinking effort (`model_reasoning_effort`).")
    parser.add_argument("--timeout", type=float, default=60.0, help="Timeout in seconds.")
    parser.add_argument("--dry-run", action="store_true", help="Print command details without running.")
    args = parser.parse_args(argv)

    prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
    try:
        out = send_message(
            prompt,
            model=args.model,
            reasoning_effort=args.reasoning_effort,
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
