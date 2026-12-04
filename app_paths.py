"""Bundle vs. writable data directory resolution for source and frozen (.exe) runs."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys

APP_NAME = "ATTILA Smart AI"
DEFAULT_BUNDLE_ROOT = Path(__file__).resolve().parent


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller frozen executable."""
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """Return read-only application/resource root (repo root in dev, _MEIPASS when frozen)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return DEFAULT_BUNDLE_ROOT


def data_root() -> Path:
    """Return writable data root (repo root in dev; %LOCALAPPDATA%\\ATTILA Smart AI when frozen)."""
    override = os.environ.get("ATTILA_AI_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return (base / APP_NAME).resolve()
    return bundle_root()


def _is_isolated_data_mode() -> bool:
    return is_frozen() or bool(os.environ.get("ATTILA_AI_DATA_DIR", "").strip())


def state_reader_dir() -> Path:
    return data_root() / "state_reader"


def state_writer_dir() -> Path:
    return data_root() / "state_writer"


def launcher_data_dir() -> Path:
    if not _is_isolated_data_mode():
        return bundle_root() / "campaign_data" / "launcher"
    return data_root() / "launcher"


def prompt_dir() -> Path:
    bundled = bundle_root() / "ai_agent" / "faction_ai" / "prompts"
    if not _is_isolated_data_mode():
        return bundled
    writable = data_root() / "prompts"
    writable.mkdir(parents=True, exist_ok=True)
    if bundled.is_dir():
        for src in bundled.glob("*.txt"):
            dst = writable / src.name
            if not dst.exists():
                shutil.copy2(src, dst)
    return writable


def terrain_cache_dir() -> Path:
    if not _is_isolated_data_mode():
        return bundle_root() / "ai_agent" / "faction_ai" / "cache"
    return data_root() / "cache"


def faction_memory_dir() -> Path:
    if not _is_isolated_data_mode():
        return bundle_root() / "ai_agent" / "faction_ai" / "memory"
    return data_root() / "memory"


def ensure_runtime_sys_paths() -> None:
    """Ensure bare helper imports (`write`, `launch_continue`, `end_turn`) resolve in source mode."""
    root = bundle_root()
    candidates = (
        root,
        root / "state_writer",
        root / "state_writer" / "native",
        root / "game_controler" / "start_game_continue",
        root / "game_controler" / "end_turn",
    )
    for path in candidates:
        if path.is_dir():
            text = str(path)
            if text not in sys.path:
                sys.path.insert(0, text)


def worker_command() -> list[str]:
    """Return subprocess argv to start the launcher session worker."""
    if is_frozen():
        return [sys.executable, "--worker"]
    return [sys.executable, "-u", "-m", "campaign_data.launcher.worker"]


def diplomatic_chat_command(chat_dir: Path, player_faction_key: str, courts: list[str]) -> list[str]:
    """Return subprocess argv to open the interactive diplomatic chat console."""
    if is_frozen():
        cmd = [
            sys.executable,
            "--diplomatic-chat",
            str(chat_dir),
            "--interactive",
            "--player",
            str(player_faction_key),
        ]
    else:
        cmd = [
            sys.executable,
            "-m",
            "ai_agent.faction_ai.diplomatic_chat",
            str(chat_dir),
            "--interactive",
            "--player",
            str(player_faction_key),
        ]
    for key in courts:
        cmd.extend(["--court", key])
    return cmd
