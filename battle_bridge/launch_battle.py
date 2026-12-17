"""Generate a battle from a spec and launch ATTILA straight into it.

    python battle_bridge/launch_battle.py --spec battle_bridge/specs/romans_vs_vandals.json

Steps: build battle XML + render battle_script.lua -> install as loose files in
<game>/data/script/llm_battle/ (our own folder, marked with an owner file) -> back up
protected files -> start Attila.exe with `game_startup_mode battle <xml>` -> wait for
runtime/results.txt "_loaded" and runtime/battle_state.json.
Vanilla packs only unless --mods-file is given (used_mods.txt is never modified).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from battle_bridge import client  # noqa: E402
from battle_bridge.battle_builder import SCRIPT_NAME, build_battle_xml, load_spec  # noqa: E402
from game_controler.start_game_continue.launch_continue import (  # noqa: E402
    default_save_dir,
    detect_game_root,
    is_attila_running,
)

HERE = Path(__file__).resolve().parent
INSTALL_SUBDIR = Path("data") / "script" / "llm_battle"
XML_NAME = "llm_battle.xml"
OWNER_MARKER = "llm_battle.owner"
PROTECTED_SAVES = ("auto_save.save", "Quick Save.save")


def _sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protected_files(game_root: Path) -> list[Path]:
    save_dir = default_save_dir()
    return [save_dir / n for n in PROTECTED_SAVES] + [game_root / "used_mods.txt"]


def backup_protected(game_root: Path, backup_dir: Path) -> dict[str, str | None]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for p in protected_files(game_root):
        hashes[str(p)] = _sha(p)
        if p.is_file():
            shutil.copy2(p, backup_dir / p.name)
    (backup_dir / "hashes.json").write_text(json.dumps(hashes, indent=1), encoding="utf-8")
    return hashes


def verify_or_restore(game_root: Path, backup_dir: Path) -> dict[str, str]:
    hashes = json.loads((backup_dir / "hashes.json").read_text(encoding="utf-8"))
    report = {}
    for p_str, h in hashes.items():
        p = Path(p_str)
        if _sha(p) == h:
            report[p.name] = "unchanged"
        elif h is not None and (backup_dir / p.name).is_file():
            shutil.copy2(backup_dir / p.name, p)
            report[p.name] = "restored"
        else:
            report[p.name] = "changed (no backup)"
    return report


def install_battle(game_root: Path, xml_text: str, runtime_dir: Path) -> Path:
    dst = game_root / INSTALL_SUBDIR
    if dst.exists() and not (dst / OWNER_MARKER).is_file():
        raise RuntimeError(f"{dst} exists and is not ours; refusing to overwrite")
    dst.mkdir(parents=True, exist_ok=True)
    (dst / OWNER_MARKER).write_text("created by total_war_smart_ai battle_bridge\n", encoding="utf-8")
    lua = (HERE / "battle_script.lua").read_text(encoding="utf-8")
    lua = lua.replace("__LLM_BATTLE_DIR__", runtime_dir.resolve().as_posix())
    (dst / SCRIPT_NAME).write_text(lua, encoding="utf-8")
    # Shipped battle XMLs are UTF-16 LE with BOM.
    (dst / XML_NAME).write_bytes(xml_text.encode("utf-16"))
    return dst


def reset_runtime(runtime_dir: Path) -> None:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    for name in ("battle_state.json", "command.txt", "results.txt"):
        try:
            (runtime_dir / name).unlink()
        except FileNotFoundError:
            pass


def build_argv(game_root: Path, xml_arg: str, mods_file: str | None) -> list[str]:
    argv = [str(game_root / "Attila.exe"), "game_startup_mode", "battle", xml_arg]
    if mods_file:
        argv += [";", f"{mods_file};"]
    return argv


def wait_for_bridge(runtime_dir: Path, timeout_s: float, proc: subprocess.Popen | None) -> dict:
    deadline = time.monotonic() + timeout_s
    loaded = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return {"status": "exited", "returncode": proc.returncode, "loaded": loaded}
        for r in client.read_results(runtime_dir):
            if r.get("id") == "_loaded":
                loaded = r
        state = client.read_state(runtime_dir)
        if state and state.get("tick", 0) >= 2:
            return {"status": "ready", "loaded": loaded, "tick": state.get("tick"), "phase": state.get("phase")}
        time.sleep(1.0)
    return {"status": "timeout", "loaded": loaded}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--xml-arg", default=None, help="override the path passed to game_startup_mode battle")
    ap.add_argument("--mods-file", default=None, help="mod script file name in game root (default: vanilla)")
    ap.add_argument("--timeout", type=float, default=240.0)
    ap.add_argument("--no-launch", action="store_true", help="only build and install files")
    args = ap.parse_args()

    game_root = detect_game_root()
    runtime_dir = client.RUNTIME_DIR
    xml_text = build_battle_xml(load_spec(Path(args.spec)))
    dst = install_battle(game_root, xml_text, runtime_dir)
    reset_runtime(runtime_dir)
    xml_arg = args.xml_arg or f"script/llm_battle/{XML_NAME}"
    argv = build_argv(game_root, xml_arg, args.mods_file)
    print(json.dumps({"installed": str(dst), "argv": argv}, indent=1))
    if args.no_launch:
        return 0
    if is_attila_running():
        raise SystemExit("Attila.exe is already running; close it first")

    backup_dir = runtime_dir / "backup"
    backup_protected(game_root, backup_dir)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(argv, cwd=str(game_root), creationflags=flags if os.name == "nt" else 0,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(json.dumps({"pid": proc.pid}))
    result = wait_for_bridge(runtime_dir, args.timeout, proc)
    print(json.dumps(result, indent=1))
    return 0 if result["status"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
