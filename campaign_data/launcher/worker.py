"""Supervise one Attila session over stdin/stdout JSON Lines."""

from __future__ import annotations

import contextlib
import ctypes
from ctypes import wintypes
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import queue
import shutil
import struct
import sys
import tempfile
import threading
import time
from typing import Any, TextIO
from uuid import uuid4

from ai_agent.agy_agent.client import find_agy
from ai_agent.codex_agent.client import find_codex
from ai_agent.claude_agent.client import find_claude
from ai_agent.ollama_agent.client import find_ollama, list_models as ollama_models, normalize_model_name
from ai_agent.ollama_agent.client import unload_model as unload_ollama_model
from ai_agent.player2_agent.client import find_player2, stop_heartbeat as stop_player2_heartbeat
from ai_agent.faction_ai import config, diplomatic_chat, watch_turns as watcher
from state_writer import install
from . import campaign_slots, profiles

launch = watcher.lc_mod
writer = watcher.sw_write
MAX_LINE = 65_536
MAX_CHAT_TEXT = 2_000
MAX_CAMPAIGN_ARCHIVES = 3


def _confirm_writer_backup(dll: Path, backup: Path) -> bool:
    if sys.platform != "win32":
        return False
    message = (
        f"An unrecognized version of the campaign bridge was found at\n{dll}\n\n"
        "It may belong to a previous test build or another mod. "
        "Continue only if you recognize it as your old ATTILA LLM AI bridge.\n\n"
        f"Rename it to {backup.name} in the same folder and install the new bridge?\n\n"
        "Choose No to leave everything unchanged."
    )
    # Native prompt works for both frontends. MB_YESNO, warning, default No, foreground.
    return ctypes.windll.user32.MessageBoxW(None, message, "ATTILA LLM AI - Bridge backup", 0x10000 | 0x134) == 6


def _approve_writer_backup(root: Path, digest: str) -> Path:
    dll = root / "state_writer.dll"
    backup = root / f"state_writer.dll.{uuid4().hex[:12]}.bak"
    if not _confirm_writer_backup(dll, backup):
        raise RuntimeError("Bridge installation cancelled. Existing state_writer.dll kept.")
    if install.is_attila_running():
        raise RuntimeError("Exit Attila before installing the bridge.")
    if dll.is_symlink() or dll.resolve() != root.resolve() / dll.name or install.file_sha256(dll) != digest:
        raise RuntimeError("The bridge changed during confirmation. Check the game folder and retry.")
    return backup


class JsonEvents:
    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.lock = threading.Lock()
        self.sequence = 0

    def __call__(self, event: str, **fields: Any) -> None:
        with self.lock:
            self.sequence += 1
            record = {"event": event, "seq": self.sequence, "time": time.time(), **fields}
            line = json.dumps(record, ensure_ascii=False, allow_nan=False)
            if len(line.encode("utf-8")) >= MAX_LINE:
                line = json.dumps({
                    "event": "error", "seq": self.sequence, "time": record["time"],
                    "error": f"{event} exceeded the size limit.",
                })
            try:
                print(line, file=self.stream, flush=True)
            except (BrokenPipeError, OSError):
                # stdin EOF still initiates session cleanup if the window was closed.
                pass


@contextlib.contextmanager
def bridge_lock(folder: Path):
    """Make concurrent launcher workers fail before touching the shared bridge."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".bridge.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another launcher worker owns the Attila bridge.") from exc
        yield


class GameProcess:
    """Keep a handle to the verified Windows process for this session."""

    def __init__(self, root: Path, pid: int | None = None) -> None:
        if os.name != "nt":
            raise OSError("Live Attila sessions require Windows.")
        api = launch._k32
        if pid is None:
            api.GetProcessId.argtypes = [wintypes.HANDLE]
            api.GetProcessId.restype = wintypes.DWORD
            if not launch.is_attila_running():
                raise RuntimeError("Attila.exe is not running.")
            with launch._PROCESS_CACHE_LOCK:
                cached = launch._PROCESS_HANDLE_CACHE.get("attila.exe")
                pid = int(api.GetProcessId(cached)) if cached else None
        if not pid:
            raise RuntimeError("Could not identify the running Attila process.")
        self.handle = api.OpenProcess(launch._PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not self.handle:
            raise RuntimeError("Could not open the running Attila process.")
        self.api = api
        self.pid = pid
        try:
            api.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
            ]
            api.QueryFullProcessImageNameW.restype = wintypes.BOOL
            length = wintypes.DWORD(32768)
            path = ctypes.create_unicode_buffer(length.value)
            if not api.QueryFullProcessImageNameW(self.handle, 0, path, ctypes.byref(length)):
                raise RuntimeError("Could not verify the Attila executable path.")
            if Path(path.value).resolve() != (root / "Attila.exe").resolve():
                raise RuntimeError("The running Attila instance is from a different game root.")
            times = [wintypes.FILETIME() for _ in range(4)]
            api.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            api.GetProcessTimes.restype = wintypes.BOOL
            got_times = api.GetProcessTimes(self.handle, *(ctypes.byref(value) for value in times))
            created = (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) if got_times else 0
            self.identity = f"{pid}:{created}"
        except BaseException:
            self.close()
            raise

    def running(self) -> bool:
        code = wintypes.DWORD()
        return bool(
            self.handle and self.api.GetExitCodeProcess(self.handle, ctypes.byref(code))
            and code.value == launch._STILL_ACTIVE
        )

    def close(self) -> None:
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def preflight(profile: profiles.Profile, *, starting: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    env = launch.inspect_launch_environment(
        profile.game_root, profile.save_dir, save_name=None,
        allow_empty_mods=profile.allow_vanilla, require_save=False,
    )
    if starting and profile.save_name:
        candidate = profile.save_dir / profile.save_name
        if candidate.is_file():
            env["target_save"] = {"name": profile.save_name, "path": str(candidate)}
    setup = install.inspect_environment(profile.game_root)
    checks = []

    def add(label: str, ok: bool, detail: str) -> None:
        checks.append({"label": label, "ok": ok, "detail": detail})

    add("Attila and Steam App ID", env["exe_exists"] and env["steam_appid_ok"], env["exe_path"])
    if starting or env["used_mods"]["valid"]:
        add("Active mod list", env["used_mods"]["valid"], str(env["used_mods"]["path"]))
    if starting and profile.preset == "mk1212":
        packs = {name.lower() for name in env["used_mods"].get("mods", [])}
        add("MK 1212 scripts pack", "1-1212scripts.pack" in packs, "1-1212scripts.pack")
    add("Compatible game engine", setup["engine_sha256_ok"], str(setup["engine_dll"]))
    add("TWASE and auto-load", setup["twase_present"] and setup["twase_auto_load_mods"] is True,
        str(profile.game_root / "TWASE"))
    required_campaigns = [profile.campaign_folder]
    for mod_camp in install.discover_active_mod_campaigns(profile.game_root):
        if mod_camp.casefold() not in {c.casefold() for c in required_campaigns}:
            required_campaigns.append(mod_camp)
    bridge = install.inspect_campaign_bridge(profile.game_root, required_campaigns)
    add("Reader and writer campaign scripts", bridge["ok"], bridge["detail"])
    dll = profile.game_root / "state_writer.dll"
    dll_detail = str(dll)
    try:
        pe = install.parse_pe_exports(dll)
        dll_ok = pe["is_x86"] and "luaopen_state_writer" in pe["exports"]
        if dll_ok and install.DLL_SOURCE.is_file() and dll.is_file():
            if install.file_sha256(dll) != install.file_sha256(install.DLL_SOURCE):
                dll_ok = False
                dll_detail = f"{dll} (outdated — click Fix / Install Bridge)"
    except (OSError, ValueError, RuntimeError, struct.error):
        dll_ok = False
    add("Writer DLL", dll_ok, dll_detail)
    if starting:
        target_save = env.get("target_save")
        save_path = Path(target_save["path"]) if isinstance(target_save, dict) and target_save.get("path") else None
        save_ok = bool(profile.save_name is not None and save_path is not None and save_path.is_file())
        detail = str(save_path) if save_path is not None else f"Missing save: {profile.save_name or '(none selected)'}"
        add("Selected save", save_ok, detail)
        add("Attila save directory", profile.save_dir == launch.default_save_dir().resolve(), str(profile.save_dir))
    if starting and env.get("steam_running") is False:
        add("Steam client", False, "Start Steam before clicking 'Play (Launch Attila)'.")
    agents = [faction.ai.agent for faction in profile.factions]
    if profile.emperor_ai is not None and profile.imperial_mode == "council":
        agents.append(profile.emperor_ai.agent)
    for agent in dict.fromkeys(agents):
        if agent == "ollama":
            continue
        if agent == "player2":
            try:
                add("Player2 app", True, find_player2())
            except Exception as exc:  # noqa: BLE001 - a missing app is a failed check, never a crash
                add("Player2 app", False, str(exc))
            continue
        try:
            program = {"agy": find_agy, "claude": find_claude}.get(agent, find_codex)()
        except (OSError, RuntimeError) as exc:
            add(f"{agent} CLI", False, str(exc))
        else:
            add(f"{agent} CLI", True, str(program))
    ollama_ais = [faction.ai for faction in profile.factions if faction.ai.agent == "ollama"]
    if (profile.emperor_ai is not None and profile.emperor_ai.agent == "ollama"
            and profile.imperial_mode == "council"):
        ollama_ais.append(profile.emperor_ai)
    if ollama_ais:
        _check_ollama(add, ollama_ais)
    return env, checks


def _check_ollama(add: Any, ais: list[config.AISettings]) -> None:
    """Ollama server reachable and every chosen local model installed (no prompt is sent)."""
    try:
        server = find_ollama()
        installed = {normalize_model_name(m["model"]) for m in ollama_models()}
    except Exception as exc:  # noqa: BLE001 - a broken Ollama setup is a failed check, never a crash
        add("Ollama server", False, str(exc))
        return
    add("Ollama server", True, server)
    for model in dict.fromkeys(ai.model for ai in ais):
        if not model:
            add("Ollama model", False, "Choose an Ollama model (Ollama has no default model).")
        else:
            ok = normalize_model_name(model) in installed
            add(f"Ollama model {model}", ok, "installed" if ok else f"not installed — run `ollama pull {model}`")


def _bounded_turn(report: dict[str, Any]) -> dict[str, Any]:
    planning = [item for item in report.get("planning") or [] if isinstance(item, dict)]
    return {
        "turn": report.get("turn"),
        "faction_key": report.get("faction_key"),
        "status": report.get("status", "ok"),
        "error": str(report.get("error") or "")[:1000],
        "summary": str(report.get("thought_summary") or "")[:4000],
        "held_seconds": report.get("held_seconds"),
        "timing": report.get("timing") or [],
        "planning": [
            {key: item[key] for key in ("role", "seconds", "speculative_hit", "speculative_saved_seconds") if key in item}
            for item in planning[:30]
        ],
        "speculative_hit": bool(report.get("speculative_hit")),
        "valid_count": len(report.get("valid_orders") or []),
        "rejected_count": len(report.get("rejected_orders") or []),
        "orders": [
            {"type": str(order.get("type") or "")[:80], "reason": str(order.get("reason") or "")[:180]}
            for name in ("valid_orders", "rejected_orders") for order in (report.get(name) or [])[:16]
            if isinstance(order, dict)
        ],
    }


def bind_campaign_memory(
    folder: Path,
    state: dict[str, Any],
    process_identity: str,
    *,
    keep_archives: int = MAX_CAMPAIGN_ARCHIVES,
) -> Path | None:
    """Archive prior profile data when the launcher sees a fresh campaign."""
    binding_path = folder / "campaign_memory.json"
    try:
        previous = json.loads(binding_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    binding = {
        "campaign": state.get("campaign_name"),
        "player": state.get("player_faction"),
        "process": process_identity,
    }
    changed_campaign = any(previous.get(key) and previous[key] != binding[key] for key in ("campaign", "player"))
    turn_one = state.get("turn") == 1
    new_start = turn_one and previous.get("process") != process_identity
    if turn_one and not new_start:
        for path in (folder / "memory").glob("*.json"):
            try:
                memory = json.loads(path.read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError):
                continue
            last_turn = memory.get("last_turn") if isinstance(memory, dict) else None
            if isinstance(last_turn, int) and last_turn > 1:
                new_start = True
                break

    archived = None
    campaign_data = [folder / name for name in ("memory", "chat", "turn-audit.jsonl", "turn-timing.jsonl")
                     if (folder / name).exists()]
    if (changed_campaign or new_start) and campaign_data:
        archive_root = folder / "campaign_archive"
        archive_root.mkdir(parents=True, exist_ok=True)
        archived = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=archive_root))
        for path in campaign_data:
            path.rename(archived / path.name)
        if binding_path.is_file():
            binding_path.rename(archived / binding_path.name)
        if keep_archives > 0:
            archives = sorted(
                (p for p in archive_root.iterdir() if p.is_dir()),
                key=lambda p: (p.stat().st_mtime_ns, p.name),
                reverse=True,
            )
            for old in archives[keep_archives:]:
                if old != archived:
                    shutil.rmtree(old, ignore_errors=True)
    if archived is not None or binding != previous:
        folder.mkdir(parents=True, exist_ok=True)
        temp = binding_path.with_suffix(".tmp")
        temp.write_text(json.dumps(binding, ensure_ascii=False) + "\n", encoding="utf-8")
        temp.replace(binding_path)
    return archived


class SessionWorker:
    def __init__(self, emit: JsonEvents, *, data_dir: Path = profiles.DATA_DIR) -> None:
        self.emit = emit
        self.data_dir = data_dir
        self.actions: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=16)
        self.stop = threading.Event()
        self.pause = threading.Event()
        self.closing = threading.Event()
        self.lock = threading.RLock()
        self.slot_lock = threading.Lock()
        self.phase = "idle"
        self.profile: profiles.Profile | None = None
        self.player: str | None = None
        self.campaign: str | None = None
        self.process: GameProcess | None = None
        self.lease: contextlib.ExitStack | None = None
        self.recovery: dict[str, Any] = {}
        self.state_file: Path = profiles.STATE_FILE
        self.dead_courts: set[str] = set()
        self._live_cache: tuple[float, frozenset[str] | None] | None = None
        # Automatic rivals of this session: how to choose them, the profile they are added to,
        # the last player turn they were checked on, and the roster to switch to.
        self.rivals: dict[str, Any] | None = None
        self.rivals_raw: dict[str, Any] = {}
        self.rivals_turn: int | None = None
        self.next_profile: profiles.Profile | None = None

    def _phase(self, name: str, **fields: Any) -> None:
        with self.lock:
            self.phase = name
            self.emit("session", phase=name, **fields)

    def _queue(self, command: dict[str, Any]) -> None:
        try:
            self.actions.put_nowait(command)
        except queue.Full as exc:
            raise ValueError("The launcher is busy. Try again after the current action.") from exc

    def accept(self, command: dict[str, Any]) -> None:
        """Accept control and chat while the main thread is inside the watcher."""
        name = command.get("cmd")
        with self.lock:
            if name == "shutdown":
                self.closing.set()
                self.stop.set()
            elif name == "stop":
                if self.phase in ("checking", "starting", "watching", "pausing", "paused", "recovery"):
                    self.stop.set()
                    self._phase("stopping")
            elif name == "pause":
                if self.phase != "watching":
                    raise ValueError("Pause requires a running watcher.")
                self.pause.set()
                self._phase("pausing")
            elif name in ("send_chat", "chat_history"):
                self._chat(command, send=name == "send_chat")
            elif name == "recover":
                if self.phase == "watching":
                    self._queue(command)
                    self.pause.set()
                    self._phase("pausing")
                elif self.phase in ("paused", "recovery"):
                    self._queue(command)
                else:
                    raise ValueError("Recovery needs a session owned by this worker.")
            elif name == "resume":
                if self.phase != "paused":
                    raise ValueError("Resume requires a paused session with confirmed cleanup.")
                self._queue(command)
                self.pause.clear()
                self._phase("starting")
            elif name in ("check", "install", "uninstall", "scan", "start", "attach"):
                if self.phase != "idle":
                    raise ValueError("Stop the current session before starting another setup action.")
                self._queue(command)
                self.stop.clear()
                self.pause.clear()
                self._phase("starting" if name in ("start", "attach") else "checking")
            else:
                raise ValueError(f"Unknown worker command: {name!r}")

    def read_commands(self, stream: TextIO) -> None:
        while not self.closing.is_set():
            line = stream.readline(MAX_LINE + 1)
            if not line:
                self.accept({"cmd": "shutdown"})
                break
            try:
                if len(line.encode("utf-8")) > MAX_LINE or not line.endswith("\n"):
                    while line and not line.endswith("\n"):
                        line = stream.readline(MAX_LINE + 1)
                    raise ValueError("Worker command exceeded the line limit or was incomplete.")
                command = json.loads(line)
                if not isinstance(command, dict):
                    raise ValueError("Worker commands must be JSON objects.")
                self.accept(command)
            except (OSError, ValueError) as exc:
                self.emit("error", error=str(exc)[:1500])

    def _live_faction_keys(self) -> frozenset[str] | None:
        """Return living faction keys from the latest state_reader dump (cached by mtime), or None if unknown."""
        try:
            mtime = self.state_file.stat().st_mtime
        except OSError:
            return None
        if self._live_cache is not None and self._live_cache[0] == mtime:
            return self._live_cache[1]
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        live: frozenset[str] | None = None
        if isinstance(state, dict) and state.get("factions"):
            live = frozenset(item["key"] for item in profiles.faction_choices(state))
        self._live_cache = (mtime, live)
        return live

    def _refresh_dead_courts(self, profile: profiles.Profile) -> None:
        """Detect watched factions eliminated mid-session and tell the launcher to close their courts."""
        live = self._live_faction_keys()
        if not live:
            return
        newly_dead = sorted(
            faction.key for faction in profile.factions
            if faction.key not in live and faction.key not in self.dead_courts
        )
        if newly_dead:
            self.dead_courts.update(newly_dead)
            # Automatic rivals are replaced on the player's next turn, so the session goes on.
            all_dead = self.rivals is None and all(faction.key in self.dead_courts for faction in profile.factions)
            self.emit("courts_eliminated", factions=newly_dead, all_eliminated=all_dead)
            # The watcher waits for FactionTurnStart holds that a dead faction never triggers,
            # so with no living LLM faction left it would wait forever: stop cleanly instead.
            # Paused sessions stop too: run() cleans up a stopped paused session on its next idle tick.
            if all_dead and self.phase in ("watching", "paused") and not self.stop.is_set():
                self.stop.set()
                self._phase("stopping", reason="All LLM factions have been eliminated.")

    def _chat(self, command: dict[str, Any], *, send: bool) -> None:
        profile, player = self.profile, self.player
        if profile is None or player is None:
            raise ValueError("Start or attach to a campaign to use diplomacy chat.")
        recipient = command.get("faction_key")
        if recipient not in {faction.key for faction in profile.factions}:
            raise ValueError("Choose a watched faction.")
        folder = profile.folder(self.data_dir) / "chat"
        if send:
            if self.phase != "watching" or self.stop.is_set() or self.pause.is_set():
                raise ValueError("Resume the session to send a message.")
            message = command.get("text")
            if not isinstance(message, str) or not message.strip() or len(message) > MAX_CHAT_TEXT:
                raise ValueError(f"Enter a message up to {MAX_CHAT_TEXT} characters.")
        self._refresh_dead_courts(profile)
        if not self.slot_lock.acquire(blocking=False):
            if send:
                raise ValueError("Session is switching campaign slots; try again in a moment.")
            return
        try:
            if send:
                if recipient in self.dead_courts:
                    raise ValueError("This faction has been eliminated; its court can no longer receive messages.")
                diplomatic_chat.send(folder, player, recipient, message)
                self.emit("chat_sent", faction_key=recipient)
            messages = diplomatic_chat.thread(folder, player, recipient)[-16:]
        finally:
            self.slot_lock.release()
        self.emit("chat_history", faction_key=recipient, messages=[
            {
                "sender": msg.get("sender"), "recipient": msg.get("recipient"),
                "turn": msg.get("turn"), "text": msg["text"][:900],
            }
            for msg in messages
        ])

    def _check_cancel(self) -> None:
        if self.stop.is_set():
            raise InterruptedError("Stopped by the launcher.")
        if self.process is not None and not self.process.running():
            raise RuntimeError("The verified Attila process exited.")

    def _attach_snapshot(self, require_writer: bool) -> dict[str, Any]:
        state = {}

        def read() -> dict[str, Any]:
            state.update(launch.read_campaign_state(timeout_s=15, check_cancel=self._check_cancel))
            return state

        if require_writer:
            launch.wait_for_campaign_ready(timeout_s=120, read_state_fn=read, check_cancel=self._check_cancel)
        else:
            read()
        self.emit("factions", choices=profiles.faction_choices(state), player=state.get("player_faction"),
                  campaign=state.get("campaign_name"), turn=state.get("turn"))
        return state

    def _cleanup_session(self, **fields: Any) -> None:
        if self.profile is not None:
            self._unload_local_models(self.profile)
        if self.process is not None:
            self.process.close()
            self.process = None
        if self.lease is not None:
            self.lease.close()
            self.lease = None
        with self.lock:
            self.player = None
            self.campaign = None
            self.profile = None
            self.rivals = self.next_profile = None
            self.recovery = {}
            self._phase("idle", **fields)

    def _scan_factions(self, game_root: Any) -> None:
        if not isinstance(game_root, str) or not game_root.strip():
            raise ValueError("Enter the Attila install path before scanning.")
        root = Path(game_root).expanduser().resolve()
        with bridge_lock(self.data_dir), contextlib.closing(GameProcess(root)) as process:
            self.process = process
            try:
                self._attach_snapshot(require_writer=False)
            except TimeoutError as exc:
                check_camps: list[str] = []
                for c in (
                    *install.discover_active_mod_campaigns(root),
                    *install.discover_twase_log_campaigns(root),
                    "main_attila",
                ):
                    if c.casefold() not in {x.casefold() for x in check_camps}:
                        check_camps.append(c)
                bridge = install.inspect_campaign_bridge(root, check_camps)
                if not bridge["ok"]:
                    raise TimeoutError(
                        f"{exc} ({bridge['detail']}; close Attila and click 'Fix / Install Bridge'.)"
                    ) from exc
                raise
            finally:
                self.process = None

    def _setup_action(
        self,
        name: str,
        profile: profiles.Profile | None,
        *,
        game_root: Path | None = None,
        campaign_folder: str = "main_attila",
    ) -> None:
        target_root = profile.game_root if profile is not None else game_root
        target_campaign = profile.campaign_folder if profile is not None else (campaign_folder or "main_attila")
        if target_root is None:
            raise ValueError("Choose your Total War: ATTILA folder in Settings first.")
        with bridge_lock(self.data_dir):
            self._check_cancel()
            if name == "install":
                if install.is_attila_running():
                    raise RuntimeError("Exit Attila before installing the bridge.")
                if not (target_root / "Attila.exe").is_file():
                    raise RuntimeError("Choose the game folder containing Attila.exe.")
                required_fold = {
                    c.casefold()
                    for c in (
                        target_campaign,
                        *install.discover_active_mod_campaigns(target_root),
                    )
                    if c
                }
                discovered = install.discover_campaigns(
                    target_root,
                    None,
                    discover_logs=True,
                    discover_packs=True,
                )
                target_campaigns = list(discovered)
                if target_campaign and target_campaign.casefold() not in {
                    c.casefold() for c in target_campaigns
                }:
                    target_campaigns.append(target_campaign)
                optional_camps = {c for c in target_campaigns if c.casefold() not in required_fold}
                plan = install.plan_install(
                    target_root,
                    target_campaigns or [target_campaign],
                    discover_logs=False,
                    discover_packs=False,
                    create_missing=True,
                    with_state_reader=True,
                    optional_campaigns=optional_camps,
                    report_writer_conflict=True,
                )
                env = plan["environment"]
                if env["attila_running"]:
                    raise RuntimeError("Exit Attila before installing the bridge.")
                if not env["engine_sha256_ok"]:
                    raise RuntimeError("Unsupported empire.retail.dll SHA-256. No files installed.")
                self._check_cancel()
                twase_installed = []
                digest = plan.get("writer_conflict")
                backup = _approve_writer_backup(target_root, digest) if digest else None
                self._check_cancel()
                with install.install_transaction(target_root, plan):
                    if not env["twase_present"] or env["twase_auto_load_mods"] is not True:
                        twase_installed = install.install_twase(target_root)["installed_files"]
                        if install.inspect_environment(target_root)["twase_auto_load_mods"] is not True:
                            raise RuntimeError("TWASE with auto_load_mods=true is required for the bridge.")
                    self._check_cancel()
                    if backup:
                        dll = target_root / "state_writer.dll"
                        if backup.exists() or install.file_sha256(dll) != digest or install.is_attila_running():
                            raise RuntimeError("Game or bridge changed. Close Attila and retry installation.")
                        # Windows rename never replaces an existing backup.
                        dll.rename(backup)
                    result = install.apply_install(plan)
                self.emit(
                    "install_complete",
                    files=twase_installed + list(result["installed_files"]),
                    unchanged=result["skipped_unchanged"],
                    backup=str(backup) if backup else None,
                )
            elif name == "uninstall":
                self._check_cancel()
                result = install.uninstall(
                    target_root,
                    dry_run=False,
                    discover_logs=True,
                )
                self.emit("uninstall_complete", removed=result["removed"])
            if profile is not None:
                env, checks = preflight(profile, starting=profile.save_name is not None)
                self.emit(
                    "preflight",
                    checks=checks,
                    attila_running=bool(env.get("attila_running")),
                    active_mods=list(env.get("used_mods", {}).get("mods") or []),
                )

    def _start(
        self, name: str, profile: profiles.Profile,
        *, raw_profile: dict[str, Any] | None = None, rivals: dict[str, Any] | None = None,
    ) -> None:
        self.lease = contextlib.ExitStack()
        self.lease.enter_context(bridge_lock(self.data_dir))
        self._check_cancel()
        writer.enable_serialized_writes(True, require_ack=True, ack_timeout_s=8.0)
        self.lease.callback(writer.enable_serialized_writes, False)
        starting = name == "start"
        env, checks = preflight(profile, starting=starting)
        self.emit(
            "preflight",
            checks=checks,
            attila_running=bool(env.get("attila_running")),
            active_mods=list(env.get("used_mods", {}).get("mods") or []),
        )
        failed = [check["label"] for check in checks if not check["ok"]]
        if failed:
            raise RuntimeError("Resolve preflight checks: " + ", ".join(failed))
        self._check_cancel()
        if starting:
            if env["attila_running"]:
                raise RuntimeError("Attila is already running. Use Attach or exit Attila first.")
            if profile.backup:
                backup = profiles.backup_selected_save(
                    Path(env["target_save"]["path"]), profile.folder(self.data_dir) / "backups",
                )
                self.emit("save_backed_up", path=str(backup))
            self._check_cancel()
            launched = launch.start_game_continue(
                game_root=profile.game_root, save_dir=profile.save_dir, save_name=profile.save_name,
                wait=False, allow_empty_mods=profile.allow_vanilla, clear_stale_command=True,
            )
            self.process = GameProcess(profile.game_root, launched["pid"])
        else:
            self.process = GameProcess(profile.game_root)
        state = self._attach_snapshot(require_writer=True)
        if rivals is not None:
            profiles.confirmed_player(state)
            if self._bind_campaign_memory(profile, state) == "new":  # first: the campaign remembers its rivals
                rivals = {**rivals, "remembered": {}}  # those belong to an older playthrough
            folder = profile.folder(self.data_dir)
            rivals = {**rivals, "current": campaign_slots.load_rivals(folder)}
            profile = profiles.resolve_profile(profiles.automatic_roster(raw_profile or {}, state, rivals))
            keys = [faction.key for faction in profile.factions]
            if not set(keys) & set(rivals.get("picked") or []):  # hand-picked factions are never replaced
                self.rivals, self.rivals_raw, self.rivals_turn = rivals, raw_profile or {}, state.get("turn")
                campaign_slots.save_rivals(folder, keys)
            self.emit("rivals_chosen", factions=keys, campaign=state.get("campaign_name"), player=state.get("player_faction"))
        if profile.preset == "mk1212" and profile.player is None:
            # Option 1 leaves the detected human court under player control.
            factions = tuple(faction for faction in profile.factions if faction.key != state.get("player_faction"))
            if not factions:
                raise ValueError("No AI factions remain after excluding the human player.")
            profile = replace(profile, factions=factions)
        # Drop dead/eliminated AI factions automatically when loading a mid-campaign save,
        # while still letting validate_roster reject human-player clashes or wrong-campaign rosters.
        profile = self._prune_dead_factions(profile, state)
        player = profiles.validate_roster(profile, state)
        if rivals is None:
            self._bind_campaign_memory(profile, state)
        with self.lock:
            self.profile = profile
            self.player = player
            self.campaign = state.get("campaign_name")
        self._watch()

    def _bind_campaign_memory(self, profile: profiles.Profile, state: dict[str, Any]) -> str:
        """Pick the attached campaign's memory slot (campaign ID in the save, else region fingerprint)."""
        assert self.process is not None
        with self.slot_lock:
            result = campaign_slots.resolve_campaign(
                profile.folder(self.data_dir), state, read_id=self._read_campaign_id, write_id=self._write_campaign_id,
            )
        self.emit("campaign_slot", **result)
        return result["how"]

    def _saved_value_command(self, action: dict[str, Any]) -> dict[str, Any]:
        cmd = writer.build_command([action], turn_phase="immediate", lite_snap=True)
        writer.write_command(cmd)
        res = writer.wait_for_result(cmd["command_id"], timeout_s=15.0)
        acts = res.get("actions") or []
        first = acts[0] if acts and isinstance(acts[0], dict) else {}
        return first

    def _read_campaign_id(self, attempts: int = 3, retry_delay_s: float = 2.0) -> str | None:
        # A failed read would look like "no ID" and start a new slot, so retry a busy bridge first.
        for attempt in range(1, attempts + 1):
            try:
                first = self._saved_value_command({"type": "get_saved_value", "key": campaign_slots.CAMPAIGN_ID_KEY})
            except (OSError, TimeoutError):
                if attempt == attempts:
                    raise
            else:
                if first.get("ok") or attempt == attempts:
                    value = (first.get("return_value") or {}).get("value") if first.get("ok") else None
                    return value if isinstance(value, str) and value.strip() else None
            self._check_cancel()
            time.sleep(retry_delay_s)
        return None

    def _write_campaign_id(self, campaign_id: str) -> bool:
        first = self._saved_value_command(
            {"type": "set_saved_value", "key": campaign_slots.CAMPAIGN_ID_KEY, "value": campaign_id})
        return bool(first.get("ok"))

    def _prune_dead_factions(self, profile: profiles.Profile, state: dict[str, Any]) -> profiles.Profile:
        live_choices = {item["key"]: item["is_human"] for item in profiles.faction_choices(state)}
        surviving = tuple(f for f in profile.factions if live_choices.get(f.key) is not None)
        pruned_dead = [f.key for f in profile.factions if live_choices.get(f.key) is None]
        if pruned_dead and surviving:
            profile = replace(profile, factions=surviving)
            self.emit("pruned_dead_factions", factions=pruned_dead)
        return profile

    def _replace_dead_rivals(self, profile: profiles.Profile, state: dict[str, Any]) -> profiles.Profile:
        """Keep living automatic rivals and give the places of destroyed ones to the next biggest nearby."""
        old = [faction.key for faction in profile.factions]
        raw = profiles.automatic_roster(self.rivals_raw, state, {**(self.rivals or {}), "current": old})
        new = raw["watched"]
        if new == old:
            return profile
        updated = profiles.resolve_profile(raw)
        campaign_slots.save_rivals(profile.folder(self.data_dir), new)
        self.emit(
            "rivals_changed", factions=new, lost=[key for key in old if key not in new],
            joined=[key for key in new if key not in old], turn=state.get("turn"),
            campaign=state.get("campaign_name"), player=state.get("player_faction"),
        )
        return updated

    def _rivals_need_change(self, turn: int) -> bool:
        """Once per player turn: True when a rival was destroyed and `next_profile` holds the new roster."""
        if self.rivals is None or self.profile is None or turn == self.rivals_turn:
            return False
        try:
            state = launch.read_campaign_state(timeout_s=8, check_cancel=self._check_cancel)
        except (OSError, RuntimeError):  # busy or closing game: the next poll tries again
            return False
        self.rivals_turn = turn
        if (state.get("player_faction"), state.get("campaign_name")) != (self.player, self.campaign):
            reason = "Loaded campaign or player changed. Start the AI again for this campaign."
            self.stop.set()
            self.emit("error", error=reason)
            self._phase("stopping", reason=reason)
            return False
        self._refresh_dead_courts(self.profile)
        try:
            updated = self._replace_dead_rivals(self.profile, state)
        except ValueError as exc:  # nobody is left to play
            self.stop.set()
            self._phase("stopping", reason=str(exc))
            return False
        if updated is self.profile:
            return False
        self.next_profile = updated
        return True

    def _watch(self) -> None:
        restarted = False
        while True:
            result = self._run_watcher(restarted=restarted)
            self.recovery = result.get("recovery") or {}
            status, release = result["status"], result.get("release_status")
            if status != "roster_changed":
                break
            with self.lock:
                self.profile, self.next_profile = self.next_profile, None
            if release == "unconfirmed" or self.stop.is_set() or self.pause.is_set():
                break
            restarted = True
        if release == "unconfirmed":
            self._phase("recovery", release_status=release, reason=result.get("reason"))
        elif status in ("paused", "stopped_on_popup", "roster_changed") and not self.stop.is_set():
            self._phase("paused", release_status=release, reason=result.get("reason"))
        else:
            self._cleanup_session(status=status, release_status=release, reason=result.get("reason"))

    def _run_watcher(self, *, restarted: bool = False) -> dict[str, Any]:
        self._check_cancel()
        assert self.profile is not None and self.player is not None and self.process is not None
        profile = self.profile
        main, *others = profile.factions
        folder = profile.folder(self.data_dir)
        memory = folder / "memory"
        chat = folder / "chat"

        timing_path = folder / "turn-timing.jsonl"
        audit_path = folder / "turn-audit.jsonl"
        game_process_identity = self.process.identity
        watch_id = uuid4().hex
        timing_write_error = False
        timing_write_lock = threading.Lock()
        audit_write_error = False
        audit_write_lock = threading.Lock()
        last_event_by_stream: dict[str, int] = {}
        last_forces_by_faction: dict[str, tuple[str | None, int, set[int]]] = {}

        def record_audit(record: dict[str, Any]) -> None:
            with audit_write_lock:
                write_audit_record(record)

        def write_audit_record(record: dict[str, Any]) -> None:
            nonlocal audit_write_error
            row = {"schema_version": 1, "profile": profile.name, "watch_id": watch_id,
                   "game_process": game_process_identity, "recorded_at_unix": time.time(), **record}
            snapshot = row.get("snapshot")
            stream = None
            last_event = None
            force_observation = None
            if isinstance(snapshot, dict):
                window = snapshot.get("event_window") or {}
                stream = window.get("stream")
                if isinstance(stream, str):
                    previous_event = last_event_by_stream.get(stream, 0)
                    dropped = window.get("dropped", 0)
                    events = [event for event in window.get("events", []) if event["audit_sequence"] > previous_event]
                    last_event = events[-1]["audit_sequence"] if events else previous_event
                    row["snapshot"] = {**snapshot, "event_window": {
                        **window, "events": events, "unseen_events_dropped": max(0, dropped - previous_event),
                    }}
                faction_key = row.get("faction_key")
                turn = snapshot.get("turn")
                if isinstance(faction_key, str) and isinstance(turn, int) and snapshot.get("faction_found"):
                    force_ids = {f["force_cqi"] for f in snapshot.get("forces", []) if isinstance(f.get("force_cqi"), int)}
                    previous = last_forces_by_faction.get(faction_key)
                    if previous is not None and previous[0] == stream and previous[1] <= turn:
                        row["forces_missing_since_last_snapshot"] = sorted(previous[2] - force_ids)
                    force_observation = (faction_key, (stream, turn, force_ids))
            try:
                with audit_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            except (OSError, ValueError, TypeError) as exc:
                if not audit_write_error:
                    self.emit("error", error=f"Could not save turn audit to {audit_path}: {exc}")
                    audit_write_error = True
            else:
                audit_write_error = False
                if last_event is not None:
                    last_event_by_stream[stream] = last_event
                if force_observation is not None:
                    last_forces_by_faction[force_observation[0]] = force_observation[1]

        def record_timing(report: dict[str, Any]) -> None:
            nonlocal timing_write_error
            if not report.get("timing"):
                return
            row = {
                key: report[key] for key in (
                    "turn", "faction_key", "status", "agent", "model", "thinking", "held_seconds",
                    "steps_executed", "speculative_hit", "release_status", "trigger", "timing",
                    "hold_command_id", "speculative", "ai_build", "usage",
                ) if key in report
            }
            row["recorded_at_unix"] = time.time()
            row["game_process"] = game_process_identity
            row["watch_id"] = watch_id
            if report.get("planning"):
                row["model_calls"] = [
                    {key: item[key] for key in (
                        "role", "seconds", "speculative_hit", "speculative_saved_seconds", "ai_build", "usage",
                    ) if key in item}
                    for item in report["planning"] if isinstance(item, dict)
                ]
            with timing_write_lock:
                try:
                    with timing_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                except OSError as exc:
                    if not timing_write_error:
                        self.emit("error", error=f"Could not save turn timings to {timing_path}: {exc}")
                        timing_write_error = True
                else:
                    timing_write_error = False

        def on_turn(report: dict[str, Any]) -> None:
            record_timing(report)
            self.emit("turn_report", **_bounded_turn(report))
            try:  # fingerprint for recognising this campaign later (fallback when a save has no ID)
                campaign_slots.record_fingerprint(folder, json.loads(self.state_file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass

        def on_event(record: dict[str, Any]) -> None:
            event = str(record["event"])
            fields = {key: val for key, val in record.items() if key != "event"}
            if event == "orders_acknowledged":
                fields.pop("planning", None)
            elif event in ("turn_timing", "background_strategy_timing"):
                record_timing(record)
            self.emit(event, **fields)

        record_audit({
            "event": "watch_started", "player": self.player, "preset": profile.preset,
            "imperial_mode": profile.imperial_mode, "construction": profile.construction,
            "include_faction_lore": profile.include_faction_lore,
            "turn_planning": profile.turn_planning, "directed_movement": profile.directed_movement,
            "parallel_fanout": profile.parallel_fanout,
            "fast_policy_diplomacy": profile.fast_policy_diplomacy,
            "strategic_plan_interval": profile.strategic_plan_interval,
            "strategic_thinking": profile.strategic_thinking,
            "strategic_plan_async": profile.strategic_plan_async,
            "max_steps": profile.max_steps, "memory_limits": profile.memory_limits,
            "debug_order_reasons": profile.debug_order_reasons,
            "debug_keep_bridge_results": profile.debug_keep_bridge_results,
            "interactive": profile.interactive, "lock_native_diplomacy": profile.lock_native_diplomacy,
            "auto_battle": profile.auto_battle, "auto_diplomacy": profile.auto_diplomacy,
            "factions": [{"key": faction.key, "personality": faction.prompt.name, **asdict(faction.ai)}
                         for faction in profile.factions],
        })
        self.dead_courts.clear()
        self._live_cache = None
        self._phase("watching", player=self.player, restarted=restarted,
                    faction_keys=[faction.key for faction in profile.factions])
        cfg_overrides = {
            "SPECULATIVE_PREPLAN_ENABLED": profile.parallel_fanout,
            "FAST_POLICY_DIPLOMACY_ENABLED": profile.fast_policy_diplomacy,
            "STRATEGIC_PLAN_INTERVAL": profile.strategic_plan_interval,
            "STRATEGIC_THINKING": profile.strategic_thinking,
            "STRATEGIC_PLAN_ASYNC": profile.strategic_plan_async,
            "DEBUG_ORDER_REASONS": profile.debug_order_reasons,
            "DEBUG_KEEP_BRIDGE_RESULTS": profile.debug_keep_bridge_results,
        }
        for key, value in profile.memory_limits.items():
            cfg_overrides[profiles.MEMORY_LIMITS[key][0]] = value
        cfg_overrides["OLLAMA_NUM_CTX"] = profile.ollama_num_ctx
        prev_cfg = {k: getattr(config, k) for k in cfg_overrides}
        for k, v in cfg_overrides.items():
            setattr(config, k, v)
        try:
            result = watcher.watch_turns(
                faction_key=main.key, player_faction_key=self.player, prompt_file=main.prompt,
                memory_file=memory / f"{main.key}.json",
                additional_factions={faction.key: (faction.prompt, memory / f"{faction.key}.json") for faction in others},
                ai_settings_by_faction={faction.key: faction.ai for faction in profile.factions},
                emperor_ai_override=profile.emperor_ai, imperial_mode=profile.imperial_mode, chat_dir=chat,
                lock_native_diplomacy=profile.lock_native_diplomacy, interactive=profile.interactive,
                auto_battle=profile.auto_battle, auto_diplomacy=profile.auto_diplomacy,
                stop_event=self.stop, pause_event=self.pause, is_running_fn=self.process.running,
                on_event_fn=on_event, on_turn_fn=on_turn,
                on_audit_fn=record_audit, on_player_turn_fn=self._rivals_need_change,
                include_faction_lore=profile.include_faction_lore, game_root=profile.game_root,
                turn_planning=profile.turn_planning, directed_movement=profile.directed_movement,
                native_construction=profile.construction == "native",
                parallel_fanout=profile.parallel_fanout, max_steps=profile.max_steps,
                debug_reasons=profile.debug_order_reasons,
                native_ai_fallback=True,
            )
        finally:
            for k, v in prev_cfg.items():
                setattr(config, k, v)
        record_audit({"event": "watch_finished", "status": result["status"],
                      "release_status": result.get("release_status"), "reason": result.get("reason")})
        return result

    def _unload_local_models(self, profile: profiles.Profile) -> None:
        """When the LLM session really ends, free Ollama models from VRAM (Attila shares the GPU).

        Not called between turns or on pause: during a session the model stays loaded
        (OLLAMA_KEEP_ALIVE) so every turn and resume starts without reloading it. The CLI providers
        need nothing here because their sessions are processes that close with the watcher.
        """
        ais = [faction.ai for faction in profile.factions]
        if profile.emperor_ai is not None:
            ais.append(profile.emperor_ai)
        if any(ai.agent == "player2" for ai in ais):
            stop_player2_heartbeat()  # Player2 counts /health pings as play time: stop when play stops
        models = [ai.model for ai in ais if ai.agent == "ollama" and ai.model]
        unloaded = [model for model in dict.fromkeys(models) if unload_ollama_model(model)]
        if unloaded:
            self.emit("local_models_unloaded", models=unloaded)

    def _recover(self) -> None:
        if self.process is None:
            return
        if not self.process.running():
            self._cleanup_session(release_status="game_exited")
            return
        if self.recovery:
            payload = dict(self.recovery)
            diplomacy = payload.pop("diplomacy_factions", [])
            if payload:
                recovered = watcher.recover_faction_turns(**payload, is_running_fn=self.process.running)
                if not watcher._release_confirmed(recovered) and recovered.get("status") != "noop":
                    raise RuntimeError(f"Control recovery returned {recovered.get('status')}.")
                self.recovery = {"diplomacy_factions": diplomacy} if diplomacy else {}
            if diplomacy:
                restored = watcher.restore_native_diplomacy(
                    diplomacy, command_path=writer.DEFAULT_COMMAND_PATH, result_path=writer.DEFAULT_RESULT_PATH,
                )
                if not watcher._release_confirmed(restored):
                    raise RuntimeError(f"Diplomacy recovery returned {restored.get('status')}.")
            self.recovery = {}
            self.emit("recovered", release_status="released")
        else:
            self.emit("recovered", release_status="not_needed")
        if self.stop.is_set():
            self._cleanup_session(release_status="released")
        else:
            self._phase("paused")

    def _perform(self, command: dict[str, Any]) -> None:
        name = command["cmd"]
        if name == "recover":
            self._recover()
        elif name == "resume":
            if self.profile is None or self.stop.is_set():
                return
            state = self._attach_snapshot(require_writer=True)
            if profiles.confirmed_player(state) != self.player or state.get("campaign_name") != self.campaign:
                raise ValueError("Loaded campaign or player changed. Stop and attach again.")
            if self.rivals is not None:
                self._bind_campaign_memory(self.profile, state)
                folder = self.profile.folder(self.data_dir)
                saved = campaign_slots.load_rivals(folder)
                if saved == [faction.key for faction in self.profile.factions]:
                    resumed_profile = self._replace_dead_rivals(self.profile, state)
                else:  # another playthrough of the same faction was loaded: it has its own rivals
                    raw_roster = profiles.automatic_roster(
                        self.rivals_raw, state, {**self.rivals, "current": saved, "remembered": {}},
                    )
                    resumed_profile = profiles.resolve_profile(raw_roster)
                    campaign_slots.save_rivals(folder, raw_roster["watched"])
                    self.emit("rivals_chosen", factions=raw_roster["watched"], campaign=self.campaign, player=self.player)
                self.rivals_turn = state.get("turn")
            else:
                resumed_profile = self._prune_dead_factions(self.profile, state)
                profiles.validate_roster(resumed_profile, state)
                self._bind_campaign_memory(resumed_profile, state)
            with self.lock:
                self.profile = resumed_profile
            self._watch()
        elif name == "scan":
            self._check_cancel()
            self._scan_factions(command.get("game_root"))
            self._phase("idle")
        elif name in ("install", "uninstall"):
            raw_prof = command.get("profile")
            profile_obj: profiles.Profile | None = None
            try:
                profile_obj = profiles.resolve_profile(raw_prof)
            except (OSError, ValueError, TypeError):
                raw_root = str((raw_prof or {}).get("game_root") or "").strip() if isinstance(raw_prof, dict) else ""
                if not raw_root:
                    raise
                camp = str((raw_prof or {}).get("campaign_folder") or "main_attila").strip() if isinstance(raw_prof, dict) else "main_attila"
                self._setup_action(name, None, game_root=Path(raw_root).expanduser().resolve(), campaign_folder=camp)
                self._phase("idle")
                return
            self._setup_action(name, profile_obj)
            self._phase("idle")
        else:
            raw = command.get("profile")
            profile = profiles.resolve_profile(raw)
            rivals = command.get("rivals")
            if profile.auto_rivals and not isinstance(rivals, dict):
                # The profile's own list is not used, so only its global AI is checked.
                rivals = {"count": profile.auto_rivals}
                profile = profiles.resolve_profile({**raw, "watched": []})
            if name in ("start", "attach"):
                self._start(name, profile, raw_profile=raw, rivals=rivals if isinstance(rivals, dict) else None)
            else:
                self._setup_action(name, profile)
                self._phase("idle")

    def run(self) -> None:
        try:
            while not self.closing.is_set():
                try:
                    command = self.actions.get(timeout=0.2)
                except queue.Empty:
                    if self.phase in ("paused", "recovery", "stopping"):
                        if self.process is not None and not self.process.running():
                            self._cleanup_session(release_status="game_exited")
                        elif self.stop.is_set() and not self.recovery:
                            self._cleanup_session(release_status="not_needed")
                        elif self.stop.is_set() and self.phase == "stopping":
                            self._phase("recovery", release_status="unconfirmed")
                    continue
                try:
                    self._perform(command)
                except Exception as exc:  # noqa: BLE001
                    if not self.stop.is_set() or self.recovery:
                        self.emit("error", error=str(exc)[:2000])
                    if self.recovery:
                        self._phase("recovery", release_status="unconfirmed")
                    elif command["cmd"] == "resume" and not self.stop.is_set():
                        self._phase("paused", reason=str(exc)[:500])
                    else:
                        self._cleanup_session(status="stopped" if self.stop.is_set() else "error")
        finally:
            if self.recovery:
                try:
                    self._recover()
                except Exception as exc:  # noqa: BLE001
                    self.emit("error", error=f"Release remains unconfirmed: {exc}")
            if self.phase != "idle" or self.lease is not None:
                self._cleanup_session(release_status="unconfirmed" if self.recovery else "not_needed")


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")
    worker = SessionWorker(JsonEvents(sys.stdout))
    # Reserve stdout for JSON Lines, including while calling legacy modules.
    with contextlib.redirect_stdout(sys.stderr):
        reader = threading.Thread(target=worker.read_commands, args=(sys.stdin,), daemon=True)
        reader.start()
        worker.run()


if __name__ == "__main__":
    main()
