"""Install the battle bridge and launch ATTILA straight into a battle; shared launch/teardown.

    python battle_bridge/launch_battle.py --spec battle_bridge/specs/romans_vs_vandals.json
    python battle_bridge/launch_battle.py --shipped script/ca_cartagena/ca_battle.xml
    python battle_bridge/launch_battle.py --spec my_mk1212.json --mods campaign_data/iberia_smoke/used_mods.mk1212.txt

Files written: <game>/data/script/llm_battle/ (our folder, owner marker), the optional mod list copy
<game>/llm_battle_mods.txt, and campaign hook folders data/campaigns/*/mods/llm_battle/. The user's
used_mods.txt is never needed for battles; it is still backed up and checked with the saves.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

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
RT = client.RUNTIME_DIR
INSTALL_SUBDIR = Path("data") / "script" / "llm_battle"
XML_NAME = "llm_battle.xml"
XML_ARG = f"script/llm_battle/{XML_NAME}"
OWNER_MARKER = "llm_battle.owner"
HOOK_MOD = "llm_battle"
MODS_FILE = "llm_battle_mods.txt"  # our copy of a mod list, in the game root
PROTECTED_SAVES = ("auto_save.save", "Quick Save.save")
# Per-run flag files: a stale one would auto-dismiss results or auto-fight in a later battle.
RUNTIME_FILES = ("battle_state.json", "command.txt", "results.txt", "results_click.txt", "campaign_fight.txt")
NO_WINDOW = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


# ---------- protected files ----------
def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def protected_files(game_root: Path) -> list[Path]:
    return [default_save_dir() / n for n in PROTECTED_SAVES] + [game_root / "used_mods.txt"]


def backup_protected(game_root: Path, backup_dir: Path) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for p in protected_files(game_root):
        hashes[str(p)] = _sha(p)
        if p.is_file():
            shutil.copy2(p, backup_dir / p.name)
    (backup_dir / "hashes.json").write_text(json.dumps(hashes, indent=1), encoding="utf-8")


def verify_or_restore(game_root: Path, backup_dir: Path) -> dict[str, str]:
    report = {}
    for p_str, h in json.loads((backup_dir / "hashes.json").read_text(encoding="utf-8")).items():
        p = Path(p_str)
        if _sha(p) == h:
            report[p.name] = "unchanged"
        elif h is not None and (backup_dir / p.name).is_file():
            shutil.copy2(backup_dir / p.name, p)
            report[p.name] = "restored"
        else:
            report[p.name] = "changed (no backup)"
    return report


# ---------- installed files ----------
def _own_dir(path: Path) -> Path:
    if path.exists() and not (path / OWNER_MARKER).is_file():
        raise RuntimeError(f"{path} exists and is not ours; refusing to overwrite")
    path.mkdir(parents=True, exist_ok=True)
    (path / OWNER_MARKER).write_text("created by total_war_smart_ai battle_bridge\n", encoding="utf-8")
    return path


def _render(lua_file: str, runtime_dir: Path) -> str:
    return (HERE / lua_file).read_text(encoding="utf-8").replace("__LLM_BATTLE_DIR__", runtime_dir.resolve().as_posix())


def install_battle(game_root: Path, xml_text: str, runtime_dir: Path = RT) -> Path:
    dst = _own_dir(game_root / INSTALL_SUBDIR)
    (dst / SCRIPT_NAME).write_text(_render("battle_script.lua", runtime_dir), encoding="utf-8")
    (dst / XML_NAME).write_bytes(xml_text.encode("utf-16"))  # shipped battle XMLs are UTF-16 LE + BOM
    return dst


def install_campaign_hook(game_root: Path, runtime_dir: Path = RT) -> list[str]:
    """campaign_hook.lua -> mods/llm_battle/scripting.lua in every campaign that has state_writer."""
    lua = _render("campaign_hook.lua", runtime_dir)
    done = []
    for camp in sorted((game_root / "data" / "campaigns").glob("*")):
        if (camp / "mods" / "state_writer").is_dir():
            (_own_dir(camp / "mods" / HOOK_MOD) / "scripting.lua").write_text(lua, encoding="utf-8")
            done.append(camp.name)
    return done


def uninstall_campaign_hook(game_root: Path) -> list[str]:
    removed = []
    for d in (game_root / "data" / "campaigns").glob(f"*/mods/{HOOK_MOD}"):
        if (d / OWNER_MARKER).is_file():
            shutil.rmtree(d)
            removed.append(d.parent.parent.name)
    return removed


def reset_runtime(runtime_dir: Path = RT) -> None:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    for name in RUNTIME_FILES:
        (runtime_dir / name).unlink(missing_ok=True)


def battle_xml(spec: str | Path | None = None, shipped: str | None = None, mods: str | Path | None = None) -> str:
    """XML for a spec (keys checked against the game db of vanilla + the mod list) or a shipped battle."""
    from battle_bridge.packs import shipped_battle_xml, validate_spec

    if bool(spec) == bool(shipped):
        raise ValueError("give exactly one of spec or shipped")
    if shipped:
        return shipped_battle_xml(detect_game_root(), shipped)
    data = load_spec(Path(spec))
    problems = validate_spec(data, detect_game_root(), mods)
    if problems:  # a wrong key crashes Attila on load or silently drops the unit
        raise ValueError("; ".join(problems))
    return build_battle_xml(data)


# ---------- launch / teardown ----------
def wait_for_bridge(runtime_dir: Path, timeout_s: float, proc: subprocess.Popen | None) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return {"status": "exited", "returncode": proc.returncode}
        state = client.read_state(runtime_dir)
        if state and state.get("tick", 0) >= 2:
            return {"status": "ready", "loaded": client.record("_loaded", runtime_dir), "phase": state.get("phase")}
        time.sleep(1.0)
    return {"status": "timeout", "loaded": client.record("_loaded", runtime_dir)}


@dataclass
class Battle:
    game_root: Path
    proc: subprocess.Popen
    backup: Path
    ready: dict = field(default_factory=dict)
    protected: dict = field(default_factory=dict)


def start(xml_text: str, *, mods: str | Path | None = None, results_click: str | None = "button_dismiss_results",
          ready_timeout: float = 180.0) -> Battle:
    """Install + launch; returns once the bridge ticks (Battle.ready['status'] says if it did)."""
    if is_attila_running():
        raise RuntimeError("Attila.exe is already running; close it first")
    game_root = detect_game_root()
    install_battle(game_root, xml_text, RT)
    reset_runtime(RT)
    if results_click:  # the bridge clicks it on the results screen (closes a command-line battle)
        (RT / "results_click.txt").write_text(results_click + "\n", encoding="utf-8")
    backup = RT / "backup"
    backup_protected(game_root, backup)
    argv = [str(game_root / "Attila.exe"), "game_startup_mode", "battle", XML_ARG]
    if mods:  # e.g. MK 1212 / Dawnless Days unit keys; our own copy, the user's used_mods.txt is untouched
        shutil.copy2(mods, game_root / MODS_FILE)
        argv += [";", f"{MODS_FILE};"]
    proc = subprocess.Popen(argv, cwd=str(game_root), creationflags=NO_WINDOW,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    battle = Battle(game_root, proc, backup)
    battle.ready = wait_for_bridge(RT, ready_timeout, proc)
    return battle


def stop(battle: Battle) -> dict:
    if battle.proc.poll() is None:
        battle.proc.kill()
        battle.proc.wait(30)
        time.sleep(3)
    (battle.game_root / MODS_FILE).unlink(missing_ok=True)
    battle.protected = verify_or_restore(battle.game_root, battle.backup)
    return battle.protected


@contextmanager
def launched(xml_text: str, **kw) -> Iterator[Battle]:
    """with launched(xml) as b: ... - Attila is always stopped and protected files checked."""
    battle = start(xml_text, **kw)
    try:
        if battle.ready.get("status") != "ready":
            raise RuntimeError(f"bridge not ready: {battle.ready}")
        yield battle
    finally:
        print(json.dumps({"protected": stop(battle)}), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", help="battle spec JSON (battle_builder)")
    ap.add_argument("--shipped", help="shipped battle XML in data.pack, e.g. script/ca_cartagena/ca_battle.xml")
    ap.add_argument("--mods", default=None, help="mod list file (mod \"x.pack\"; lines) for modded unit keys")
    ap.add_argument("--no-launch", action="store_true", help="only build and install the files")
    args = ap.parse_args()
    xml_text = battle_xml(args.spec, args.shipped, args.mods)
    if args.no_launch:
        print(json.dumps({"installed": str(install_battle(detect_game_root(), xml_text))}))
        return 0
    battle = start(xml_text, mods=args.mods, results_click=None)  # stays open for hand play
    print(json.dumps({"pid": battle.proc.pid, **battle.ready}, indent=1))
    return 0 if battle.ready.get("status") == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
