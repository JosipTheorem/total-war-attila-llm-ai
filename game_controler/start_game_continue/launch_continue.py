"""Launch Total War: ATTILA and continue the latest campaign save."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

_HERE_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_HERE_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERE_REPO_ROOT))
import app_paths  # noqa: E402

app_paths.ensure_runtime_sys_paths()

REPO_ROOT = app_paths.bundle_root()
STATE_READER_DIR = app_paths.state_reader_dir()
STATE_WRITER_DIR = app_paths.state_writer_dir()

import write as sw_write  # noqa: E402

_STEAM_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"')
_FALLBACK_GAME_ROOT = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Total War Attila")


def _steam_library_roots() -> list[Path]:
    roots: list[Path] = []
    if os.name == "nt":
        try:
            import winreg
        except ImportError:
            winreg = None  # type: ignore[assignment]
        if winreg is not None:
            for hive, subkey, value in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        raw, _ = winreg.QueryValueEx(key, value)
                    if isinstance(raw, str) and raw.strip():
                        roots.append(Path(raw.strip()))
                except OSError:
                    continue
    for fallback in (
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
    ):
        if fallback not in roots:
            roots.append(fallback)

    expanded: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            expanded.append(path)

    for root in roots:
        _add(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                text = ""
            for match in _STEAM_VDF_PATH_RE.finditer(text):
                lib = match.group(1).replace("\\\\", "\\").strip()
                if lib:
                    _add(Path(lib))
    return expanded


def detect_game_root() -> Path:
    """Locate Total War: ATTILA via ATTILA_GAME_ROOT, Steam registry/VDF, or standard paths."""
    env_root = os.environ.get("ATTILA_GAME_ROOT", "").strip().strip('"')
    if env_root:
        return Path(env_root)
    candidates = [lib / "steamapps" / "common" / "Total War Attila" for lib in _steam_library_roots()]
    candidates.extend((
        Path(r"C:\GOG Games\Total War ATTILA"),
        Path(r"D:\GOG Games\Total War ATTILA"),
    ))
    for candidate in candidates:
        if (candidate / "Attila.exe").is_file():
            return candidate
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return _FALLBACK_GAME_ROOT


DEFAULT_GAME_ROOT = detect_game_root()
EXPECTED_STEAM_APPID = "325610"

_WORKING_DIR_RE = re.compile(r'^\s*add_working_directory\s+"([^"]+)";\s*$')
_MOD_PACK_RE = re.compile(r'^\s*mod\s+"([^"]+)";\s*$')


def default_save_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "The Creative Assembly" / "Attila" / "save_games"


_ORIG_SUBPROCESS_RUN = subprocess.run
_PROCESS_CACHE_LOCK = threading.Lock()
_PROCESS_HANDLE_CACHE: dict[str, int] = {}

if os.name == "nt":
    # Private WinDLL instance avoids argtypes collisions if this module is imported under multiple names.
    _k32 = ctypes.WinDLL("kernel32", use_last_error=False)
    _TH32CS_SNAPPROCESS = 0x00000002
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetExitCodeProcess.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wintypes.BOOL


def _win32_is_process_running(image_name: str) -> bool | None:
    if os.name != "nt":
        return None
    key = image_name.lower()
    with _PROCESS_CACHE_LOCK:
        cached_h = _PROCESS_HANDLE_CACHE.get(key)
        if cached_h:
            exit_code = wintypes.DWORD()
            if _k32.GetExitCodeProcess(cached_h, ctypes.byref(exit_code)):
                if exit_code.value == _STILL_ACTIVE:
                    return True
            _k32.CloseHandle(cached_h)
            _PROCESS_HANDLE_CACHE.pop(key, None)

        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE_VALUE:
            return None
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            found_pid: int | None = None
            ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.lower() == key:
                    found_pid = int(entry.th32ProcessID)
                    break
                ok = _k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)

        if found_pid is None:
            return False
        h_proc = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, found_pid)
        if h_proc:
            _PROCESS_HANDLE_CACHE[key] = h_proc
        return True


def _no_window_kwargs() -> dict[str, Any]:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def is_process_running(image_name: str) -> bool:
    if os.name == "nt" and subprocess.run is _ORIG_SUBPROCESS_RUN:
        fast = _win32_is_process_running(image_name)
        if fast is not None:
            return fast
    for _attempt in range(2):
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH"],
                capture_output=True,
                text=True,
                timeout=15,
                **_no_window_kwargs(),
            )
            return image_name.lower() in proc.stdout.lower()
        except subprocess.TimeoutExpired:
            continue
        except OSError:
            return False
    # Transient OS tasklist stalls shouldn't falsely crash long End-Turn waits;
    # the outer timeout / probe check still catches a truly hung game.
    return True


def is_attila_running() -> bool:
    return is_process_running("Attila.exe")


def _read_mod_script_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if b"\x00" in raw[:64]:
        try:
            return raw.decode("utf-16le", errors="replace")
        except UnicodeError:
            pass
    return raw.decode("utf-8", errors="replace")


_FLEX_WORKING_DIR_RE = re.compile(
    r'^\s*add_working_directory\s+(?:"([^"]+)"|([^;\s]+))\s*;?\s*$', re.IGNORECASE
)
_FLEX_MOD_PACK_RE = re.compile(
    r'^\s*mod\s+(?:"([^"]+)"|([^;\s]+))\s*;?\s*$', re.IGNORECASE
)


def parse_used_mods(
    used_mods_path: Path,
    game_root: Path,
    *,
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Read and validate Attila's used_mods.txt without modifying any files."""
    if not used_mods_path.is_file():
        raise FileNotFoundError(f"used_mods.txt not found: {used_mods_path}")

    working_dirs: list[str] = []
    resolved_dirs: list[Path] = []
    mods: list[str] = []
    for raw_line in _read_mod_script_text(used_mods_path).splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "--", "//")):
            continue
        # Strip inline trailing comments outside quotes
        for marker in ("//", "--", "#"):
            idx = line.find(marker)
            if idx != -1 and line[:idx].count('"') % 2 == 0:
                line = line[:idx].strip()
        if not line:
            continue
        m_dir = _FLEX_WORKING_DIR_RE.match(line)
        if m_dir:
            raw_d = (m_dir.group(1) or m_dir.group(2) or "").strip()
            p_d = Path(raw_d)
            resolved = p_d if p_d.is_absolute() else (game_root / p_d)
            working_dirs.append(str(resolved))
            resolved_dirs.append(resolved)
            continue
        m_mod = _FLEX_MOD_PACK_RE.match(line)
        if m_mod:
            mods.append((m_mod.group(1) or m_mod.group(2) or "").strip())

    missing_dirs = [str(d) for d in resolved_dirs if not d.is_dir()]
    search_roots = [game_root / "data", *resolved_dirs]

    def _pack_exists(pack: str) -> bool:
        if any((root / pack).is_file() for root in search_roots):
            return True
        if pack.lower().startswith(("data/", "data\\")) and (game_root / pack).is_file():
            return True
        return False

    missing_packs = [pack for pack in mods if not _pack_exists(pack)]

    return {
        "path": str(used_mods_path),
        "working_directories": working_dirs,
        "mods": mods,
        "missing_directories": missing_dirs,
        "missing_packs": missing_packs,
        "valid": (bool(mods) or allow_empty) and not missing_dirs and not missing_packs,
    }


def find_latest_save(save_dir: Path, save_name: str | None = None) -> Path:
    """Resolve an explicit save filename or select the newest .save file by mtime."""
    if not save_dir.is_dir():
        raise FileNotFoundError(f"Save directory not found: {save_dir}")

    if save_name:
        if any(sep in save_name for sep in ("/", "\\")) or save_name in (".", ".."):
            raise ValueError(f"save_name must be a filename inside {save_dir}: {save_name!r}")
        candidate = save_dir / save_name
        if not candidate.is_file() and not save_name.lower().endswith(".save"):
            candidate = save_dir / f"{save_name}.save"
        if not candidate.is_file():
            raise FileNotFoundError(f"Requested save file not found: {candidate}")
        return candidate

    saves = [p for p in save_dir.glob("*.save") if p.is_file()]
    if not saves:
        raise FileNotFoundError(f"No .save files found in {save_dir}")
    saves.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return saves[0]


def inspect_launch_environment(
    game_root: Path,
    save_dir: Path,
    save_name: str | None = None,
    *,
    allow_empty_mods: bool = False,
    require_save: bool = True,
) -> dict[str, Any]:
    """Read-only inspection of Attila installation, active mods, and target save."""
    exe_path = game_root / "Attila.exe"
    appid_path = game_root / "steam_appid.txt"
    used_mods_path = game_root / "used_mods.txt"

    appid_text = (
        appid_path.read_text(encoding="utf-8", errors="ignore").strip()
        if appid_path.is_file()
        else None
    )
    used_mods = (
        parse_used_mods(used_mods_path, game_root, allow_empty=allow_empty_mods)
        if used_mods_path.is_file()
        else (
            {"path": str(used_mods_path), "working_directories": [], "mods": [], "missing_directories": [], "missing_packs": [], "valid": True}
            if allow_empty_mods
            else {"path": str(used_mods_path), "valid": False, "error": "missing used_mods.txt"}
        )
    )

    campaigns_dir = game_root / "data" / "campaigns"
    installed_mods: dict[str, dict[str, bool]] = {}
    if campaigns_dir.is_dir():
        for camp in sorted(campaigns_dir.iterdir()):
            if camp.is_dir():
                installed_mods[camp.name] = {
                    "state_reader": (camp / "mods" / "state_reader" / "scripting.lua").is_file(),
                    "state_writer": (camp / "mods" / "state_writer" / "scripting.lua").is_file(),
                }

    target_save = find_latest_save(save_dir, save_name=save_name) if require_save or save_name else None
    stat = target_save.stat() if target_save is not None else None

    return {
        "game_root": str(game_root),
        "exe_path": str(exe_path),
        "exe_exists": exe_path.is_file(),
        "steam_appid": appid_text,
        "steam_appid_ok": appid_text == EXPECTED_STEAM_APPID,
        "steam_running": is_process_running("steam.exe"),
        "attila_running": is_attila_running(),
        "twase_present": (game_root / "TWASE" / "TWASE.dll").is_file()
        and (game_root / "winmm.dll").is_file(),
        "state_writer_dll_present": (game_root / "state_writer.dll").is_file(),
        "installed_campaign_mods": installed_mods,
        "used_mods": used_mods,
        "save_dir": str(save_dir),
        "target_save": {
            "name": target_save.name,
            "path": str(target_save),
            "size_bytes": stat.st_size,
            "mtime": stat.st_mtime,
        } if target_save is not None and stat is not None else None,
    }


def build_launch_command(game_root: Path, save_file: Path) -> list[str]:
    """Build the CA Launcher-compatible Attila.exe Continue command line."""
    exe_path = game_root / "Attila.exe"
    return [
        str(exe_path),
        "game_startup_mode",
        "campaign_load",
        save_file.name,
        ";",
        "used_mods.txt;",
    ]


def read_campaign_state(
    state_reader_dir: Path = STATE_READER_DIR,
    timeout_s: float = 15.0,
    poll_interval_s: float = 0.03,
    *,
    focus_factions: list[str] | tuple[str, ...] | None = None,
    full: bool = False,
    check_cancel: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Request and parse a fresh campaign snapshot via state_reader's request/state files."""
    req_path = state_reader_dir / "request.txt"
    state_path = state_reader_dir / "state.json"
    token = uuid.uuid4().hex
    spec = token
    if focus_factions:
        cleaned = ",".join(sorted({str(f).strip() for f in focus_factions if str(f).strip()}))
        if cleaned:
            spec += f"|focus={cleaned}"
    if full:
        spec += "|full=1"
    if check_cancel is not None:
        check_cancel()
    state_reader_dir.mkdir(parents=True, exist_ok=True)
    req_path.write_text(spec, encoding="utf-8")

    markers = (f'"request_id": "{token}"', f'"request_id":"{token}"')
    last_sig: tuple[int, int] | None = None
    deadline = time.monotonic() + timeout_s
    while time.monotonic() <= deadline:
        if check_cancel is not None:
            check_cancel()
        if state_path.is_file():
            try:
                st = state_path.stat()
                sig = (st.st_mtime_ns, st.st_size)
                if sig != last_sig:
                    with state_path.open("rb") as fh:
                        head = fh.read(512).decode("utf-8", errors="ignore")
                    matched = any(m in head for m in markers)
                    raw: str | None = None
                    if not matched and "request_id" not in head:
                        raw = state_path.read_text(encoding="utf-8")
                        matched = any(m in raw for m in markers)
                    if matched:
                        if raw is None:
                            raw = state_path.read_text(encoding="utf-8")
                        return json.loads(raw)
                    last_sig = sig  # only after a successful read: Windows can lock the file for a moment
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(poll_interval_s)
    raise TimeoutError(f"Timed out after {timeout_s:.1f}s waiting for state_reader token {token}")


def summarize_campaign_state(state: dict[str, Any]) -> dict[str, Any]:
    """Extract concise readiness fields from a full state_reader dump."""
    factions = state.get("factions", [])
    human_factions = [f.get("key") for f in factions if f.get("is_human")]
    return {
        "request_id": state.get("request_id"),
        "campaign_name": state.get("campaign_name"),
        "turn": state.get("turn"),
        "season": state.get("season"),
        "is_player_turn": state.get("is_player_turn"),
        "player_faction": state.get("player_faction"),
        "human_factions": human_factions,
        "active_factions_count": len(factions),
        "pending_battle": state.get("pending_battle"),
        "elapsed_ms": state.get("elapsed_ms"),
    }


# Pause between readiness probes while the campaign model is still loading.
READY_RETRY_DELAY_S = 5.0


def wait_for_campaign_ready(
    *,
    timeout_s: float = 120.0,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    state_reader_dir: Path = STATE_READER_DIR,
    verify_state_reader: bool = True,
    process: subprocess.Popen[Any] | None = None,
    read_state_fn: Callable[[], dict[str, Any]] | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Wait for state_writer (version) and optionally state_reader to confirm loaded campaign."""
    if check_cancel is not None:
        check_cancel()
    deadline = time.monotonic() + timeout_s
    after: dict[str, Any] = {}
    attempt = 0
    while True:
        # Retries skip the UI snapshot: touching UI while the campaign is still loading is unsafe.
        cmd = sw_write.build_command([{"type": "version"}], turn_phase="immediate", lite_snap=attempt > 0)
        attempt += 1
        sw_write.write_command(cmd, command_path)
        cmd_id = cmd["command_id"]
        per_cmd_path = result_path.parent / "results" / f"{cmd_id}.json"

        writer_result: dict[str, Any] | None = None
        while time.monotonic() <= deadline:
            if check_cancel is not None:
                check_cancel()
            if process is not None:
                rc = process.poll()
                if rc is not None:
                    raise RuntimeError(f"Attila.exe exited unexpectedly with return code {rc}")
            for cand in (per_cmd_path, result_path):
                try:
                    res = json.loads(cand.read_text(encoding="utf-8"))
                except (FileNotFoundError, json.JSONDecodeError, OSError):
                    continue
                if res.get("command_id") == cmd_id and res.get("status") != "queued":
                    writer_result = res
                    break
            if writer_result is not None:
                break
            time.sleep(0.15)

        if writer_result is None:
            raise TimeoutError(
                f"Timed out after {timeout_s:.1f}s waiting for campaign readiness ({cmd_id})"
            )

        sw_write.require_version_result(writer_result, "state_writer readiness probe")

        after = writer_result.get("after") or {}
        if isinstance(after.get("turn_number"), int):
            break
        # A command written right after launch can run on the first tick, before the campaign
        # model is usable (turn_number comes back as a function). Ask again shortly.
        if time.monotonic() + READY_RETRY_DELAY_S > deadline:
            raise RuntimeError(f"Campaign model did not report an integer turn_number: {after}")
        retry_at = time.monotonic() + READY_RETRY_DELAY_S
        while time.monotonic() < retry_at:
            if check_cancel is not None:
                check_cancel()
            if process is not None and process.poll() is not None:
                raise RuntimeError(f"Attila.exe exited unexpectedly with return code {process.poll()}")
            time.sleep(0.25)

    reader_summary: dict[str, Any] | None = None
    if verify_state_reader:
        remaining = max(5.0, deadline - time.monotonic())
        if read_state_fn is not None:
            full_state = read_state_fn()
        else:
            full_state = read_campaign_state(state_reader_dir, timeout_s=min(20.0, remaining), check_cancel=check_cancel)
        reader_summary = summarize_campaign_state(full_state)

    return {
        "ready": True,
        "command_id": cmd_id,
        "state_writer": {
            "turn_number": after.get("turn_number"),
            "is_player_turn": after.get("is_player_turn"),
            "active_phase": after.get("active_phase"),
            "active_faction": after.get("active_faction"),
            "button_end_turn": after.get("button_end_turn"),
            "blocking_ui": after.get("blocking_ui"),
            "native_status": (writer_result.get("native") or {}).get("status"),
        },
        "state_reader": reader_summary,
    }


def start_game_continue(
    *,
    game_root: Path = DEFAULT_GAME_ROOT,
    save_dir: Path | None = None,
    save_name: str | None = None,
    dry_run: bool = False,
    wait: bool = True,
    timeout_s: float = 120.0,
    reuse_running: bool = False,
    clear_stale_command: bool = False,
    verify_state_reader: bool = True,
    allow_missing_mods: bool = False,
    allow_empty_mods: bool = False,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    state_reader_dir: Path = STATE_READER_DIR,
    popen_fn: Callable[..., Any] = subprocess.Popen,
) -> dict[str, Any]:
    """Validate mod/save environment, launch Attila Continue, and verify readiness."""
    resolved_save_dir = save_dir if save_dir is not None else default_save_dir()
    env = inspect_launch_environment(
        game_root,
        resolved_save_dir,
        save_name=save_name,
        allow_empty_mods=allow_empty_mods,
    )

    if not env["exe_exists"]:
        raise FileNotFoundError(f"Attila.exe not found in {game_root}")
    if not env["steam_appid_ok"]:
        raise RuntimeError(
            f"steam_appid.txt mismatch or missing (expected {EXPECTED_STEAM_APPID!r}, got {env['steam_appid']!r})"
        )
    if not allow_missing_mods and not env["used_mods"].get("valid"):
        raise RuntimeError(f"Active mod validation failed: {env['used_mods']}")

    save_path = Path(env["target_save"]["path"])
    argv = build_launch_command(game_root, save_path)

    plan: dict[str, Any] = {
        "mode": "dry_run" if dry_run else "launch",
        "cwd": str(game_root),
        "argv": argv,
        "target_save": env["target_save"],
        "mod_count": len(env["used_mods"].get("mods", [])),
        "mods": env["used_mods"].get("mods", []),
        "environment": env,
    }

    if dry_run:
        return plan

    proc: subprocess.Popen[Any] | None = None
    if env["attila_running"]:
        if not reuse_running:
            raise RuntimeError(
                "Attila.exe is already running; close it first or pass --reuse-running"
            )
        plan["mode"] = "reused_running"
    else:
        if not env["steam_running"]:
            raise RuntimeError("Start Steam and sign in before launching ATTILA.")
        if clear_stale_command and command_path.is_file():
            command_path.unlink()
        if popen_fn is subprocess.Popen and os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            proc = popen_fn(
                argv,
                cwd=str(game_root),
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            proc = popen_fn(argv, cwd=str(game_root))
        plan["pid"] = getattr(proc, "pid", None)

    if wait:
        plan["readiness"] = wait_for_campaign_ready(
            timeout_s=timeout_s,
            command_path=command_path,
            result_path=result_path,
            state_reader_dir=state_reader_dir,
            verify_state_reader=verify_state_reader,
            process=proc,
        )

    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-root", type=Path, default=DEFAULT_GAME_ROOT)
    parser.add_argument("--save-dir", type=Path, default=None, help="Override Attila save_games directory")
    parser.add_argument("--save", type=str, default=None, help="Specific .save filename (defaults to newest)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect and print launch plan without starting Attila")
    parser.add_argument("--no-wait", action="store_true", help="Return immediately after spawning Attila.exe")
    parser.add_argument("--timeout", type=float, default=120.0, help="Readiness timeout in seconds")
    parser.add_argument("--reuse-running", action="store_true", help="If Attila.exe is already running, verify it instead of failing")
    parser.add_argument("--clear-stale-command", action="store_true", help="Remove stale state_writer/command.json before launch")
    parser.add_argument("--skip-state-reader", action="store_true", help="Skip state_reader/read.py confirmation")
    parser.add_argument("--allow-missing-mods", action="store_true", help="Allow launch even if used_mods.txt validation reports missing entries")
    parser.add_argument("--allow-vanilla", action="store_true", help="Allow launch when used_mods.txt is empty or absent (Vanilla Attila)")
    args = parser.parse_args()

    out = start_game_continue(
        game_root=args.game_root,
        save_dir=args.save_dir,
        save_name=args.save,
        dry_run=args.dry_run,
        wait=not args.no_wait,
        timeout_s=args.timeout,
        reuse_running=args.reuse_running,
        clear_stale_command=args.clear_stale_command,
        verify_state_reader=not args.skip_state_reader,
        allow_missing_mods=args.allow_missing_mods,
        allow_empty_mods=args.allow_vanilla,
    )
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
