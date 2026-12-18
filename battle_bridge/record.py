"""Record a battle you play by hand: what changed every second and which engine events fired.

    python battle_bridge/record.py --spec battle_bridge/specs/quick_skirmish.json
    python battle_bridge/record.py --shipped script/ca_cartagena/ca_battle.xml
    python battle_bridge/record.py --campaign "Kingdom of England 1216 AD .save" --mods campaign_data/iberia_smoke/used_mods.mk1212.txt

The human always commands alliance 0. In a siege the engine makes alliance 0 the settlement owner
(defender), so a custom battle cannot put the human on the attacking side of a siege. --campaign
fixes that: it opens a disposable copy of a campaign save with the campaign hook installed, so every
battle you fight (not autoresolve) runs the bridge, and you attack a settlement yourself.
Nothing is clicked for you, and the bridge gives no orders.

Launches the battle (or campaign), then you play (e.g. ram, ladders, tower against the gate/walls).
Every second the recorder keeps the changes: unit positions / moving / garrisoned / routing, siege
engine positions, wall and gate health, plus the bridge's _cmd_event (engine command events, with
unit, position, building) and _selection records. Stops when Attila closes (or Ctrl+C), then
writes runtime/recording.jsonl and prints a summary. Protected files are checked as usual.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from battle_bridge import client  # noqa: E402
from battle_bridge import launch_battle as lb  # noqa: E402

RT = client.RUNTIME_DIR
OUT = RT / "recording.jsonl"


def snapshot_view(s: dict) -> dict:
    """The parts worth diffing: units, vehicles, fortification health."""
    units = {u["id"]: {"name": u.get("name"), "type": u.get("type"), "x": round(u["pos"]["x"]), "z": round(u["pos"]["z"]),
                       "moving": u.get("moving"), "garrisoned": u.get("garrisoned"), "routing": u.get("routing"),
                       "men": u.get("men"), "ammo": u.get("ammo")}
             for u in client.units(s) if u.get("pos")}
    vehicles = {v["i"]: (round(v["pos"]["x"]), round(v["pos"]["z"])) for v in s.get("vehicles") or [] if v.get("pos")}
    forts = {b["i"]: round(b.get("health") or 0, 2) for b in s.get("buildings") or []}
    return {"tick": s.get("tick"), "phase": s.get("phase"), "units": units, "vehicles": vehicles, "forts": forts}


def diff(a: dict, b: dict) -> dict:
    out: dict = {}
    for uid, u in b["units"].items():
        p = a["units"].get(uid)
        if not p:
            continue
        ch = {k: [p[k], u[k]] for k in ("moving", "garrisoned", "routing") if p[k] != u[k]}
        if math.hypot(u["x"] - p["x"], u["z"] - p["z"]) >= 3:
            ch["pos"] = [(p["x"], p["z"]), (u["x"], u["z"])]
        if ch:
            out.setdefault("units", {})[uid] = {"name": u["name"], **ch}
    moved_v = {i: [a["vehicles"].get(i), xy] for i, xy in b["vehicles"].items() if a["vehicles"].get(i) != xy}
    hurt = {i: [a["forts"].get(i), h] for i, h in b["forts"].items() if a["forts"].get(i) != h}
    if moved_v:
        out["vehicles"] = moved_v
    if hurt:
        out["forts"] = hurt
    return out


def record_until(alive) -> tuple[int, int]:
    """Write OUT while alive() is true. A new battle (tick goes back) starts a new "start" line."""
    seen_events, n_lines, prev = 0, 0, None
    try:
        with OUT.open("w", encoding="utf-8") as fh:
            while alive():
                s = client.read_state(RT)
                if s and s.get("alliances"):
                    view = snapshot_view(s)
                    if prev is None or (view["tick"] or 0) < (prev["tick"] or 0):
                        fh.write(json.dumps({"start": view}) + "\n")
                        print(json.dumps({"battle_started": view["tick"], "units": len(view["units"])}), flush=True)
                    else:
                        d = diff(prev, view)
                        if d:
                            fh.write(json.dumps({"tick": view["tick"], **d}) + "\n")
                            n_lines += 1
                    prev = view
                events = [r for r in client.read_results(RT) if r.get("id") in ("_cmd_event", "_selection", "_phase")]
                if len(events) < seen_events:      # results.txt restarted with a new battle
                    seen_events = 0
                for ev in events[seen_events:]:
                    fh.write(json.dumps({"event": ev}) + "\n")
                    print(json.dumps(ev)[:300], flush=True)
                seen_events = len(events)
                fh.flush()
                time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    return n_lines, seen_events


def record_campaign(save: str, mods: str | None) -> int:
    from game_controler.start_game_continue import launch_continue as lc

    game_root, save_dir = lc.detect_game_root(), lc.default_save_dir()
    if lc.is_attila_running():
        raise SystemExit("Attila.exe is already running; close it first")
    test_save = save_dir / "LLM_BATTLE_RECORD.save"
    backup = RT / "backup"
    lb.backup_protected(game_root, backup)
    try:
        shutil.copy2(save_dir / save, test_save)
        if mods:                                              # both restored by verify_or_restore below
            shutil.copy2(mods, game_root / "used_mods.txt")
        else:                                                 # vanilla: don't inherit the user's mod list
            (game_root / "used_mods.txt").write_text("", encoding="utf-8")
        lb.install_battle(game_root, "<battle/>")
        lb.install_campaign_hook(game_root)
        lb.reset_runtime()                                    # no campaign_fight.txt: you click
        lc.start_game_continue(game_root=game_root, save_name=test_save.name, allow_empty_mods=not mods,
                               wait=False, clear_stale_command=True)
        print(json.dumps({"campaign": save, "copy": test_save.name,
                          "next": "attack a settlement, fight the battle, close Attila when done"}), flush=True)
        time.sleep(30)
        n_lines, n_events = record_until(lc.is_attila_running)
    finally:
        lb.uninstall_campaign_hook(game_root)
        test_save.unlink(missing_ok=True)
        print(json.dumps({"file": str(OUT), "protected": lb.verify_or_restore(game_root, backup)}), flush=True)
    print(json.dumps({"recorded_changes": n_lines, "events": n_events}), flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec")
    ap.add_argument("--shipped")
    ap.add_argument("--campaign", help="save name in Attila's save_games folder (a disposable copy is used)")
    ap.add_argument("--mods", help="used_mods.txt to play the save with (e.g. the MK1212 list); default: vanilla (empty mod list)")
    args = ap.parse_args()
    if args.campaign:
        return record_campaign(args.campaign, args.mods)
    xml = lb.battle_xml(args.spec, args.shipped)
    battle = lb.start(xml, results_click=None, ready_timeout=240)
    print(json.dumps({"pid": battle.proc.pid, **battle.ready}), flush=True)
    n_lines, n_events = 0, 0
    try:
        n_lines, n_events = record_until(lambda: battle.proc.poll() is None)
    finally:
        print(json.dumps({"recorded_changes": n_lines, "events": n_events, "file": str(OUT),
                          "protected": lb.stop(battle)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
